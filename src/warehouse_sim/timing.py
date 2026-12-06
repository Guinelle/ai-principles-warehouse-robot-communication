"""Reconstruct C1 transaction stages from the packet, delivery and order ledgers."""

from collections import defaultdict
from statistics import mean
import csv
import json

from .runner import write_csv

CONDITION = ("case_id", "policy", "period_steps", "request_point")
STAGES = {
    "approach_s": ("started_s", "request_ready_s"),
    "request_transport_s": ("request_ready_s", "request_arrives_s"),
    "resource_queue_s": ("request_arrives_s", "grant_issued_s"),
    "grant_transport_s": ("grant_issued_s", "grant_s"),
    "granted_to_entry_s": ("grant_s", "entered_s"),
    "occupancy_s": ("entered_s", "exited_s"),
    "exit_to_release_s": ("exited_s", "release_arrives_s"),
    "reservation_s": ("grant_issued_s", "release_arrives_s"),
}
TIME_FIELDS = ("released_s", "started_s", "request_ready_s", "request_arrives_s", "grant_issued_s",
               "grant_s", "entered_s", "exited_s", "release_arrives_s", "completed_s")
MEAN_FIELDS = tuple(f"mean_{stage}" for stage in STAGES)
CROSSING_FIELDS = ("run_id", "seed", *CONDITION, "task_id", "agent", "request_id", *TIME_FIELDS,
                   *STAGES, "fully_observed")
PAIR_FIELDS = ("case_id", "policy", "period_steps", "seed", "bay_completed", "gate_completed",
               "completed_delta", "backlog_delta", "sent_bits_delta", "both_safe",
               "bay_full_crossings", "gate_full_crossings",
               *(f"{stage}_delta" for stage in MEAN_FIELDS))


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def elapsed(start, finish):
    if start is None or finish is None:
        return None
    return round(finish - start, 6)


def mean_values(rows, field):
    values = [row[field] for row in rows if row[field] is not None]
    return round(mean(values), 6) if values else None


def crossing_rows(path, run, request_point):
    packets = {row["msg_id"]: row for row in read_rows(path / "packets.csv")}
    grant_issued = {
        row["request_id"]: float(row["sim_time"]) for row in packets.values()
        if row["type"] == "GRANT" and row["trigger_reason"] == "new_grant"
    }
    first_arrivals = {}
    for row in read_rows(path / "deliveries.csv"):
        if row["receiver"] != "C1" or not row["delivered_at"]:
            continue
        packet = packets[row["msg_id"]]
        key = (packet["request_id"], packet["type"])
        timestamp = float(row["delivered_at"])
        first_arrivals[key] = min(first_arrivals.get(key, timestamp), timestamp)
    request_by_order = {row["task_id"]: row["request_id"] for row in read_rows(path / "actions.csv")
                        if row["event"] == "waiting_at_entry"}
    times_from_orders = set(TIME_FIELDS) - {"request_arrives_s", "grant_issued_s", "release_arrives_s"}
    result = []
    for order in read_rows(path / "orders.csv"):
        if order["direction"] == "0":
            continue
        request = request_by_order.get(order["task_id"], "")
        times = {field: float(order[field]) if order[field] else None for field in times_from_orders}
        times.update(request_arrives_s=first_arrivals.get((request, "REQUEST")),
                     grant_issued_s=grant_issued.get(request),
                     release_arrives_s=first_arrivals.get((request, "RELEASE")))
        stages = {name: elapsed(times[start], times[finish]) for name, (start, finish) in STAGES.items()}
        if any(value < 0 for value in stages.values() if value is not None):
            raise ValueError(f"Out-of-order C1 transaction milestones: {path.name} / {order['task_id']}")
        result.append({
            **{key: run[key] for key in ("run_id", "seed", "case_id", "policy", "period_steps")},
            "request_point": request_point, "task_id": order["task_id"], "agent": order["agent"],
            "request_id": request, **times, **stages,
            "fully_observed": all(value is not None for value in stages.values()),
        })
    return result


def study_inputs(manifest):
    """Compare physical routes and release schedule, ignoring only the request cut point."""
    intended = []
    for agent, orders in manifest["order_plan"].items():
        start = manifest["agents"][agent]["start"]
        for item in orders:
            path = [*item.get("approach_path", []), item["approach"], *item["route"]]
            if path[0] == start:
                path.pop(0)
            intended.append((agent, item["identifier"], item["release_step"], item["direction"], path))
            start = path[-1]
    controls = ("agents", "model_sha256", "generated_model_sha256", "duration_steps", "decision_dt_s",
                "link", "profile", "period_steps", "braking", "retry_steps", "max_attempts")
    return intended, [manifest.get(field) for field in controls]


def stage_means(crossings):
    complete = [row for row in crossings if row["fully_observed"]]
    return {"full_crossings": len(complete),
            **{f"mean_{field}": mean_values(complete, field) for field in STAGES}}


def analyze_timing(inputs, output, *, cases=(), policy="E"):
    output.mkdir(exist_ok=True, parents=True)
    all_crossings = []
    by_condition = defaultdict(list)
    pairs = defaultdict(dict)
    for directory in inputs:
        for run in read_rows(directory / "runs.csv"):
            if run["policy"] != policy or (cases and run["case_id"] not in cases):
                continue
            path = directory / run["run_id"]
            manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
            if not manifest["fleet"]:
                raise ValueError("The C1 timing study takes fleet runs")
            request_point = manifest["fleet"].get("request_point", "bay")
            key = (run["case_id"], run["policy"], run["period_steps"], run["seed"])
            if request_point in pairs[key]:
                raise ValueError(f"Duplicate run for {key} / {request_point}")
            measures = crossing_rows(path, run, request_point)
            all_crossings.extend(measures)
            pairs[key][request_point] = (run, stage_means(measures), manifest)
            by_condition[(*key[:3], request_point)].append((run, measures))
    if not by_condition:
        raise ValueError("No fleet runs matched the timing selection")

    summaries = []
    for key, bucket in by_condition.items():
        runs, crossing_groups = zip(*bucket, strict=True)
        summary = dict(zip(CONDITION, key, strict=True))
        summary.update(run_count=len(runs), mean_completed=round(mean(float(r["completed_orders"]) for r in runs), 6),
                       mean_sent_bits=round(mean(float(r["sent_bits"]) for r in runs), 6),
                       safe_runs=sum(run["safety_pass"] == "True" for run in runs))
        summary.update(stage_means([row for group in crossing_groups for row in group]))
        summaries.append(summary)

    comparisons = []
    for (case, method, period, seed), variants in pairs.items():
        if set(variants) != {"bay", "gate"}:
            continue
        bay, bay_stage, bay_manifest = variants["bay"]
        gate, gate_stage, gate_manifest = variants["gate"]
        if study_inputs(bay_manifest) != study_inputs(gate_manifest):
            raise ValueError(f"Unmatched release plans or controls: {case}/{method}/{period}/{seed}")
        comparisons.append({
            "case_id": case, "policy": method, "period_steps": period, "seed": seed,
            "bay_completed": bay["completed_orders"], "gate_completed": gate["completed_orders"],
            "completed_delta": int(gate["completed_orders"]) - int(bay["completed_orders"]),
            "backlog_delta": int(gate["backlog"]) - int(bay["backlog"]),
            "sent_bits_delta": int(gate["sent_bits"]) - int(bay["sent_bits"]),
            "both_safe": bay["safety_pass"] == gate["safety_pass"] == "True",
            "bay_full_crossings": bay_stage["full_crossings"], "gate_full_crossings": gate_stage["full_crossings"],
            **{f"{field}_delta": elapsed(bay_stage[field], gate_stage[field]) for field in MEAN_FIELDS},
        })
    write_csv(output / "crossings.csv", all_crossings, CROSSING_FIELDS)
    write_csv(output / "stages.csv", summaries, tuple(summaries[0]))
    write_csv(output / "paired.csv", comparisons, PAIR_FIELDS)
    return summaries, comparisons
