"""Run and measure a fixed-horizon C1 experiment."""

from collections import defaultdict
from dataclasses import asdict, dataclass
from hashlib import sha256
from math import ceil
from pathlib import Path
from random import Random
from statistics import mean
from time import perf_counter_ns
import csv
import json

import mujoco

from .agent import Order, VehicleAgent
from .backend_mujoco import Backend
from .comm import CommBus
from .fleet import FleetCase, fleet_model, fleet_schedule
from .resource import ResourceAgent

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "configs" / "c1_demo.json"
META = ("run_id", "case_id", "seed", "policy")
PACKET_FIELDS = (*META, "decision_step", "sim_time", "msg_id", "type", "sender", "intended_dest",
                 "trigger_reason", "delivery_mode", "request_id", "grant_id", "observed_step",
                 "payload_bytes", "header_bytes")
DELIVERY_FIELDS = (*META, "msg_id", "receiver", "decision_step", "sim_time", "delivered_step",
                   "delivered_at", "disposition", "dropped_reason", "copy")
ACTION_FIELDS = (*META, "decision_step", "sim_time", "agent", "task_id", "request_id", "grant_id",
                 "event", "state_before", "state_after", "x", "y")
TRACE_FIELDS = (*META, "decision_step", "sim_time", "agent", "task_id", "x", "y", "vx", "vy", "state", "active_grant")
ORDER_FIELDS = (*META, "task_id", "agent", "direction", "released_s", "started_s", "request_ready_s",
                "grant_s", "entered_s", "exited_s", "ack_s", "completed_s", "status")
PAIR_FIELDS = ("case_id", "seed", "method", "reference", "sent_bits_delta", "irrelevant_received_delta",
               "c_irrelevant_received_delta", "completed_orders_delta", "backlog_delta",
               "throughput_delta_per_minute", "p95_entry_wait_delta_s", "p95_grant_wait_delta_s",
               "bits_per_completed_order_delta", "b_wait_delta_s", "both_safe",
               "transport_tolerance_met", "all_conditions_met")


@dataclass(frozen=True)
class RunSpec:
    case: str
    policy: str
    seed: int
    period: int
    profile: dict
    start_jitter: int = 0

    @property
    def identifier(self):
        label = f"P{self.period}" if self.policy == "P" else self.policy
        return f"{self.case}-{self.seed}-{label}"


def load_config(path):
    config = json.loads(path.read_text(encoding="utf-8"))
    if config["decision_substeps"] < 1 or config["duration_steps"] < 1:
        raise ValueError("Step counts must be positive")
    if config["link"]["delay_steps"] < 1 or config["retry_steps"] < 1:
        raise ValueError("Link delay and retry interval must be positive")
    if set(config["agents"]) != {"A", "B", "C"}:
        raise ValueError("The C1 demonstrator requires the A, B and C chassis")
    return config


def write_csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def percentile95(values):
    return sorted(values)[ceil(len(values) * 0.95) - 1] if values else None


def average(values):
    return mean(values) if values else None


def demo_schedule(config, spec):
    orders = Random(spec.seed)
    vehicles = {name: {**item, "start_step": item["start_step"] + orders.randint(0, spec.start_jitter)}
                for name, item in sorted(config["agents"].items())}
    return vehicles, {name: [Order.from_spec(name, item)] for name, item in vehicles.items()}


def order_ledger(plans, actions, enters, exits, completed_steps, dt, metadata):
    event_times = defaultdict(dict)
    for action in actions:
        event_times[action["task_id"]][action["event"]] = action["sim_time"]
    rows = []
    for name, orders in plans.items():
        for order in orders:
            if order.release_step >= completed_steps:
                break
            key = order.identifier
            events = event_times[key]
            started = events.get("order_started")
            completed = events.get("order_completed")
            status = "completed" if completed is not None else ("in_service" if started is not None else "queued")
            rows.append({
                **metadata, "task_id": key, "agent": name, "direction": order.direction,
                "released_s": round(order.release_step * dt, 6), "started_s": started,
                "request_ready_s": events.get("waiting_at_entry"), "grant_s": events.get("grant_received"),
                "entered_s": enters.get(key), "exited_s": exits.get(key), "ack_s": events.get("release_ack_received"),
                "completed_s": completed, "status": status,
            })
    return sorted(rows, key=lambda row: (row["released_s"], row["task_id"]))


def link_ledger(bus, metadata, dt):
    bus.finish()
    packets = [{**metadata, **row, "sim_time": round(row["decision_step"] * dt, 6)}
               for row in bus.packets]
    deliveries = [
        {**metadata, **row, "sim_time": round(row["decision_step"] * dt, 6),
         "delivered_at": "" if row["delivered_step"] == "" else round(row["delivered_step"] * dt, 6)}
        for row in bus.deliveries
    ]
    return packets, deliveries


def simulate(config, spec, directory, *, trace=False, viewer=None, fleet: FleetCase | None = None):
    directory.mkdir(exist_ok=True, parents=True)
    model_path = ROOT / config["model"]
    xml = model_path.read_text(encoding="utf-8")
    braking = None
    if fleet is None:
        agents_config, plans = demo_schedule(config, spec)
        link = config["link"]
        max_attempts = config["max_attempts"]
    else:
        agents_config, plans = fleet_schedule(fleet, spec.seed, config["duration_steps"])
        xml = fleet_model(xml, agents_config)
        link = {**config["link"], "range_m": config["fleet"]["link_range_m"]}
        max_attempts = config["fleet"]["max_attempts"]
        braking = config["fleet"].get("braking")
        (directory / "model.xml").write_bytes(xml.encode("utf-8"))
    backend = Backend(model_path, agents_config, model_xml=xml, braking=braking)
    epoch = f"{spec.case}:{spec.seed}"
    resource = ResourceAgent(epoch, (name for name, orders in plans.items() if any(order.direction for order in orders)))
    agents = {
        name: VehicleAgent(name, item, epoch, spec.policy, spec.period, config["retry_steps"],
                           max_attempts, orders=plans[name])
        for name, item in agents_config.items()
    }
    bus = CommBus(link, spec.profile, spec.seed)
    metadata = dict(zip(META, (spec.identifier, spec.case, spec.seed, spec.policy), strict=True))
    substeps = config["decision_substeps"]
    physics_dt = backend.model.opt.timestep
    decision_dt = physics_dt * substeps
    actions, trajectory = [], []
    entries, exits = {}, {}
    decision_times = []
    collision_steps = overlap_steps = unauthorized_steps = 0
    max_occupancy = 0
    occupants = backend.physical_occupants()
    completed_steps = 0

    for step in range(config["duration_steps"]):
        if viewer and not viewer.is_running():
            break
        positions = backend.positions()
        observations = backend.observations(positions, {name: agent.direction for name, agent in agents.items()})
        inboxes = bus.deliver(step)
        started = perf_counter_ns()
        outbox = resource.decide(step, inboxes["C1"])
        motion = {}
        for name, agent in agents.items():
            obs = observations[name]
            motion[name], sent = agent.decide(step, obs, inboxes[name])
            outbox.extend(sent)
            actions.extend({**metadata, "decision_step": step, "sim_time": round(step * decision_dt, 6), **event}
                           for event in agent.events)
            agent.events.clear()
            if trace:
                trajectory.append({
                    **metadata, "decision_step": step, "sim_time": round(step * decision_dt, 6),
                    "agent": name, "task_id": agent.task, "x": obs.x, "y": obs.y, "vx": obs.vx, "vy": obs.vy,
                    "state": agent.phase, "active_grant": resource.active.vehicle if resource.active else "",
                })
        decision_times.append((perf_counter_ns() - started) / 1000)
        for sent in outbox:
            bus.send(step, sent, positions)
        backend.set_motion(motion)
        for index in range(1, substeps + 1):
            backend.advance()
            timestamp = round((step * substeps + index) * physics_dt, 6)
            current = backend.physical_occupants()
            for name in current - occupants:
                entries.setdefault(agents[name].task, timestamp)
            for name in occupants - current:
                exits.setdefault(agents[name].task, timestamp)
            occupants = current
            max_occupancy = max(max_occupancy, len(current))
            collision_steps += bool(backend.collision_pairs())
            overlap_steps += len(current) > 1
            unauthorized_steps += any(
                not agents[name].grant or resource.active is None or
                (resource.active.vehicle, resource.active.identifier) != (name, agents[name].grant)
                for name in current
            )
        completed_steps += 1
        if viewer:
            viewer.update(backend, decision_dt)

    duration = round(completed_steps * decision_dt, 6)
    packets, deliveries = link_ledger(bus, metadata, decision_dt)
    order_rows = order_ledger(plans, actions, entries, exits, completed_steps, decision_dt, metadata)
    by_task = {row["task_id"]: row for row in order_rows}
    waits = {row["task_id"]: round(row["entered_s"] - row["request_ready_s"], 6) for row in order_rows
             if row["entered_s"] is not None and row["request_ready_s"] is not None}
    grant_waits = [row["grant_s"] - row["request_ready_s"] for row in order_rows if row["grant_s"] is not None]
    travel = [row["completed_s"] - row["released_s"] for row in order_rows if row["completed_s"] is not None]
    b_grant = by_task.get("order-B", {}).get("grant_s")
    grants_sent_b = [row["sim_time"] for row in packets if row["type"] == "GRANT" and row["intended_dest"] == "B"]
    bits = 8 * sum(row["payload_bytes"] + row["header_bytes"] for row in packets)
    released = len(order_rows)
    started = sum(row["started_s"] is not None for row in order_rows)
    delivered = len(travel)
    backlog = released - delivered
    unacked = sum(row["exited_s"] is not None and row["ack_s"] is None for row in order_rows)
    oldest_backlog = max((duration - row["released_s"] for row in order_rows
                          if row["completed_s"] is None), default=0.0)
    valid = not (collision_steps or overlap_steps or unauthorized_steps)
    receives = sum(row["delivered_step"] != "" for row in deliveries)
    summary = {
        **metadata, "period_steps": spec.period if spec.policy == "P" else "",
        "vehicles": len(agents), "duration_s": duration, "released_orders": released, "started_orders": started,
        "completed_orders": delivered, "backlog": backlog, "queued_orders": released - started,
        "oldest_backlog_s": round(oldest_backlog, 6), "completion_rate": delivered / released if released else "",
        "throughput_per_minute": 60 * delivered / duration if duration else "",
        "mean_order_s": average(travel), "p95_order_s": percentile95(travel),
        "mean_entry_wait_s": average(list(waits.values())), "p95_entry_wait_s": percentile95(list(waits.values())),
        "max_entry_wait_s": max(waits.values()) if waits else "",
        "mean_grant_wait_s": average(grant_waits), "p95_grant_wait_s": percentile95(grant_waits),
        "waiting_without_entry": sum(row["request_ready_s"] is not None and row["entered_s"] is None
                                     for row in order_rows),
        "b_wait_s": waits.get("order-B"), "b_grant_s": b_grant, "b_enter_s": entries.get("order-B"),
        "b_grant_latency_s": round(b_grant - grants_sent_b[0], 6) if b_grant is not None and grants_sent_b else "",
        "a_fully_exit_s": exits.get("order-A"), "b_fully_exit_s": exits.get("order-B"),
        "unacked_exits": unacked,
        "grants_issued": resource.grant_count, "max_c1_occupancy": max_occupancy,
        "collision_steps": collision_steps, "overlap_steps": overlap_steps, "unauthorized_steps": unauthorized_steps,
        "sent_packets": len(packets), "sent_bits": bits, "bits_per_completed_order": bits / delivered if delivered else "",
        "received_packets": receives, "irrelevant_received": sum(row["disposition"] == "irrelevant" for row in deliveries),
        "c_irrelevant_received": sum(row["receiver"] == "C" and row["disposition"] == "irrelevant" for row in deliveries),
        "link_drops": sum(bool(row["dropped_reason"]) for row in deliveries),
        "mean_decision_us": average(decision_times), "p95_decision_us": percentile95(decision_times),
        "safety_pass": valid, "horizon_completed": completed_steps == config["duration_steps"],
        "protocol_complete": all(row["ack_s"] is not None for row in order_rows if row["direction"]),
        "transport_complete": released > 0 and delivered == released,
    }
    for filename, rows, fields in (
        ("packets.csv", packets, PACKET_FIELDS), ("deliveries.csv", deliveries, DELIVERY_FIELDS),
        ("actions.csv", actions, ACTION_FIELDS), ("orders.csv", order_rows, ORDER_FIELDS),
        ("runs.csv", [summary], tuple(summary)),
    ):
        write_csv(directory / filename, rows, fields)
    if trace:
        write_csv(directory / "trajectory.csv", trajectory, TRACE_FIELDS)
    write_json(directory / "manifest.json", {
        **metadata, "mujoco": mujoco.__version__, "model": config["model"],
        "model_sha256": sha256(model_path.read_bytes()).hexdigest(),
        "generated_model_sha256": sha256(xml.encode("utf-8")).hexdigest() if fleet else None,
        "physics_dt_s": physics_dt,
        "decision_dt_s": decision_dt, "duration_steps": config["duration_steps"], "reached_steps": completed_steps,
        "period_steps": spec.period, "retry_steps": config["retry_steps"], "max_attempts": max_attempts,
        "order_start_jitter_steps": spec.start_jitter, "agents": agents_config,
        "fleet": asdict(fleet) if fleet else None,
        "braking": {"gap_m": backend.brake_gap, "lookahead_s": backend.brake_lookahead,
                    "merge_lookahead_m": backend.merge_lookahead},
        "order_plan": {name: [asdict(order) for order in orders] for name, orders in plans.items()},
        "link": link, "profile": spec.profile,
        "link_rng": "BLAKE2b(seed, sender, receiver, message type, request, per-edge attempt)",
        "send_accounting": "Once per transmission: 8 * (serialized UTF-8 JSON bytes + fixed header bytes)",
    })
    return summary


def collect_runs(root, runs):
    write_csv(root / "runs.csv", runs, tuple(runs[0]))
    keys = defaultdict(dict)
    for row in runs:
        label = f"P{row['period_steps']}" if row["policy"] == "P" else row["policy"]
        keys[row["case_id"], row["seed"]][label] = row
    pairs = []
    for (case, seed), by_policy in keys.items():
        comparisons = [("E", other) for other in by_policy if other.startswith("P")]
        comparisons.extend((("U", "E"), ("U", "F")))
        for method, reference in comparisons:
            if method not in by_policy or reference not in by_policy:
                continue
            a, b = by_policy[method], by_policy[reference]
            transport = (
                a["throughput_per_minute"] >= 0.95 * b["throughput_per_minute"]
                and a["completion_rate"] >= b["completion_rate"] - 0.05
                and a["backlog"] <= b["backlog"] + 1
            )
            pairs.append({
                "case_id": case, "seed": seed, "method": method, "reference": reference,
                "sent_bits_delta": a["sent_bits"] - b["sent_bits"],
                "irrelevant_received_delta": a["irrelevant_received"] - b["irrelevant_received"],
                "c_irrelevant_received_delta": a["c_irrelevant_received"] - b["c_irrelevant_received"],
                "completed_orders_delta": a["completed_orders"] - b["completed_orders"],
                "backlog_delta": a["backlog"] - b["backlog"],
                "throughput_delta_per_minute": a["throughput_per_minute"] - b["throughput_per_minute"],
                "p95_entry_wait_delta_s": difference(a["p95_entry_wait_s"], b["p95_entry_wait_s"]),
                "p95_grant_wait_delta_s": difference(a["p95_grant_wait_s"], b["p95_grant_wait_s"]),
                "bits_per_completed_order_delta": difference(a["bits_per_completed_order"],
                                                            b["bits_per_completed_order"]),
                "b_wait_delta_s": difference(a["b_wait_s"], b["b_wait_s"]),
                "both_safe": a["safety_pass"] and b["safety_pass"],
                "transport_tolerance_met": transport,
                "all_conditions_met": a["safety_pass"] and b["safety_pass"] and transport
                and a["sent_bits"] < b["sent_bits"],
            })
    write_csv(root / "paired.csv", pairs, PAIR_FIELDS)


def difference(a, b):
    return round(a - b, 6) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else ""
