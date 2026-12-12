"""Stand-in rust-dos debug server for the core session adapter tests."""

import base64
import json
import os
import sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


state = {
    "paused": False,
    "cs_ip": "F000:1020",
    "ip": "1020",
    "cs": "F000",
    "seq": 0,
    "stop": None,
    "program_start": False,
    "program_exit": False,
    "breakpoints": [],
    "watchpoints": [],
    "trace": [],
    "trace_total": 0,
    "trace_remaining": 0,
    "keys": [],
    "mouse": [],
    "register_edits": {},
    "memory": {0x10100: 0xEB, 0x10101: 0xFE},
}


def location(address):
    prefix, _, offset = address.partition(":")
    if prefix == "lin":
        return int(offset, 16)
    if prefix.upper() == "DS":
        prefix = "05AA"
    if prefix.upper() == "CS":
        prefix = state["cs"]
    return int(prefix, 16) * 16 + int(offset, 16) if offset else int(prefix, 16)


def read_memory(address, length):
    start = location(address)
    return bytes(state["memory"].get(start + i, i % 256) for i in range(length))


def trace_status():
    active = bool(state["trace_remaining"])
    return dict(active=active, enabled=active, remaining=state["trace_remaining"] or None,
                entries=len(state["trace"]), total_recorded=state["trace_total"],
                state_seq=state["seq"], stop_seq=state["seq"])


def status():
    if not state["paused"]:
        state["seq"] += 1
    return {
        "req": state["seq"],
        "paused": state["paused"],
        "video": {"mode": 3, "adapter": "VGA", "frame": {"width": 640, "height": 400}},
        "cpu_state": "Paused" if state["paused"] else "Running",
        "cpu_mode": "real",
        "cs_ip": state["cs_ip"],
        "state_seq": state["seq"],
        "stop_seq": state["seq"] if state["paused"] else None,
        "stop": state["stop"],
        "trace": trace_status(),
        "activity": {"emulated_ns": state["seq"] * 1_000_000},
        "registers": {"segments": {"cs": state["cs"]}, "ip": state["ip"]},
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body, content_type="application/json"):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        if content_type == "application/octet-stream":
            self.send_header("X-Width", "640")
            self.send_header("X-Height", "400")
            self.send_header("X-Pixel-Format", "RGB24")
            self.send_header("X-Debug-State-Seq", str(state["seq"]))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        return json.loads(raw) if raw else {}

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/status":
            self.reply(200, json.dumps(status()))
        elif parsed.path == "/api/screen/text":
            self.reply(200, "C:\\>\n", "text/plain")
        elif parsed.path == "/api/registers":
            self.reply(
                200,
                json.dumps(
                    {
                        "req": state["seq"],
                        "ax": "0000",
                        "bx": "0000",
                        "cx": "0000",
                        "dx": "0000",
                        "si": "0200",
                        "di": "0000",
                        "bp": "0000",
                        "sp": "FFFE",
                        "cs": state["cs"],
                        "ds": "05AA",
                        "es": "05AA",
                        "ss": "05AA",
                        "fs": "0000",
                        "gs": "0000",
                        "ip": state["ip"],
                        "flags": "3202",
                        "cr0": "00000010",
                        "system": {"mode": "real", "code32": False},
                        **state["register_edits"],
                        "state_seq": state["seq"],
                        "cpu_mode": "real",
                    }
                ),
            )
        elif parsed.path == "/api/memory":
            query = parse_qs(parsed.query)
            length = int(query.get("len", ["16"])[0])
            self.reply(
                200,
                json.dumps(
                    {
                        "req": state["seq"],
                        "addr": query.get("addr", ["0:0"])[0],
                        "len": length,
                        "base64": base64.b64encode(read_memory(query["addr"][0], length)).decode(),
                    }
                ),
            )
        elif parsed.path == "/api/screenshot":
            if parse_qs(parsed.query).get("format") == ["raw"]:
                self.reply(200, bytes(640 * 400 * 3), "application/octet-stream")
                return
            from io import BytesIO
            from PIL import Image
            png = BytesIO()
            Image.new("RGB", (640, 400)).save(png, "PNG")
            self.reply(200, png.getvalue(), "image/png")
        elif parsed.path == "/api/breakpoints":
            self.reply(
                200,
                json.dumps(
                    {
                        "req": state["seq"],
                        "program_start": state["program_start"],
                        "program_exit": state["program_exit"],
                        "breakpoints": state["breakpoints"],
                        "once": [],
                    }
                ),
            )
        elif parsed.path == "/api/watchpoints":
            self.reply(
                200,
                json.dumps({"req": state["seq"], "watchpoints": state["watchpoints"]}),
            )
        elif parsed.path == "/api/trace":
            query = parse_qs(parsed.query)
            last_n = int(query.get("last_n", ["512"])[0])
            self.reply(
                200,
                json.dumps(
                    {
                        "req": state["seq"],
                        "count": len(state["trace"][-last_n:]),
                        "next": state["trace_total"],
                        "state_seq": state["seq"], "stop_seq": state["seq"],
                        "dropped": 0,
                        "truncated": False,
                        "entries": state["trace"][-last_n:],
                    }
                ),
            )
        elif parsed.path == "/api/version":
            self.reply(
                200,
                json.dumps(
                    {
                        "name": "rust-dos",
                        "version": "1.10.0",
                        "api_version": 1,
                        "features": ["program_stops", "input_waits"],
                    }
                ),
            )
        else:
            self.reply(404, "not found", "text/plain")

    def do_DELETE(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path == "/api/breakpoints":
            addr = query.get("addr", [None])[0]
            if addr is None:
                state["breakpoints"] = []
                state["program_start"] = False
            else:
                state["breakpoints"] = [
                    item for item in state["breakpoints"] if item.get("addr") != addr
                ]
            state["seq"] += 1
            self.reply(
                200,
                json.dumps(
                    {
                        "req": state["seq"],
                        "program_start": state["program_start"],
                        "program_exit": state["program_exit"],
                        "breakpoints": state["breakpoints"],
                        "once": [],
                    }
                ),
            )
        elif parsed.path == "/api/watchpoints":
            addr = query.get("addr", [None])[0]
            if addr is None:
                state["watchpoints"] = []
            else:
                state["watchpoints"] = [
                    item for item in state["watchpoints"] if item.get("addr") != addr
                ]
            state["seq"] += 1
            self.reply(
                200,
                json.dumps({"req": state["seq"], "watchpoints": state["watchpoints"]}),
            )
        else:
            self.reply(404, "not found", "text/plain")

    def do_PUT(self):
        payload = self.body()
        if not state["paused"] or self.headers.get("If-State-Seq") != str(state["seq"]):
            self.reply(409, json.dumps({"error": "stale", "precondition": "state"}))
            return
        if self.path == "/api/memory":
            data = bytes.fromhex(payload["hex"])
            old = read_memory(payload["addr"], len(data))
            if old != bytes.fromhex(payload["expect"]):
                self.reply(409, json.dumps({"error": "unexpected bytes", "found": old.hex()}))
                return
            start = location(payload["addr"])
            state["memory"].update(enumerate(data, start))
            state["seq"] += 1
            self.reply(200, json.dumps({"ok": True, "written": len(data),
                                        "old": old.hex(), "new": data.hex()}))
        elif self.path == "/api/registers":
            state["register_edits"].update(payload)
            state["seq"] += 1
            self.do_GET()
        else:
            self.reply(404, "not found", "text/plain")

    def do_POST(self):
        payload = self.body()
        path = urlparse(self.path).path
        if path == "/api/input/mouse" and self.headers.get("If-State-Seq") != str(state["seq"]):
            self.reply(409, json.dumps({"error": "stale"}))
            return
        if path != "/api/trace":
            state["seq"] += 1
        if path == "/api/breakpoints":
            if "program_exit" in payload:
                state["program_exit"] = payload["program_exit"]
            if payload.get("program_start"):
                state["program_start"] = True
            addr = payload.get("addr")
            if addr is not None:
                state["breakpoints"] = [
                    item for item in state["breakpoints"] if item.get("addr") != addr
                ]
                state["breakpoints"].append(
                    {"addr": addr, "once": bool(payload.get("once"))}
                )
            self.reply(
                200,
                json.dumps(
                    {
                        "req": state["seq"],
                        "program_start": state["program_start"],
                        "program_exit": state["program_exit"],
                        "breakpoints": state["breakpoints"],
                        "once": [],
                    }
                ),
            )
        elif path == "/api/watchpoints":
            addr = payload["addr"]
            state["watchpoints"] = [
                item for item in state["watchpoints"] if item.get("addr") != addr
            ]
            state["watchpoints"].append(
                {"addr": addr, "len": payload.get("len", 1), "value": "0000"}
            )
            self.reply(
                200,
                json.dumps({"req": state["seq"], "watchpoints": state["watchpoints"]}),
            )
        elif path == "/api/control/run":
            # Simulate the brief startup interval when the prompt is visible
            # but a run without queueing would still be refused.
            if payload.get("queue") is not True:
                self.reply(409, json.dumps({"ok": False}))
                return
            image = Path(payload["command"]).read_bytes()
            state["memory"].update(enumerate(image, 0x10100))
            state.update(
                paused=True,
                cs="1000",
                ip="0100",
                cs_ip="1000:0100",
                stop={"reason": "program_start", "op": state["seq"],
                      "program": {"name": payload["command"]}},
            )
            self.reply(
                202,
                json.dumps(
                    {
                        "req": state["seq"],
                        "ok": True,
                        "op": state["seq"],
                        "state_seq": state["seq"],
                        "stop_seq": None,
                    }
                ),
            )
        elif path == "/api/control/resume":
            state.update(paused=False, stop=None)
            self.reply(
                202,
                json.dumps(
                    {
                        "req": state["seq"],
                        "ok": True,
                        "op": state["seq"],
                    }
                ),
            )
        elif path == "/api/control/pause":
            state.update(paused=True, stop={"reason": "pause"})
            self.reply(200, json.dumps(status()))
        elif path == "/api/control/step":
            state.update(paused=True, stop={"reason": "step"})
            n = min(payload["count"], state["trace_remaining"])
            state["trace"].extend({"seq": i, "cs": "1000", "ip": f"{0x0100 + i:04X}"} for i in range(n))
            state["trace_total"] += n
            state["trace_remaining"] -= n
            state["ip"] = "0103"
            state["cs_ip"] = state["cs"] + ":0103"
            self.reply(
                200,
                json.dumps(
                    {
                        "req": state["seq"],
                        "paused": True,
                        "cs_ip": state["cs_ip"],
                        "reason": "step",
                        "state_seq": state["seq"], "stop_seq": state["seq"],
                        "registers": {},
                    }
                ),
            )
        elif path == "/api/input/type":
            self.reply(200, json.dumps({"req": state["seq"], "ok": True, "done": True}))
        elif path == "/api/input/key":
            state["keys"].append(payload)
            self.reply(200, json.dumps({"req": state["seq"], "ok": True, "done": True}))
        elif path == "/api/input/mouse":
            state["mouse"].append(payload)
            self.reply(200, json.dumps({"req": state["seq"], "ok": True, "done": True}))
        elif path == "/api/trace":
            if payload.get("clear"):
                state["trace"] = []
            state["trace_remaining"] = payload["count"]
            self.reply(200, json.dumps(trace_status()))
        elif path in ("/api/state/save", "/api/state/load"):
            if payload.get("check_files") is not True:
                return self.reply(400, "{}")
            header = {"media": [{"drive": "C", "folder": os.getcwd(), "files_recorded": 1}]}
            if path == "/api/state/save":
                with open(payload["path"], "wb") as handle:
                    handle.write(b"STATE")
                action = "saved"
            else:
                if payload.get("strict_match") is not True:
                    return self.reply(400, "{}")
                state.update(program_exit=False, breakpoints=[], watchpoints=[], keys=[])
                action = "loaded"
            self.reply(200, json.dumps({"req": state["seq"], "ok": True,
                                       action: payload["path"], "header": header}))
        elif path == "/api/control/quit":
            self.reply(200, json.dumps({"ok": True, "shutting_down": True}))
            self.server.shutdown()
        else:
            self.reply(404, "not found", "text/plain")


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        print(
            f"Debug server listening on http://127.0.0.1:{server.server_port}/",
            flush=True,
        )
        server.serve_forever(poll_interval=0.01)
    sys.exit(0)
