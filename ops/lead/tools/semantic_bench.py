"""Compare ways to cut and join meaning search on an open practice set (CPU, offline, no remote code).

usage: semantic_bench.py SET_DIR RUNNER_PY MODEL_DIR CACHE_DIR [--threads N] [--units a,b] [--floors 0,.82] [--weights 1,.5] [--tune P01,P02,P03,P04]
SET_DIR: corpus/*.md, questions.jsonl, terms.json, lengths.json, answers.jsonl, compare.py
RUNNER_PY: private/search/run_cognia.py; its one_run() gives the word hits of the installed Cognia (PYTHONPATH).
Units: line; nearN[sM][cC] = N lines around every M-th line, at most C characters, reported as the middle line; blockN = N characters.
A piece supports every word hit inside its lines; without one it is reported by its own spot.
Prints missed places on the tuning topics + the check topics. Vectors and word hits are cached by content.
Never point this at the frozen comparison set.
"""
import argparse, hashlib, importlib.util, json, os, re, sys, time
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false", CUDA_VISIBLE_DEVICES="")
ap = argparse.ArgumentParser()
for name in ("set", "runner", "model", "cache"): ap.add_argument(name, type=Path)
ap.add_argument("--threads", type=int, default=4); ap.add_argument("--batch", type=int, default=16)
ap.add_argument("--units", default="line,near3,near5,near5s2,near5s3,near5s5,block300")
ap.add_argument("--floors", default="0,.82,.84"); ap.add_argument("--weights", default="1,.5"); ap.add_argument("--tune", default="P01,P02,P03,P04")
ap.add_argument("--query-prefix", default="query: "); ap.add_argument("--passage-prefix", default="passage: ")
a = ap.parse_args()
sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
K, DEPTH = 60, 100


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path); mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod); return mod


compare, runner = load(a.set / "compare.py", "compare"), load(a.runner, "runner")
raw = {p.stem: p.read_bytes() for p in sorted((a.set / "corpus").glob("*.md"))}
jl = lambda n: [json.loads(x) for x in (a.set / n).read_text(encoding="utf-8").splitlines()]
questions = {q["query_id"]: q["text"] for q in jl("questions.jsonl")}
answers = jl("answers.jsonl")
terms, lengths = (json.loads((a.set / n).read_text(encoding="utf-8")) for n in ("terms.json", "lengths.json"))
tune = set(a.tune.split(","))
digest = lambda *parts: hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]
a.cache.mkdir(parents=True, exist_ok=True)

# word hits of the shipped search
import cognia
code = Path(cognia.__file__).parent
word_key = digest("word", [hashlib.sha256(b).hexdigest() for b in raw.values()], questions, terms,
                  [hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(code.rglob("*.py"))])
word_file = a.cache / f"word-{word_key}.json"
if not word_file.exists():
    asked = {(q, "gate"): terms[q] for q in questions} | {(q, "raw"): [questions[q]] for q in questions}
    found, built, searched, warned = runner.one_run(raw, asked, {}, DEPTH)
    print(f"word search: index {built:.1f}s, {sum(map(len, asked.values()))} searches {searched:.1f}s, notes {dict(warned)}")
    word_file.write_text(json.dumps([[q, arm, v] for (q, arm), v in found.items()]), encoding="utf-8")
word = {(q, arm): [[tuple(s) for s in one] for one in v] for q, arm, v in json.loads(word_file.read_text(encoding="utf-8"))}


# pieces: (source, first line, last line) reported as the hit, and the text that is embedded
def pieces(kind):
    out = []
    for src, data in raw.items():
        lines = data.decode("utf-8").replace("\r\n", "\n").split("\n")
        if lines[-1] == "": lines.pop()
        if kind.startswith("block"):
            size, start, buf = int(kind[5:]), None, []
            for n, line in enumerate(lines + [None], 1):
                if buf and (line is None or sum(map(len, buf)) + len(line) > size):
                    out.append(((src, start, n - 1), (src, start, n - 1), "\n".join(buf))); buf = []
                if line is not None and (buf or line.strip()):
                    start = start if buf else n; buf.append(line)
            continue
        width, step, cap = (int(x or d) for x, d in zip(re.fullmatch(r"near(\d+)(?:s(\d+))?(?:c(\d+))?", kind).groups(), (1, 1, 10**9))) if kind != "line" else (1, 1, 10**9)
        for n in range(min(step // 2 + 1, len(lines)), len(lines) + step // 2 + 1, step):
            n = min(n, len(lines)); first = last = n
            for d in range(1, width // 2 + 1):   # the middle line first, then outwards while there is room
                if first == n - d + 1 and first > 1 and sum(map(len, lines[first - 2:last])) <= cap: first -= 1
                if last == n + d - 1 and last < len(lines) and sum(map(len, lines[first - 1:last + 1])) <= cap: last += 1
            text = "\n".join(x for x in lines[first - 1:last] if x.strip())
            if text and (width > 1 or lines[n - 1].strip()): out.append(((src, n, n), (src, first, last), text))
    return out


MODEL = []
def embed(texts, prefix):
    import torch
    key = a.cache / f"vec-{digest(a.model.name, prefix, texts)}.pt"
    if key.exists(): return torch.load(key, weights_only=True)
    if not MODEL:
        from transformers import AutoModel, PreTrainedTokenizerFast
        torch.set_num_threads(a.threads)
        tok = PreTrainedTokenizerFast(tokenizer_file=str(a.model / "tokenizer.json"))
        tok.pad_token_id = json.loads((a.model / "config.json").read_text(encoding="utf-8"))["pad_token_id"]
        MODEL.extend((tok, AutoModel.from_pretrained(a.model, use_safetensors=True, trust_remote_code=False, dtype=torch.float32).eval()))
    tok, model = MODEL
    out, order, began = [None] * len(texts), sorted(range(len(texts)), key=lambda i: len(texts[i])), time.perf_counter()
    for at in range(0, len(order), a.batch):
        ids = order[at:at + a.batch]
        enc = tok([prefix + texts[i] for i in ids], padding=True, truncation=True, max_length=512, return_tensors="pt")
        with torch.inference_mode():
            h = model(input_ids=enc["input_ids"], attention_mask=enc["attention_mask"]).last_hidden_state
        m = enc["attention_mask"].unsqueeze(-1)
        for i, v in zip(ids, torch.nn.functional.normalize((h * m).sum(1) / m.sum(1), dim=1)): out[i] = v
    took = time.perf_counter() - began
    print(f"embedded {len(texts)} texts, mean {sum(map(len, texts)) / len(texts):.0f} characters: {took:.0f}s, {len(texts) / took:.1f}/s")
    out = torch.stack(out); torch.save(out, key); return out


def fuse(words, dense, weight):
    words, score = list(dict.fromkeys(words)), {}
    for r, s in enumerate(words, 1): score[s] = 1 / (K + r)
    at, given = {}, set()
    for s in words: at.setdefault(s[0], []).append(s)
    for r, (spot, (src, first, last)) in enumerate(dense, 1):
        inside = [s for s in at.get(src, ()) if s[1] <= last and s[2] >= first]
        for s in inside or [spot]:
            if s not in given: given.add(s); score[s] = score.get(s, 0) + weight / (K + r)
    known = set(words)
    return sorted(score, key=lambda s: (-score[s], s not in known, s))[:DEPTH]


def missed(lists_of):
    rows, cells = {q: compare.merge(lists_of(q), lengths) for q in questions}, []
    for part in (True, False):
        table, _ = compare.score([x for x in answers if (x["topic"] in tune) == part], rows)
        cells.append((table["all"][0], table["ko_paraphrase"][0], table["no_answer"][3]))
    (x, p, n), (y, q, m) = cells
    return f"{x + y:3d} = {x:2d}+{y:<2d} (para {p + q:2d}, na {n + m:2d})"


asked_texts = [questions[q] for q in questions] + [t for q in questions for t in terms[q]]
where = {t: i for i, t in enumerate(asked_texts)}
Q = embed(asked_texts, a.query_prefix)
total, para = (sum(len(x["expected"]) for x in answers if seg in (None, x["segment"])) for seg in (None, "ko_paraphrase"))
print(f"missed of {total} places = tuning + check topics (para = missed of {para} paraphrase places, na = no-answer questions with results)")
print("words only: terms", missed(lambda q: word[q, "gate"]), "| question", missed(lambda q: word[q, "raw"]))
print(f"{'unit floor weight':20s} | {'meaning, question':29s} | {'joined, question':29s} | {'word terms + joined question':29s} | joined, every text")
import torch
for kind in a.units.split(","):
    spots, covers, texts = zip(*pieces(kind))
    S = Q @ embed(list(texts), a.passage_prefix).T
    top = S.topk(min(DEPTH, S.shape[1]), dim=1)
    ranked = [list(zip([(spots[j], covers[j]) for j in ids], vals)) for ids, vals in zip(top.indices.tolist(), top.values.tolist())]
    dense = lambda text, floor: [s for s, v in ranked[where[text]] if v >= floor]
    right, best, none = [], [], []
    for x in answers:
        row = S[where[questions[x["query_id"]]]]
        if x["expected"]:
            best.append(row.max().item())
            right += [max((row[j].item() for j, (s, f, l) in enumerate(covers) if s == e["source_id"] and f <= e["line_end"] and l >= e["line_start"]), default=0) for e in x["expected"]]
        else: none.append(row.max().item())
    qt = lambda v: "/".join(f"{x:.3f}" for x in torch.quantile(torch.tensor(v), torch.tensor([0, .25, .5, .75, 1.0])).tolist())
    print(f"-- {kind}: {len(texts)} pieces of {sum(map(len, texts)) / len(texts):.0f} characters; cosine min/q1/median/q3/max: right place {qt(right)}; best hit, answerable {qt(best)}; best hit, no answer {qt(none)}")
    for floor in map(float, a.floors.split(",")):
        for w in map(float, a.weights.split(",")):
            one = lambda text, words: fuse(words, dense(text, floor), w)
            whole = lambda q: one(questions[q], word[q, "raw"][0])
            print(" | ".join((f"{kind:10s} {floor:.2f} {w:.1f}   ", missed(lambda q: [[s for s, _ in dense(questions[q], floor)]]), missed(lambda q: [whole(q)]),
                              missed(lambda q: [*word[q, "gate"], whole(q)]), missed(lambda q: [*(one(t, h) for t, h in zip(terms[q], word[q, "gate"])), whole(q)]))))
