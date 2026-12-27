"""Crash counting and leftover-child cleanup."""
import os
import tempfile
import time
import unittest
from unittest import mock

from imgn8 import services
from tests.test_e2e import alive


class Health(unittest.TestCase):
    def test_works_without_getloadavg(self):
        with mock.patch.object(os, "getloadavg", create=True) as load:
            del os.getloadavg
            self.assertIsNone(services.health(tempfile.gettempdir())["load"])
            del load


class Processes(unittest.TestCase):
    def make(self, script):
        tmp = tempfile.mkdtemp()
        pm = services.ProcessManager({"p": {"argv": ["sh", "-c", script]}}, tmp,
                                     os.path.join(tmp, "state.json"), services.Broker())
        self.addCleanup(pm.stop_all)
        return tmp, pm

    def test_stable_run_clears_crash_count(self):
        _, pm = self.make("sleep 30")
        pm.start("p")
        pm.failures["p"] = 5
        pm.started["p"] -= pm.STABLE
        pm.procs["p"].kill()
        pm.procs["p"].wait()
        pm.supervise()
        self.assertEqual(pm.failures["p"], 1)
        self.assertEqual(pm.status()["p"], "restarting")

    def test_leftover_children_are_killed(self):
        tmp, pm = self.make("true")
        pidfile = os.path.join(tmp, "child")
        pm.specs["p"]["argv"][2] = f"sleep 30 & echo $! > {pidfile}"
        pm.start("p")
        pm.procs["p"].wait()
        with open(pidfile) as f:
            child = int(f.read())
        self.assertTrue(alive(child))
        pm.supervise()
        time.sleep(0.5)
        self.assertFalse(alive(child))
