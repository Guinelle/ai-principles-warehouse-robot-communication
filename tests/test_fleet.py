from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import unittest

from warehouse_sim.fleet import FleetCase, fleet_schedule
from warehouse_sim.runner import DEFAULT_CONFIG, RunSpec, load_config, simulate


def ledger(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


class FleetTest(unittest.TestCase):
    def test_common_arrival_stream_is_independent_of_fleet_size(self):
        small, large = (fleet_schedule(FleetCase("mid", count, 65, 5), 23, 1500)
                        for count in (3, 20))
        small_times, large_times = (sorted(order.release_step for queue in plans.values() for order in queue)
                                   for _, plans in (small, large))
        self.assertEqual(small_times, large_times)
        for queue in small[1].values():
            for first, second in zip(queue, queue[1:]):
                self.assertEqual(first.route[-1], second.approach)
                self.assertEqual(first.direction, -second.direction)

    def test_reused_vehicle_completes_orders_with_new_requests_and_counted_backlog(self):
        config = load_config(DEFAULT_CONFIG)
        config.update(duration_steps=1050, fleet={"link_range_m": 26.0, "max_attempts": 120})
        fleet = FleetCase("3-mid", 3, 65, 5)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            summary = simulate(config, RunSpec(fleet.name, "E", 11, 1, {"duplicate": 0.2}), path, fleet=fleet)
            orders = ledger(path / "orders.csv")
            sends = ledger(path / "packets.csv")
            completed = [row for row in orders if row["status"] == "completed"]
            self.assertGreaterEqual(max(Counter(row["agent"] for row in completed).values()), 2)
            self.assertEqual(len(orders), summary["released_orders"])
            self.assertEqual(summary["backlog"], sum(row["status"] != "completed" for row in orders))
            self.assertEqual(summary["queued_orders"], sum(row["status"] == "queued" for row in orders))
            requests = {"V01-1", "V01-2"}
            self.assertTrue(requests.issubset({row["request_id"] for row in sends if row["type"] == "REQUEST"}))
            grants = {row["grant_id"] for row in sends if row["type"] == "GRANT" and row["request_id"] in requests}
            self.assertEqual(len(grants), 2)
            self.assertTrue(summary["safety_pass"])
            self.assertLessEqual(summary["max_c1_occupancy"], 1)

    def test_fleet_with_more_vehicles_than_released_orders_records_idle_chassis(self):
        config = load_config(DEFAULT_CONFIG)
        config.update(duration_steps=25, fleet={"link_range_m": 26.0, "max_attempts": 120})
        fleet = FleetCase("20-short", 20, 65)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            summary = simulate(config, RunSpec(fleet.name, "U", 11, 1, {}), path, fleet=fleet, trace=True)
            trajectory = ledger(path / "trajectory.csv")
            self.assertEqual(summary["released_orders"], 1)
            self.assertEqual(sum(row["state"] == "idle" for row in trajectory), 19 * 25)
            self.assertEqual(summary["queued_orders"], 0)
            self.assertTrue(summary["safety_pass"])


if __name__ == "__main__":
    unittest.main()
