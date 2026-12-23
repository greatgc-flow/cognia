"""Acceptance check for a local OpenAI-compatible model: Korean tool calling.  usage: python llm_accept.py [BASE_URL] [MODEL] [CASES.json]
Exit 0 when every case passes. A case: ask, want ([tool, {arg: regex}] per expected call, any order), optional result (text returned by each tool)."""
import json, re, sys, time, urllib.request
from pathlib import Path

base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:9931/v1"
model = sys.argv[2] if len(sys.argv) > 2 else "gemma4-12b"
spec = json.loads(Path(sys.argv[3] if len(sys.argv) > 3 else Path(__file__).with_name("llm_accept.cases.json")).read_text(encoding="utf-8"))

def chat(messages):
    body = {"model": model, "messages": messages, "tools": spec["tools"], "max_tokens": 600, "temperature": 0.2,
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(base + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)["choices"][0]["message"]

def drift(text):  # Korean answers only: no Chinese or Japanese characters, and Hangul present
    return "no Hangul" if not re.search("[가-힣]", text) else "Chinese/Japanese text" if re.search("[\u3040-\u30ff\u4e00-\u9fff]", text) else ""

bad = 0
for i, c in enumerate(spec["cases"], 1):
    t, why, left, msgs = time.time(), "", list(c["want"]), [{"role": "system", "content": spec["system"]}, {"role": "user", "content": c["ask"]}]
    try:
        for _ in range(4):
            m = chat(msgs)
            calls = m.get("tool_calls") or []
            if not calls:
                break
            msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
            for k in calls:
                name, args = k["function"]["name"], json.loads(k["function"]["arguments"])
                hit = next((w for w in left if w[0] == name and all(re.search(p, str(args.get(a, ""))) for a, p in w[1].items())), None)
                if hit: left.remove(hit)
                else: why = why or f"unexpected call {name} {json.dumps(args, ensure_ascii=False)}"
                msgs.append({"role": "tool", "tool_call_id": k["id"], "content": c.get("result", "ok")})
        text = m.get("content") or ""
        why = why or (f"missing calls {json.dumps(left, ensure_ascii=False)}" if left else "") or ("no final answer" if calls else drift(text))
    except Exception as e:
        why, text = f"{type(e).__name__}: {e}", ""
    bad += bool(why)
    print(f"{'FAIL' if why else 'PASS'} {i:2} {time.time()-t:5.1f}s {why or text[:70]!r}", flush=True)
print(f"RESULT {len(spec['cases'])-bad}/{len(spec['cases'])}")
sys.exit(bool(bad))
