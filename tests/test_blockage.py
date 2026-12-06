from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from warehouse_sim.agent import Observation
from warehouse_sim.blockage import E12Driver, run_blockage
from warehouse_sim.messages import Kind, Message
from warehouse_sim.runner import ROOT

SETTINGS = json.loads((ROOT / "configs/e12_demo.json").read_text(encoding="utf-8"))


class BlockageTest(unittest.TestCase):
    def test_paired_road_report_avoids_backtracking(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            local = run_blockage(SETTINGS, False, path / "local")
            shared = run_blockage(SETTINGS, True, path / "shared")
            self.assertTrue(local["safety_pass"] and shared["safety_pass"])
            self.assertTrue(local["transport_complete"] and shared["transport_complete"])
            self.assertEqual(local["sent_packets"], 0)
            self.assertEqual(shared["sent_packets"], 1)
            self.assertIsNotNone(shared["message_received_s"])
            self.assertLess(shared["rerouted_s"], local["rerouted_s"])
            self.assertLess(shared["order_completed_s"], local["order_completed_s"])
            self.assertLess(shared["distance_m"], local["distance_m"])

    def test_old_report_is_ignored_at_the_branch(self):
        driver = E12Driver(SETTINGS, "run")
        x, y = SETTINGS["branch"]
        at_branch = Observation(x, y, 0.0, 0.0, False, False, frozenset())
        old = Message(Kind.ROAD_BLOCKED, "A", "run", "old", observed_step=2, resource="E12")
        driver.decide(SETTINGS["report_ttl_steps"] + 3, at_branch, False, [old])
        self.assertEqual(driver.state, "probing")
        self.assertEqual([event[0] for event in driver.events], ["passed_branch"])


if __name__ == "__main__":
    unittest.main()
