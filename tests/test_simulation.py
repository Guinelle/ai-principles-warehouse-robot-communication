from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import unittest

from warehouse_sim.cli import DEMO_CASES
from warehouse_sim.runner import DEFAULT_CONFIG, RunSpec, load_config, simulate


def ledger(directory, name):
    with (directory / name).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


class C1SimulationTest(unittest.TestCase):
    def test_hold_drop_and_blackout_change_b_without_overlap(self):
        config = load_config(DEFAULT_CONFIG)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            results = {case: simulate(config, RunSpec(case, "E", 11, 10, profile), root / case, trace=True)
                       for case, profile in DEMO_CASES.items()}
            normal, delay, loss, blocked = (results[name] for name in DEMO_CASES)
            self.assertAlmostEqual(delay["b_grant_s"] - normal["b_grant_s"], 2)
            self.assertGreater(delay["b_enter_s"], normal["b_enter_s"])
            self.assertGreater(loss["b_enter_s"], normal["b_enter_s"])
            self.assertEqual(delay["a_fully_exit_s"], normal["a_fully_exit_s"])
            self.assertIsNone(blocked["b_enter_s"])
            self.assertEqual(blocked["completed_orders"], 2)
            self.assertEqual(blocked["waiting_without_entry"], 1)
            for name, result in results.items():
                self.assertTrue(result["safety_pass"])
                self.assertEqual(result["max_c1_occupancy"], 1)
                packets = ledger(root / name, "packets.csv")
                self.assertEqual(result["sent_bits"], 8 * sum(int(row["payload_bytes"]) + int(row["header_bytes"])
                                                              for row in packets))
                for row in ledger(root / name, "trajectory.csv"):
                    if row["agent"] == "B" and row["state"] == "waiting" and float(row["sim_time"]) > 3.4:
                        self.assertLess(abs(float(row["vx"])), 0.02)
                        self.assertLess(abs(float(row["vy"])), 0.02)
            normal_actions = ledger(root / "normal", "actions.csv")
            releases = [row for row in ledger(root / "normal", "packets.csv") if row["type"] == "RELEASE"]
            for row in releases:
                exit_event = next(event for event in normal_actions if event["event"] == "fully_exited_c1"
                                  and row["sender"] == event["agent"])
                self.assertGreaterEqual(float(row["sim_time"]), float(exit_event["sim_time"]))
            self.assertGreater(normal["b_enter_s"], normal["a_fully_exit_s"])

    def test_paired_recipient_selection_and_reproducible_loss(self):
        config = load_config(DEFAULT_CONFIG)
        profile = config["experiments"]["profiles"]["impaired"]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            specs = [RunSpec("impaired", policy, 11, 10, profile, 4) for policy in ("E", "U", "E")]
            e, u, _ = [simulate(config, spec, root / str(index), trace=True) for index, spec in enumerate(specs)]
            self.assertEqual(e["sent_bits"], u["sent_bits"])
            self.assertGreater(e["c_irrelevant_received"], 0)
            self.assertEqual(u["c_irrelevant_received"], 0)
            self.assertEqual(e["b_enter_s"], u["b_enter_s"])
            for path in ("packets.csv", "deliveries.csv", "actions.csv", "trajectory.csv"):
                self.assertEqual((root / "0" / path).read_bytes(), (root / "2" / path).read_bytes())


if __name__ == "__main__":
    unittest.main()
