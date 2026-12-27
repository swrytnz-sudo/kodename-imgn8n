"""Run from the project folder: python -m unittest -v tests.test_e2e"""
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from imgn8.client import Client

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.port = free_port()
        self.addCleanup(self.stop)  # runs even if setUp fails part way
        self.daemon = None
        self.start()
        self.c = self.client("admin")

    def stop(self):
        if self.daemon and self.daemon.poll() is None:
            self.daemon.terminate()
            self.daemon.wait(15)
        shutil.rmtree(self.tmp)

    def start(self):
        self.daemon = subprocess.Popen(
            [sys.executable, "-m", "imgn8.daemon", "--home", self.home, "--port",
             str(self.port), "--config", "config/config.json"], cwd=PROJECT)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 1).close()
                return
            except OSError:
                time.sleep(0.05)
        self.fail("daemon did not start")

    def client(self, role):
        with open(os.path.join(self.home, "tokens.json")) as f:
            return Client(json.load(f)[role], self.port)

    def refused(self, client, intent, **args):
        with self.assertRaises(RuntimeError):
            client.call(intent, **args)

    def test_commands_and_authorization(self):
        self.assertEqual(self.c.call("ping"), "pong")
        self.assertEqual(self.c.call("run", command="uptime")["exit"], 0)
        self.refused(self.c, "run", command="rm")
        self.refused(self.c, "run", command="uptime", extra="x")
        self.refused(self.c, "logs", name="../tokens", lines=5)
        self.refused(Client("wrong", self.port), "ping")
        self.refused(self.client("read"), "run", command="uptime")
        self.assertIn("disk_free_mb", self.client("read").call("health"))
        self.assertTrue(self.c.call("audit", lines=20))
        mode = os.stat(os.path.join(self.home, "tokens.json")).st_mode
        self.assertEqual(stat.S_IMODE(mode), 0o600)

    def test_errors_limits_and_retries(self):
        def raw(sock_file, data):
            sock_file.write(data + b"\n")
            sock_file.flush()
            return json.loads(sock_file.readline())

        def connect():
            s = socket.create_connection(("127.0.0.1", self.port), 10)
            self.addCleanup(s.close)
            f = s.makefile("rwb")
            self.addCleanup(f.close)
            return f

        self.assertEqual(raw(connect(), b"nope")["code"], "bad_request")
        self.assertEqual(raw(connect(), b"x" * 1_100_000)["code"], "too_large")
        msg = json.dumps({"v": 1, "id": "same", "token": self.c.token,
                          "intent": "publish", "args": {"topic": "t", "message": "m"}})
        f = connect()
        first, again = raw(f, msg.encode()), raw(f, msg.encode())
        self.assertEqual(first["result"], again["result"])
        self.assertEqual(first["boot"], again["boot"])
        held = [connect() for _ in range(20)]
        codes = []
        for f in held[-3:]:
            codes.append(json.loads(f.readline())["code"])
        self.assertEqual(codes, ["busy"] * 3)

    def test_files(self):
        src, out = os.path.join(self.tmp, "src"), os.path.join(self.tmp, "out")
        data = os.urandom(700_000)
        with open(src, "wb") as f:
            f.write(data)
        self.c.put(src, "a/b.bin")
        self.c.get("a/b.bin", out)
        with open(out, "rb") as f:
            self.assertEqual(f.read(), data)
        self.refused(self.c, "file.put.begin", path="../x", size=1, sha256="0")
        uid = self.c.call("file.put.begin", path="a/b.bin", size=3, sha256="bad")["upload"]
        self.c.call("file.put.chunk", upload=uid, offset=0, data="YWJj")
        self.refused(self.c, "file.put.commit", upload=uid)
        self.assertEqual(self.c.call("file.stat", path="a/b.bin")["size"], len(data))

    def test_processes_restart_and_crash_recovery(self):
        first = self.c.call("proc.start", name="heartbeat")["pid"]
        os.killpg(first, signal.SIGKILL)
        time.sleep(3.5)
        self.assertEqual(self.c.call("proc.status")["heartbeat"], "running")
        second = self.c.call("proc.start", name="heartbeat")["pid"]
        self.assertNotEqual(first, second)
        self.c.call("file.put.begin", path="half", size=10, sha256="x")
        self.daemon.kill()
        self.daemon.wait()
        self.start()
        time.sleep(0.5)
        self.assertFalse(alive(second))
        shared = os.path.join(self.home, "shared")
        self.assertEqual(os.listdir(shared), [])

    def test_clean_shutdown(self):
        pid = self.c.call("proc.start", name="heartbeat")["pid"]
        self.daemon.terminate()
        self.assertEqual(self.daemon.wait(15), 0)
        self.assertFalse(alive(pid))

    @unittest.skipUnless(shutil.which("tmux"), "tmux not installed")
    def test_windows(self):
        # separate tmux server so a real session is never touched
        old = os.environ.get("TMUX_TMPDIR")
        os.environ["TMUX_TMPDIR"] = self.tmp
        try:
            self.daemon.terminate()
            self.daemon.wait(15)
            self.start()
            c = self.client("admin")
            c.call("win.open", name="work")
            c.call("win.focus", name="work")
            c.call("win.split", name="work", direction="side")
            self.assertIn({"name": "work", "active": True, "panes": 2}, c.call("win.list"))
            c.call("win.layout", layout="tiled")
            subprocess.run(["tmux", "kill-server"], check=False)
        finally:
            if old is None:
                del os.environ["TMUX_TMPDIR"]
            else:
                os.environ["TMUX_TMPDIR"] = old


def alive(pid):
    """True if the process exists and is not a zombie."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


if __name__ == "__main__":
    unittest.main()
