"""Cosine calibration and speed of a local embedding model on invented pairs (offline, CPU, no remote code).

usage: embed_calibrate.py MODEL_DIR PAIRS_JSON [--threads N] [--batch N]
PAIRS_JSON: {"paraphrase": [[query, passage], ...], "unrelated": [[query, passage], ...]}
A query of an unrelated pair has no answer among the passages, so its best score is what a cut-off must reject.
"""
import argparse, json, os, sys, time
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false", CUDA_VISIBLE_DEVICES="")
ap = argparse.ArgumentParser()
ap.add_argument("model"); ap.add_argument("pairs")
ap.add_argument("--threads", type=int, default=4); ap.add_argument("--batch", type=int, default=16)
a = ap.parse_args()
sys.stdout.reconfigure(encoding="utf-8")
import torch
from transformers import AutoModel, PreTrainedTokenizerFast

torch.set_num_threads(a.threads)
start = time.perf_counter()
tok = PreTrainedTokenizerFast(tokenizer_file=str(Path(a.model) / "tokenizer.json"))
cfg = json.loads((Path(a.model) / "config.json").read_text(encoding="utf-8"))
tok.pad_token_id = cfg["pad_token_id"]
model = AutoModel.from_pretrained(a.model, use_safetensors=True, trust_remote_code=False, dtype=torch.float32).eval()
print(f"load {time.perf_counter() - start:.1f}s dim={cfg['hidden_size']} threads={a.threads}")


def embed(texts, prefix):
    out = []
    for i in range(0, len(texts), a.batch):
        enc = tok([prefix + t for t in texts[i:i + a.batch]], padding=True, truncation=True, max_length=512, return_tensors="pt")
        with torch.inference_mode():
            h = model(input_ids=enc["input_ids"], attention_mask=enc["attention_mask"]).last_hidden_state
        m = enc["attention_mask"].unsqueeze(-1)
        out.append(torch.nn.functional.normalize((h * m).sum(1) / m.sum(1), dim=1))
    return torch.cat(out)


pairs = json.loads(Path(a.pairs).read_text(encoding="utf-8"))
para, unrel = pairs["paraphrase"], pairs["unrelated"]
passages = [p for _, p in para]
embed(passages[:2], "passage: ")
t = time.perf_counter(); P = embed(passages, "passage: "); short = len(passages) / (time.perf_counter() - t)
Q, N = embed([q for q, _ in para], "query: "), embed([q for q, _ in unrel], "query: ")
S = Q @ P.T
good = S.diagonal()
wrong = S.clone().fill_diagonal_(-1).max(1).values
none = (N @ P.T).max(1).values
pair_unrel = (N * embed([p for _, p in unrel], "passage: ")).sum(1)
q = lambda x: " ".join(f"{v:.3f}" for v in torch.quantile(x, torch.tensor([0, .1, .5, .9, 1.0])))
print("quantiles                 min   p10   p50   p90   max")
for name, x in (("right passage", good), ("best wrong passage", wrong), ("no answer, best passage", none), ("unrelated pair", pair_unrel)):
    print(f"{name:25s} {q(x)}")
rank = (S > good.unsqueeze(1)).sum(1) + 1
print(f"right passage first: {(rank == 1).sum().item()}/{len(rank)}; in first 5: {(rank <= 5).sum().item()}")
for f in (.78, .80, .82, .84, .86, .88):
    print(f"floor {f:.2f}: right kept {(good >= f).sum().item()}/{len(good)}  no-answer queries with a hit {(none >= f).sum().item()}/{len(none)}")
print(f"speed: short lines {short:.0f}/s")
for chars in (100, 300, 600):
    text = (" ".join(passages) * 20)
    batch = [text[i * 37:i * 37 + chars] for i in range(8)]
    t = time.perf_counter(); embed(batch, "passage: "); print(f"speed: {chars} characters {8 / (time.perf_counter() - t):.0f}/s")
t = time.perf_counter()
for x in passages[:10]: embed([x], "query: ")
print(f"one query {(time.perf_counter() - t) * 100:.0f} ms")
