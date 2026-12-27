"""Laptop-side command line and text dashboard."""
import argparse
import base64
import json
import os
import socket
import sys
import tempfile
import time
import uuid

from .common import CHUNK, VERSION, sha256_file


class Client:
    def __init__(self, token, port=8765):
        self.token = token
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=60)
        self.stream = self.sock.makefile("rwb")

    def call(self, intent, **args):
        msg = {"v": VERSION, "id": uuid.uuid4().hex, "token": self.token,
               "intent": intent, "args": args}
        self.stream.write(json.dumps(msg).encode() + b"\n")
        self.stream.flush()
        line = self.stream.readline()
        if not line:
            raise ConnectionError("daemon closed the connection (is it running?)")
        reply = json.loads(line)
        if not reply["ok"]:
            raise RuntimeError(reply["error"])
        return reply["result"]

    def put(self, local, remote):
        size = os.path.getsize(local)
        uid = self.call("file.put.begin", path=remote, size=size,
                        sha256=sha256_file(local))["upload"]
        offset = 0
        with open(local, "rb") as f:
            while block := f.read(CHUNK):
                self.call("file.put.chunk", upload=uid, offset=offset,
                          data=base64.b64encode(block).decode())
                offset += len(block)
        return self.call("file.put.commit", upload=uid)

    def get(self, remote, local):
        info = self.call("file.stat", path=remote)
        folder = os.path.dirname(os.path.abspath(local))
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".part-")
        try:
            with os.fdopen(fd, "wb") as f:
                while f.tell() < info["size"]:
                    reply = self.call("file.read", path=remote, offset=f.tell())
                    block = base64.b64decode(reply["data"])
                    if not block:
                        break
                    f.write(block)
                f.flush()
                os.fsync(f.fileno())
            if sha256_file(tmp) != info["sha256"]:
                raise RuntimeError("checksum mismatch; destination left unchanged")
            os.replace(tmp, local)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return {"saved": local}


def dashboard(client, once=False):
    while True:
        h, procs = client.call("health"), client.call("proc.status")
        errors = [e for e in client.call("events", since=0) if e["topic"] == "error"]
        audit = client.call("audit", lines=8)
        battery = h["battery"] or {}
        if not once:
            print("\033[2J\033[H", end="")
        print("IMGN8 status  (Ctrl-C to quit)")
        print(f"memory free: {h['mem_available_mb']} MB   disk free: {h['disk_free_mb']} MB")
        print(f"load: {h['load']}   battery: {battery.get('percentage')}%   "
              f"temp: {battery.get('temperature')} C")
        print("\nPROCESSES")
        for name, state in procs.items():
            print(f"  {name:20} {state}")
        print("\nRECENT ERRORS")
        for e in errors[-5:] or [{"message": "none"}]:
            print("  " + _safe(e["message"]))
        print("\nAUDIT")
        for line in audit:
            print("  " + _safe(line))
        if once:
            return
        time.sleep(3)


def _safe(text):
    """Strip control characters so logged text cannot drive the terminal."""
    return "".join(c for c in text if c.isprintable())


def main():
    ap = argparse.ArgumentParser(prog="imgn8")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token-file", default=os.path.expanduser("~/.imgn8-token"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dashboard")
    d.add_argument("--once", action="store_true")
    for name in ("put", "get"):
        p = sub.add_parser(name)
        p.add_argument("source")
        p.add_argument("dest")
    c = sub.add_parser("call", help="call <intent> '<json args>'")
    c.add_argument("intent")
    c.add_argument("args", nargs="?", default="{}")
    opts = ap.parse_args()
    try:
        with open(opts.token_file) as f:
            client = Client(f.read().strip(), opts.port)
        if opts.cmd == "dashboard":
            dashboard(client, opts.once)
        elif opts.cmd == "call":
            print(json.dumps(client.call(opts.intent, **json.loads(opts.args)), indent=2))
        else:
            print(getattr(client, opts.cmd)(opts.source, opts.dest))
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
