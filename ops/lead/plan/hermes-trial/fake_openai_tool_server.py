"""Loopback Chat Completions fake for the invented Hermes Step 2 fixture."""

import argparse
from contextlib import closing, suppress
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Timer
from time import monotonic, sleep, time
from uuid import uuid4


HOST, ROUTE, MODEL = "127.0.0.1", "/v1/chat/completions", "fake-step2"
SEARCH, READ = "mcp__cognia__kb_search", "mcp__cognia__kb_read"
MAX_BODY = 1024 * 1024
NOT_FOUND = "no such route"  # clients probe for the server type first; a real server answers 404 and goes on
QUOTE, FILE, LINE = "rare01\r\n", "f1.md", 21
SEARCH_PAYLOAD = dict(query="rare01", views=["evidence"], mode="lexical", strict=False, top_k=5)


class Rejected(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Rejected(reason)


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def envelope(stage, snapshot, payload):
    return dict(version="1.0", request_id=f"step2-{stage}", trace_id="step2", namespace="local",
                scope_ids=["local"], snapshot=snapshot, payload=payload,
                budget=dict(max_items=20, max_bytes=65536, max_tokens=2000, max_fanout=8))


def call(stage, name, args):
    return dict(id=f"call_step2_{stage}", type="function",
                function=dict(name=name, arguments=encode(args).decode("utf-8")))


def schema_pair(tools):
    require(isinstance(tools, list) and len(tools) == 2, "tool schemas")
    common = envelope("search", "latest", SEARCH_PAYLOAD).keys()
    schemas = {}
    for tool in tools:
        fn = tool["function"]
        name, schema = fn["name"], fn["parameters"]
        require(tool["type"] == "function" and name in (SEARCH, READ) and name not in schemas,
                "tool names")
        require(schema["type"] == "object" and schema["properties"].keys() == common | {"deadline_at"}
                and set(schema["required"]) == common, "envelope schema")
        payload = schema["$defs"]["Payload"]
        fields = SEARCH_PAYLOAD.keys() if name == SEARCH else {"ref"}
        require(schema["properties"]["payload"]["$ref"] == "#/$defs/Payload"
                and payload["type"] == "object" and fields <= payload["properties"].keys()
                and set(payload["required"]) == fields, "payload schema")
        schemas[name] = schema
    return schemas


def tool_result(message, expected, stage):
    name = expected["function"]["name"]
    require(message["tool_call_id"] == expected["id"], "tool result ID")
    content = message["content"]
    opening = f'<untrusted_tool_result source="{name}">\n'
    closing = "\n</untrusted_tool_result>"
    if content.startswith(opening) and content.endswith(closing):
        content = content[len(opening):-len(closing)].split("\n\n", 1)[1]
    outcome = json.loads(content)
    outcome = outcome.get("result", outcome)
    if isinstance(outcome, str):
        outcome = json.loads(outcome)
    require(outcome["version"] == "1.1" and outcome["request_id"] == f"step2-{stage}"
            and outcome["status"] == "OK" and outcome["error"] is None, "CKS outcome")
    return outcome


def next_message(messages, history):
    roles = [msg["role"] for msg in messages]
    prefix = len(roles) - 2 * len(history)
    require(prefix > 0 and "user" in roles[:prefix]
            and set(roles[:prefix]) <= {"system", "developer", "user"}
            and roles[prefix:] == ["assistant", "tool"] * len(history), "history order")
    results = []
    for index, (expected, stage) in enumerate(zip(history, ("search", "read"))):
        assistant, result = messages[prefix + 2 * index:prefix + 2 * index + 2]
        calls = assistant["tool_calls"]
        require(len(calls) == 1, "history call count")
        actual, = calls
        require(actual["id"] == expected["id"] and actual["type"] == "function"
                and actual["function"]["name"] == expected["function"]["name"]
                and json.loads(actual["function"]["arguments"]) == json.loads(expected["function"]["arguments"]),
                "history call")
        results.append(tool_result(result, expected, stage))
    if not results:
        return call("search", SEARCH, envelope("search", "latest", SEARCH_PAYLOAD)), None
    search = results[0]
    hits, snapshot = search["data"]["hits"], search["snapshot"]
    require(isinstance(hits, list) and len(hits) == 1 and isinstance(snapshot, str)
            and snapshot and snapshot != "latest", "search hit or snapshot")
    target = hits[0]["target"]
    require(target.keys() == {"kind", "id", "namespace", "revision"} and target["kind"] == "span"
            and all(isinstance(target[key], str) and 0 < len(target[key]) <= 128 for key in ("id", "namespace"))
            and type(target["revision"]) is int and target["revision"] >= 1, "span ref")
    read_args = envelope("read", snapshot, {"ref": target})
    if len(results) == 1:
        return call("read", READ, read_args), None
    read = results[1]
    data = read["data"]
    origin = data["anchors"][0]["origin"]
    require(json.loads(history[1]["function"]["arguments"]) == read_args
            and read["snapshot"] == snapshot and data["ref"] == target and data["text"] == QUOTE
            and origin["relative_path"] == FILE and origin["line_start"] == LINE, "read evidence")
    return None, f'"{QUOTE}" — {FILE}, line {LINE}, span {target["id"]}.'


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle(self):
        server = self.server
        self.row = dict(route=None, peer=self.client_address[0], request_bytes=0, schema_bytes=0,
                        outcome="invalid HTTP request or read timeout")
        timer = Timer(max(0, min(10, server.deadline - monotonic())), self.interrupt)
        timer.start()
        try:
            super().handle()
        except OSError:
            self.row["outcome"] = "connection failed"
        finally:
            timer.cancel()
            server.failed = True
            server.log.write(encode(self.row) + b"\n")
            server.log.flush()
            server.failed = self.row["outcome"] not in ("accepted", NOT_FOUND)

    def interrupt(self):
        with suppress(OSError):
            self.connection.shutdown(socket.SHUT_RDWR)

    def parse_request(self):
        if not super().parse_request():
            return False
        self.row["route"] = ROUTE if self.path == ROUTE else f"{self.command} {self.path}"[:120]
        if self.client_address[0] != HOST:
            self.reject("unexpected peer")
            return False
        if self.path != ROUTE:
            size = self.headers.get("Content-Length", "0")
            if size.isascii() and size.isdigit() and int(size) <= MAX_BODY:
                self.rfile.read(int(size))  # an unread body would reset the connection
            self.reject(NOT_FOUND, 404)
            return False
        if self.command != "POST":
            self.reject("unexpected method")
            return False
        return True

    def do_POST(self):
        server = self.server
        try:
            lengths = self.headers.get_all("Content-Length", [])
            require(len(lengths) == 1 and lengths[0].isascii() and lengths[0].isdigit()
                    and len(lengths[0]) <= 7 and "Transfer-Encoding" not in self.headers, "body framing")
            size = int(lengths[0])
            require(0 < size <= MAX_BODY, "body size")
            raw = self.rfile.read(size)
            self.row["request_bytes"] = len(raw)
            require(len(raw) == size, "incomplete body")
            body = json.loads(raw.decode("utf-8"))
            # Count the complete tools array in compact UTF-8 JSON.
            self.row["schema_bytes"] = len(encode(body["tools"]))
            require(body["model"] == MODEL and body.get("stream", False) is False, "model or stream flag")
            schemas = schema_pair(body["tools"])
            require(server.schemas is None or schemas == server.schemas, "tool schemas changed")
            tool_call, content = next_message(body["messages"], server.history)
            require(monotonic() < server.deadline, "deadline")
        except Rejected as error:
            self.reject(str(error))
            return
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
            self.reject("malformed request or history")
            return
        message = dict(role="assistant", content=content)
        if tool_call:
            message["tool_calls"] = [tool_call]
        self.reply(200, dict(id=f"chatcmpl-step2-{len(server.history) + 1}", object="chat.completion",
                             created=int(time()), model=MODEL, choices=[dict(index=0, message=message,
                             finish_reason="tool_calls" if tool_call else "stop")]))
        server.schemas = schemas
        server.history.append(tool_call)
        self.row["outcome"] = "accepted"

    def reject(self, reason, status=400):
        self.row["outcome"] = reason
        self.reply(status, {"error": {"message": reason, "type": "invalid_request_error"}})

    def reply(self, status, value):
        body = encode(value)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()


def serve(ready, log, seconds):
    with HTTPServer((HOST, 0), Endpoint) as server, log.open("xb") as server.log:
        server.history, server.schemas, server.failed = [], None, False
        server.deadline = monotonic() + seconds
        pending = tempfile.NamedTemporaryFile(dir=ready.parent, delete=False)
        try:
            with pending:
                pending.write(encode(dict(pid=os.getpid(), port=server.server_port)) + b"\n")
            os.replace(pending.name, ready)
        finally:
            Path(pending.name).unlink(missing_ok=True)
        while not server.failed and len(server.history) < 3:
            server.timeout = server.deadline - monotonic()
            if server.timeout <= 0:
                break
            server.handle_request()
        return int(server.failed or len(server.history) != 3)


def invented_tools():
    args = envelope("search", "latest", SEARCH_PAYLOAD)
    for name, fields in ((SEARCH, SEARCH_PAYLOAD), (READ, {"ref": {}})):
        schema = {"type": "object", "required": list(args), "$defs": {"Payload": {
            "type": "object", "required": list(fields), "properties": dict.fromkeys(fields, {})}},
            "properties": {**dict.fromkeys(args, {}), "deadline_at": {},
                           "payload": {"$ref": "#/$defs/Payload"}}}
        yield dict(type="function", function=dict(name=name, parameters=schema))


def check_instance(ready, log, invalid):
    with subprocess.Popen([sys.executable, "-I", "-B", __file__, "--ready-file", str(ready),
                           "--log", str(log), "--seconds", "10"], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as child:
        try:
            until = monotonic() + 5
            while not ready.exists() and child.poll() is None and monotonic() < until:
                sleep(0.02)
            require(ready.is_file(), "readiness missing")
            lines = ready.read_bytes().splitlines()
            info = json.loads(lines[0])
            require(len(lines) == 1 and type(info["pid"]) is int and info["pid"] > 0
                    and type(info["port"]) is int and 0 < info["port"] <= 65535, "readiness invalid")
            expected_rows = []
            tools = list(invented_tools())
            messages = [dict(role="user", content="Find and quote rare01.")]
            ref = dict(namespace="local", kind="span", id="invented-span", revision=1)
            search_data = {"hits": [{"target": ref}]}
            read_data = dict(ref=ref, text=QUOTE, anchors=[{"origin": dict(relative_path=FILE, line_start=LINE)}])
            steps = (("search", SEARCH, "latest", SEARCH_PAYLOAD, search_data),
                     ("read", READ, "invented-snapshot", {"ref": ref}, read_data))
            for method, path, raw in (("GET", "/props", None), ("POST", "/api/show", b'{"name":"x"}')):
                with closing(HTTPConnection(HOST, info["port"], timeout=3)) as conn:
                    conn.request(method, path, raw)
                    require(conn.getresponse().status == 404, "probe was not answered with 404")
                expected_rows.append(dict(route=f"{method} {path}", peer=HOST, request_bytes=0,
                                          schema_bytes=0, outcome=NOT_FOUND))
            for index in range(1 if invalid else 3):
                raw = encode(dict(model=MODEL, tools=tools, messages=messages, stream=invalid))
                with closing(HTTPConnection(HOST, info["port"], timeout=3)) as conn:
                    conn.request("POST", ROUTE, raw)
                    response = conn.getresponse()
                    reply = json.loads(response.read())
                if invalid:
                    require(response.status == 400 and "error" in reply, "request was not rejected")
                    expected_rows.append(dict(route=ROUTE, peer=HOST, request_bytes=len(raw),
                                              schema_bytes=len(encode(tools)), outcome="model or stream flag"))
                    break
                choice, = reply["choices"]
                message = choice["message"]
                require(response.status == 200 and reply["object"] == "chat.completion"
                        and reply["model"] == MODEL and type(reply["created"]) is int and reply["id"]
                        and choice["index"] == 0 and message["role"] == "assistant", "reply envelope")
                expected_rows.append(dict(route=ROUTE, peer=HOST, request_bytes=len(raw),
                                          schema_bytes=len(encode(tools)), outcome="accepted"))
                if index == 2:
                    require(choice["finish_reason"] == "stop" and all(piece in message["content"]
                            for piece in (QUOTE, FILE, "line 21", "invented-span")), "final answer")
                    break
                stage, name, snapshot, payload, data = steps[index]
                expected = call(stage, name, envelope(stage, snapshot, payload))
                require(choice["finish_reason"] == "tool_calls" and message["content"] is None
                        and message["tool_calls"] == [expected], f"{stage} call")
                result = dict(version="1.1", request_id=f"step2-{stage}", status="OK", error=None,
                              snapshot="invented-snapshot", data=data)
                content = encode({"result": result}).decode("utf-8")
                wrapped = (f'<untrusted_tool_result source="{name}">\nInvented data.\n\n'
                           f'{content}\n</untrusted_tool_result>')
                messages.extend([message, dict(role="tool", tool_call_id=expected["id"], content=wrapped)])
            require(child.wait(timeout=3) == int(invalid), "server exit status")
            require([json.loads(line) for line in log.read_bytes().splitlines()] == expected_rows, "endpoint log")
        finally:
            if child.poll() is None:
                # The child has its own deadline, including when a Windows venv relaunches it.
                child.wait(timeout=12)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, add_help=False)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--seconds", type=float)
    args = parser.parse_args()
    if args.self_check:
        try:
            require(args.work_dir is not None and all(value is None for value in
                    (args.ready_file, args.log, args.seconds)), "use --self-check --work-dir")
            for invalid in (False, True):
                prefix = args.work_dir / f"fake-check-{uuid4().hex}"
                ready, log = prefix.with_suffix(".json"), prefix.with_suffix(".jsonl")
                try:
                    check_instance(ready, log, invalid)
                finally:
                    ready.unlink(missing_ok=True)
                    log.unlink(missing_ok=True)
        except Exception as error:
            print(f"SELF_CHECK FAIL {error if isinstance(error, Rejected) else type(error).__name__}")
            return 1
        print("SELF_CHECK PASS")
        return 0
    if (args.work_dir is not None or args.ready_file is None or args.log is None or args.seconds is None
            or not math.isfinite(args.seconds) or args.seconds <= 0 or args.ready_file == args.log):
        parser.error("use --ready-file, --log and positive --seconds")
    try:
        return serve(args.ready_file, args.log, args.seconds)
    except OSError as error:
        print(f"endpoint I/O failed ({error.strerror})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
