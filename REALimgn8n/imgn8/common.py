"""Command format, validation, atomic writes, locking, logging."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import tempfile
import threading
import time

VERSION = 1
MAX_LINE = 1024 * 1024
CHUNK = 256 * 1024

# intent -> (minimum role, {argument: type}); every listed argument is required
INTENTS = {
    "ping": ("read", {}),
    "health": ("read", {}),
    "logs": ("read", {"name": str, "lines": int}),
    "audit": ("read", {"lines": int}),
    "events": ("read", {"since": int}),
    "publish": ("admin", {"topic": str, "message": str}),
    "run": ("admin", {"command": str}),
    "proc.start": ("admin", {"name": str}),
    "proc.stop": ("admin", {"name": str}),
    "proc.status": ("read", {}),
    "win.list": ("read", {}),
    "win.open": ("admin", {"name": str}),
    "win.focus": ("admin", {"name": str}),
    "win.layout": ("admin", {"layout": str}),
    "win.split": ("admin", {"name": str, "direction": str}),
    "file.put.begin": ("admin", {"path": str, "size": int, "sha256": str}),
    "file.put.chunk": ("admin", {"upload": str, "offset": int, "data": str}),
    "file.put.commit": ("admin", {"upload": str}),
    "file.stat": ("read", {"path": str}),
    "file.read": ("read", {"path": str, "offset": int}),
    "wake.acquire": ("admin", {"seconds": int}),
    "wake.release": ("admin", {}),
}
NAME = re.compile(r"[A-Za-z0-9_-]{1,40}")


class Refused(Exception):
    """An expected error that is safe to show to the caller.

    Codes: refused, bad_request, unauthorized, forbidden, too_large, busy, internal.
    """

    def __init__(self, message, code="refused"):
        super().__init__(message)
        self.code = code


def validate(msg):
    """Return (intent, args, required_role), or raise Refused."""
    if not isinstance(msg, dict) or set(msg) != {"v", "id", "token", "intent", "args"}:
        raise Refused("message needs exactly: v, id, token, intent, args", "bad_request")
    if msg["v"] != VERSION:
        raise Refused("unsupported protocol version", "bad_request")
    if not isinstance(msg["id"], str) or not isinstance(msg["token"], str):
        raise Refused("id and token must be strings", "bad_request")
    intent, args = msg["intent"], msg["args"]
    if not isinstance(intent, str) or intent not in INTENTS:
        raise Refused("unknown intent", "bad_request")
    role, schema = INTENTS[intent]
    if not isinstance(args, dict) or set(args) != set(schema):
        raise Refused(f"{intent} takes arguments: {sorted(schema)}", "bad_request")
    for key, kind in schema.items():
        if type(args[key]) is not kind:
            raise Refused(f"{key} must be {kind.__name__}", "bad_request")
        if kind is int and args[key] < 0:
            raise Refused(f"{key} must not be negative", "bad_request")
        if key in ("name", "command") and not NAME.fullmatch(args[key]):
            raise Refused(f"invalid {key}", "bad_request")
    return intent, args, role


def private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def atomic_write(path, data):
    """Write to a temp file, flush to disk, then rename into place (mode 0600)."""
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


@contextlib.contextmanager
def locked(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


_log_lock = threading.Lock()


def log_json(path, record, limit=1_000_000):
    """Append one JSON line; keep one rotated copy."""
    line = json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **record}) + "\n"
    with _log_lock, locked(path + ".lock"):
        if os.path.exists(path) and os.path.getsize(path) > limit:
            os.replace(path, path + ".1")
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(line)


def tail(path, lines):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 64 * 1024))
            text = f.read().decode(errors="replace")
    except FileNotFoundError:
        return []
    return text.splitlines()[-min(lines, 500):] if lines else []
