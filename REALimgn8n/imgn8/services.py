"""Broker, process manager, window manager, transfers, wake lock, telemetry."""
import base64
import collections
import contextlib
import hashlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import threading
import time

from .common import CHUNK, Refused, atomic_write, log_json, sha256_file


class Broker:
    """In-memory publish/subscribe with a bounded history that clients poll."""

    def __init__(self, keep=500):
        self.history = collections.deque(maxlen=keep)
        self.subscribers = []
        self.seq = 0
        self.lock = threading.Lock()

    def subscribe(self, callback):
        self.subscribers.append(callback)

    def publish(self, topic, message):
        with self.lock:
            self.seq += 1
            event = {"seq": self.seq, "topic": topic[:80], "message": message[:2000]}
            self.history.append(event)
        for callback in self.subscribers:
            with contextlib.suppress(Exception):
                callback(event)
        return event["seq"]

    def since(self, seq):
        with self.lock:
            return [e for e in self.history if e["seq"] > seq]


def _start_time(pid):
    """Kernel start time, used so a reused PID is never mistaken for our child."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _kill_group(pid, sig):
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, sig)


class ProcessManager:
    """Runs only processes named in the config; restarts them if they crash."""
    STABLE = 60  # a run this long (seconds) clears the crash count

    def __init__(self, specs, logs, state_file, broker):
        self.specs, self.logs, self.state_file, self.broker = specs, logs, state_file, broker
        self.procs, self.wanted, self.failures, self.retry_at = {}, set(), {}, {}
        self.started = {}
        self.lock = threading.RLock()
        self._kill_orphans()

    def _kill_orphans(self):
        try:
            with open(self.state_file) as f:
                old = json.load(f)
        except (OSError, ValueError):
            return
        for name, item in old.items():
            # A dead leader can leave its group behind; a reused PID is skipped.
            if _start_time(item["pid"]) in (item["start"], None):
                _kill_group(item["pid"], signal.SIGKILL)
                self.broker.publish("process", f"cleaned up {name}")

    def _save(self):
        state = {n: {"pid": p.pid, "start": _start_time(p.pid)}
                 for n, p in self.procs.items() if p.poll() is None}
        atomic_write(self.state_file, json.dumps(state).encode())

    def _spawn(self, name):
        fd = os.open(os.path.join(self.logs, name + ".log"),
                     os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        try:
            self.procs[name] = subprocess.Popen(
                self.specs[name]["argv"], stdin=subprocess.DEVNULL, stdout=fd,
                stderr=fd, start_new_session=True)
        except OSError as e:
            raise Refused(f"cannot start {name}: {e.strerror}")
        finally:
            os.close(fd)
        self.started[name] = time.monotonic()
        self._save()
        self.broker.publish("process", f"started {name}")

    def start(self, name):
        with self.lock:
            if name not in self.specs:
                raise Refused("process is not in the config")
            self.wanted.add(name)
            self.failures[name] = 0
            self.retry_at.pop(name, None)
            proc = self.procs.get(name)
            if proc and proc.poll() is not None:
                _kill_group(proc.pid, signal.SIGKILL)
            if name not in self.procs or self.procs[name].poll() is not None:
                self._spawn(name)
            return {"pid": self.procs[name].pid}

    def stop(self, name):
        with self.lock:
            if name not in self.specs:
                raise Refused("process is not in the config")
            self.wanted.discard(name)
            proc = self.procs.pop(name, None)
            if proc:
                _kill_group(proc.pid, signal.SIGTERM)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=5)
                _kill_group(proc.pid, signal.SIGKILL)  # catch grandchildren
                proc.wait()
            self._save()
            return {"stopped": name}

    def supervise(self):
        """Called about once a second. Backs off, gives up after 5 failures."""
        with self.lock:
            for name in list(self.wanted):
                proc = self.procs.get(name)
                if proc and proc.poll() is None:
                    continue
                if name not in self.retry_at:
                    if proc:
                        _kill_group(proc.pid, signal.SIGKILL)  # leftover children
                    if time.monotonic() - self.started.get(name, 0) >= self.STABLE:
                        self.failures[name] = 0
                    self.failures[name] += 1
                    if self.failures[name] > 5:
                        self.wanted.discard(name)
                        self.broker.publish("error", f"{name} keeps failing; gave up")
                        continue
                    self.retry_at[name] = time.monotonic() + 2 ** (self.failures[name] - 1)
                    self.broker.publish("error", f"{name} exited; will restart")
                elif time.monotonic() >= self.retry_at[name]:
                    del self.retry_at[name]
                    try:
                        self._spawn(name)
                    except Refused as e:
                        self.broker.publish("error", str(e))

    def status(self):
        with self.lock:
            out = {}
            for name in self.specs:
                p = self.procs.get(name)
                out[name] = ("running" if p and p.poll() is None
                             else "restarting" if name in self.wanted else "stopped")
            return out

    def stop_all(self):
        for name in list(self.procs):
            self.stop(name)


class Windows:
    """Terminal windows and pane layouts through tmux (not Android app windows)."""
    SESSION = "imgn8"
    LAYOUTS = ("even-horizontal", "even-vertical", "main-horizontal",
               "main-vertical", "tiled")

    def _tmux(self, *args, check=True):
        if not shutil.which("tmux"):
            raise Refused("tmux is not installed")
        r = subprocess.run(["tmux", *args], capture_output=True, text=True, timeout=10)
        if check and r.returncode:
            raise Refused(r.stderr.strip() or "tmux failed")
        return r

    def _ensure(self):
        if self._tmux("has-session", "-t", self.SESSION, check=False).returncode:
            self._tmux("new-session", "-d", "-s", self.SESSION, "-n", "main")

    def list(self):
        self._ensure()
        rows = self._tmux("list-windows", "-t", self.SESSION, "-F",
                          "#{window_active} #{window_panes} #{window_name}").stdout
        return [{"name": name, "active": active == "1", "panes": int(panes)}
                for active, panes, name in (r.split(" ", 2) for r in rows.splitlines())]

    def open(self, name):
        if any(w["name"] == name for w in self.list()):
            raise Refused("window already exists")
        self._tmux("new-window", "-t", self.SESSION + ":", "-n", name)
        return {"opened": name}

    def focus(self, name):
        self._ensure()
        self._tmux("select-window", "-t", f"{self.SESSION}:={name}")
        return {"focused": name}

    def split(self, name, direction):
        if direction not in ("side", "stack"):
            raise Refused("direction must be side or stack")
        self._ensure()
        self._tmux("split-window", "-h" if direction == "side" else "-v",
                   "-t", f"{self.SESSION}:={name}")
        return {"split": name}

    def layout(self, layout):
        if layout not in self.LAYOUTS:
            raise Refused(f"layout must be one of {self.LAYOUTS}")
        self._ensure()
        self._tmux("select-layout", "-t", self.SESSION, layout)
        return {"layout": layout}


class Transfers:
    """Chunked, checksummed, atomic file transfer confined to one folder."""
    LIMIT = 200 * 1024 * 1024

    def __init__(self, root):
        self.root = os.path.realpath(root)
        self.uploads = {}
        self.lock = threading.Lock()
        for folder, _, files in os.walk(self.root):  # clear interrupted uploads
            for name in files:
                if name.startswith(".part-"):
                    os.unlink(os.path.join(folder, name))

    def path(self, relative):
        full = os.path.realpath(os.path.join(self.root, relative))
        if (not full.startswith(self.root + os.sep)
                or os.path.basename(full).startswith(".part-")):
            raise Refused("path is outside the shared folder or reserved")
        return full

    def begin(self, relative, size, sha):
        target = self.path(relative)
        if size > self.LIMIT:
            raise Refused("file is too large")
        with self.lock:
            if len(self.uploads) >= 8:  # drop the oldest abandoned upload
                old = self.uploads.pop(next(iter(self.uploads)))
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(old["tmp"])
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            uid = secrets.token_hex(8)
            tmp = os.path.join(os.path.dirname(target), ".part-" + uid)
            os.close(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            self.uploads[uid] = {"tmp": tmp, "target": target, "size": size,
                                 "sha": sha, "got": 0}
        return {"upload": uid}

    def chunk(self, uid, offset, data):
        with self.lock:
            up = self.uploads.get(uid)
            if not up or offset != up["got"]:
                raise Refused("unknown upload or wrong offset")
            try:
                raw = base64.b64decode(data, validate=True)
            except ValueError:
                raise Refused("data is not valid base64")
            if len(raw) > CHUNK or up["got"] + len(raw) > up["size"]:
                raise Refused("chunk too large")
            with open(up["tmp"], "ab") as f:
                f.write(raw)
            up["got"] += len(raw)
            return {"received": up["got"]}

    def commit(self, uid):
        with self.lock:
            up = self.uploads.pop(uid, None)
            if not up:
                raise Refused("unknown upload")
            try:
                if up["got"] != up["size"] or sha256_file(up["tmp"]) != up["sha"]:
                    raise Refused("verification failed; destination left unchanged")
                with open(up["tmp"], "rb") as f:
                    os.fsync(f.fileno())
                os.replace(up["tmp"], up["target"])
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(up["tmp"])
        return {"saved": os.path.relpath(up["target"], self.root)}

    def stat(self, relative):
        full = self.path(relative)
        if not os.path.isfile(full):
            raise Refused("no such file")
        return {"size": os.path.getsize(full), "sha256": sha256_file(full)}

    def read(self, relative, offset):
        full = self.path(relative)
        if not os.path.isfile(full):
            raise Refused("no such file")
        with open(full, "rb") as f:
            f.seek(offset)
            return {"data": base64.b64encode(f.read(CHUNK)).decode()}


class WakeLock:
    """Termux wake lock that always expires."""
    MAX = 3600

    def __init__(self, log, runner=subprocess.run):
        self.log, self.run, self.timer = log, runner, None
        self.lock = threading.Lock()

    def _call(self, command):
        if not shutil.which(command):
            raise Refused(f"{command} not found (Termux only)")
        self.run([command], timeout=10, check=True)

    def acquire(self, seconds):
        if not 1 <= seconds <= self.MAX:
            raise Refused(f"seconds must be 1..{self.MAX}")
        with self.lock:
            self._call("termux-wake-lock")
            if self.timer:
                self.timer.cancel()
            self.timer = threading.Timer(seconds, self.release)
            self.timer.daemon = True
            self.timer.start()
        log_json(self.log, {"wake": "acquired", "seconds": seconds})
        return {"held_for": seconds}

    def release(self):
        with self.lock:
            if not self.timer:
                return {"held": False}
            self.timer.cancel()
            self._call("termux-wake-unlock")
            self.timer = None
        log_json(self.log, {"wake": "released"})
        return {"held": False}


def health(root):
    """Best-effort metrics; a field is null where the device will not expose it."""
    out = {"time": int(time.time()), "disk_free_mb": shutil.disk_usage(root).free >> 20,
           "load": None, "mem_available_mb": None, "battery": None}
    with contextlib.suppress(OSError, AttributeError):  # missing on some Android
        out["load"] = os.getloadavg()
    with contextlib.suppress(OSError, ValueError), open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                out["mem_available_mb"] = int(line.split()[1]) // 1024
    if shutil.which("termux-battery-status"):  # needs the Termux:API app
        with contextlib.suppress(Exception):
            r = subprocess.run(["termux-battery-status"], capture_output=True,
                               timeout=5, check=True)
            out["battery"] = json.loads(r.stdout)
    return out
