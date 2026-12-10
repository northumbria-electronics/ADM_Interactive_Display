"""FR12: ADM keeps running through unexpected errors and is restarted if
its runtime thread dies without being asked to stop."""
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import main
from dashboard import runtime


class TestMainLoopSurvivesErrors(unittest.TestCase):
    def test_one_failing_cycle_does_not_stop_adm(self):
        app = main.ADMApplication.__new__(main.ADMApplication)
        app.running = True
        app.start = lambda: None
        app.stop = lambda: setattr(app, "running", False)
        calls = {"n": 0}

        def cycle():
            calls["n"] += 1
            if calls["n"] == 3:
                raise ValueError("unexpected error in one cycle")
            if calls["n"] >= 10:
                app.running = False

        app._run_one_cycle = cycle
        with self.assertLogs("ADM", level="ERROR"):
            app.run()
        self.assertEqual(calls["n"], 10)


class FakeApplication:
    """Stand-in ADMApplication whose run() can be made to die."""
    instances = []

    def __init__(self, site_id=None):
        self.site_id = site_id
        self.running = False
        self.lidar_node = MagicMock()
        self.die = threading.Event()
        FakeApplication.instances.append(self)

    def run(self):
        self.running = True
        while self.running and not self.die.is_set():
            time.sleep(0.01)
        self.running = False


class TestSupervisor(unittest.TestCase):
    def setUp(self):
        FakeApplication.instances = []
        self.patch = patch.object(runtime, "ADMApplication", FakeApplication)
        self.patch.start()
        self.manager = runtime.RuntimeManager()
        self.manager.supervise_interval_s = 0.1

    def tearDown(self):
        self.manager.shutdown()
        self.patch.stop()

    def test_dead_runtime_is_restarted(self):
        self.assertTrue(self.manager.start("site_a")["success"])
        with self.assertLogs("ADM", level="ERROR"):
            FakeApplication.instances[0].die.set()   # crash
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and len(FakeApplication.instances) < 2:
                time.sleep(0.05)
        self.assertEqual(len(FakeApplication.instances), 2)
        self.assertEqual(FakeApplication.instances[1].site_id, "site_a")
        time.sleep(0.2)
        self.assertTrue(self.manager.is_running())

    def test_explicit_stop_is_not_undone(self):
        self.manager.start("site_a")
        self.manager.stop()
        time.sleep(0.5)
        self.assertEqual(len(FakeApplication.instances), 1)
        self.assertFalse(self.manager.is_running())


if __name__ == "__main__":
    unittest.main()
