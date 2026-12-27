"""Phone-side execution engine. Listens on loopback only; reach it via adb forward."""
import argparse
import collections
import contextlib
import fcntl
import hmac
import json
import os
import secrets
import signal
import socketserver
import subprocess
import threading

from . import services
from .common import (MAX_LINE, Refused, atomic_write, log_json, private_dir, tail,
                     validate)

DEFAULT_HOME = os.path.expanduser("~/.imgn8")


class Engine:
    def __init__(self, home, config):
        self.home = private_dir(home)
        self.logs = private_dir(os.path.join(home, "logs"))
        self.root = private_dir(os.path.join(home, "shared"))
        state = private_dir(os.path.join(home, "state"))
        self.audit = os.path.join(self.logs, "audit.log")
        self.tokens = self._tokens(os.path.join(home, "tokens.json"))
        self.commands = config.get("commands", {})
        self.broker = services.Broker()
        self.broker.subscribe(
            lambda e: log_json(os.path.join(self.logs, "system.log"), e))
        self.procs = services.ProcessManager(
            config.get("processes", {}), self.logs,
            os.path.join(state, "procs.json"), self.broker)
        self.windows = services.Windows()
        self.files = services.Transfers(self.root)
        self.wake = services.WakeLock(self.audit)
        self.boot = secrets.token_hex(8)  # changes on restart: event numbers reset
        self.done = collections.OrderedDict()  # id -> reply, so retries do not rerun
        self.running = set()
        self.done_lock = threading.Lock()

    @staticmethod
    def _tokens(path):
        if not os.path.exists(path):
            tokens = {"admin": secrets.token_urlsafe(32), "read": secrets.token_urlsafe(32)}
            atomic_write(path, json.dumps(tokens, indent=2).encode())
        os.chmod(path, 0o600)
        with open(path) as f:
            return json.load(f)

    def role_of(self, token):
        for role, known in self.tokens.items():
            if hmac.compare_digest(token.encode(), known.encode()):
                return role
        return None

    def run_command(self, name):
        if name not in self.commands:
            raise Refused("command is not in the config")
        try:
            r = subprocess.run(self.commands[name], capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=30, cwd=self.root)
        except subprocess.TimeoutExpired:
            raise Refused("command timed out after 30s")
        except OSError as e:
            raise Refused(f"cannot run: {e.strerror}")
        return {"exit": r.returncode,
                "stdout": r.stdout[-20000:].decode(errors="replace"),
                "stderr": r.stderr[-20000:].decode(errors="replace")}

    def dispatch(self, intent, a):
        table = {
            "ping": lambda: "pong",
            "health": lambda: services.health(self.root),
            "logs": lambda: tail(os.path.join(self.logs, a["name"] + ".log"), a["lines"]),
            "audit": lambda: tail(self.audit, a["lines"]),
            "events": lambda: self.broker.since(a["since"]),
            "publish": lambda: self.broker.publish(a["topic"], a["message"]),
            "run": lambda: self.run_command(a["command"]),
            "proc.start": lambda: self.procs.start(a["name"]),
            "proc.stop": lambda: self.procs.stop(a["name"]),
            "proc.status": self.procs.status,
            "win.list": self.windows.list,
            "win.open": lambda: self.windows.open(a["name"]),
            "win.focus": lambda: self.windows.focus(a["name"]),
            "win.layout": lambda: self.windows.layout(a["layout"]),
            "win.split": lambda: self.windows.split(a["name"], a["direction"]),
            "file.put.begin": lambda: self.files.begin(a["path"], a["size"], a["sha256"]),
            "file.put.chunk": lambda: self.files.chunk(a["upload"], a["offset"], a["data"]),
            "file.put.commit": lambda: self.files.commit(a["upload"]),
            "file.stat": lambda: self.files.stat(a["path"]),
            "file.read": lambda: self.files.read(a["path"], a["offset"]),
            "wake.acquire": lambda: self.wake.acquire(a["seconds"]),
            "wake.release": self.wake.release,
        }
        return table[intent]()

    def once(self, key, intent, args):
        """Run an admin request once per id; a repeat gets the first outcome."""
        with self.done_lock:
            if key in self.done:
                ok, value = self.done[key]
                if ok:
                    return value
                raise value
            if key in self.running:
                raise Refused("that request is still running", "busy")
            self.running.add(key)
        outcome = (False, Refused("the first attempt failed; see system log", "internal"))
        try:
            result = self.dispatch(intent, args)
            outcome = (True, result)
            return result
        except Refused as e:
            outcome = (False, e)
            raise
        finally:
            with self.done_lock:
                self.running.discard(key)
                self.done[key] = outcome
                while len(self.done) > 200:
                    self.done.popitem(last=False)

    def handle(self, line):
        ident, intent, role = None, None, None
        try:
            try:
                msg = json.loads(line)
            except (ValueError, RecursionError):
                raise Refused("not valid JSON", "bad_request")
            if isinstance(msg, dict) and isinstance(msg.get("id"), str):
                ident = msg["id"][:64]
            intent, args, needed = validate(msg)
            role = self.role_of(msg["token"])
            if role is None:
                raise Refused("bad token", "unauthorized")
            if needed == "admin" and role != "admin":
                raise Refused("this token is read-only", "forbidden")
            if needed == "admin" and not intent.startswith("file."):
                result = self.once((ident, intent, json.dumps(args, sort_keys=True)),
                                   intent, args)
            else:
                result = self.dispatch(intent, args)
            reply = {"id": ident, "ok": True, "result": result}
        except Refused as e:
            reply = {"id": ident, "ok": False, "error": str(e), "code": e.code}
        except Exception as e:
            self.broker.publish("error", f"{intent}: {type(e).__name__}: {e}")
            reply = {"id": ident, "ok": False, "error": "internal error; see system log",
                     "code": "internal"}
        if intent not in ("file.put.chunk", "file.read", "events", "ping"):
            log_json(self.audit, {"intent": intent, "role": role, "ok": reply["ok"],
                                  "error": reply.get("error")})
        reply["boot"] = self.boot
        return reply


class Handler(socketserver.StreamRequestHandler):
    timeout = 60

    def send_error(self, message, code):
        reply = {"id": None, "ok": False, "error": message, "code": code}
        self.wfile.write(json.dumps(reply).encode() + b"\n")

    def handle(self):
        try:
            while line := self.rfile.readline(MAX_LINE + 1):
                if len(line) > MAX_LINE:
                    self.send_error("request is too large", "too_large")
                    while line and not line.endswith(b"\n"):  # drain, so the reply arrives
                        line = self.rfile.readline(MAX_LINE)
                    return
                reply = self.server.engine.handle(line)
                self.wfile.write(json.dumps(reply).encode() + b"\n")
        except OSError:
            pass  # client went away or timed out


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    slots = threading.BoundedSemaphore(16)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            with contextlib.suppress(OSError):
                request.sendall(b'{"id": null, "ok": false, "code": "busy", '
                                b'"error": "too many connections"}\n')
            self.shutdown_request(request)
            return
        super().process_request(request, address)

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default=DEFAULT_HOME)
    ap.add_argument("--config", required=True)
    ap.add_argument("--port", type=int, default=8765)
    opts = ap.parse_args()
    os.umask(0o077)
    private_dir(opts.home)
    lock = os.open(os.path.join(opts.home, "daemon.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("daemon is already running")
    os.ftruncate(lock, 0)
    os.write(lock, str(os.getpid()).encode())
    with open(opts.config) as f:
        config = json.load(f)
    done = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: done.set())
    engine = Engine(opts.home, config)  # tokens must exist before we listen
    with Server(("127.0.0.1", opts.port), Handler) as server:
        server.engine = engine
        threading.Thread(target=server.serve_forever, daemon=True).start()
        engine.broker.publish("system", "daemon started")
        try:
            while not done.wait(1):
                engine.procs.supervise()
        finally:
            server.shutdown()
            engine.procs.stop_all()
            engine.wake.release()
            engine.broker.publish("system", "daemon stopped")


if __name__ == "__main__":
    main()
