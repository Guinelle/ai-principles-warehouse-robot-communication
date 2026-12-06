from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from warehouse_sim.fleet import FleetCase
from warehouse_sim.runner import DEFAULT_CONFIG, RunSpec, collect_runs, load_config, simulate
from warehouse_sim.timing import analyze_timing, read_rows

STUDY = json.loads(DEFAULT_CONFIG.with_name("c1_gate_study.json").read_text(encoding="utf-8"))


class TimingStudyTest(unittest.TestCase):
    def test_paired_timing_reconstructs_reservation_from_ledgers(self):
        config = load_config(DEFAULT_CONFIG)
        config.update(duration_steps=800, fleet=STUDY)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for variant in ("bay", "gate"):
                fleet = FleetCase("mid", 3, 65, 5, variant)
                spec = RunSpec(fleet.name, "E", 11, 1, {})
                path = root / variant
                row = simulate(config, spec, path / spec.identifier, fleet=fleet)
                collect_runs(path, [row])
            output = root / "timing"
            groups, pairs = analyze_timing([root / "bay", root / "gate"], output)
            self.assertEqual(len(groups), 2)
            self.assertEqual(len(pairs), 1)
            self.assertTrue(pairs[0]["both_safe"])
            self.assertLess(pairs[0]["mean_reservation_s_delta"], 0)
            self.assertGreater(pairs[0]["mean_approach_s_delta"], 0)
            stages = read_rows(output / "crossings.csv")
            observed = [row for row in stages if row["fully_observed"] == "True"]
            self.assertTrue(observed)
            for row in observed:
                physical_stages = ("grant_transport_s", "granted_to_entry_s", "occupancy_s", "exit_to_release_s")
                self.assertAlmostEqual(float(row["reservation_s"]), sum(float(row[field]) for field in physical_stages))
            path = root / "gate" / spec.identifier / "manifest.json"
            manifest = json.loads(path.read_text(encoding="utf-8"))
            manifest["profile"] = {"loss": 0.1}
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Unmatched release plans or controls"):
                analyze_timing([root / "bay", root / "gate"], output)

    def test_gate_approach_yields_at_previously_colliding_apron_merge(self):
        config = load_config(DEFAULT_CONFIG)
        config.update(duration_steps=1500, fleet=STUDY)
        case = STUDY["cases"]["n20-stress"]
        fleet = FleetCase("n20-stress", case["vehicles"], case["release_period_steps"], 5, "gate")
        with TemporaryDirectory() as tmp:
            run = simulate(config, RunSpec(fleet.name, "E", 23, 1, case["profile"]), Path(tmp), fleet=fleet)
            self.assertTrue(run["safety_pass"])
            self.assertGreater(run["completed_orders"], 0)


if __name__ == "__main__":
    unittest.main()
