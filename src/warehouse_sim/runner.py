"""Run and measure a fixed-horizon C1 experiment."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from math import ceil
from pathlib import Path
from random import Random
from statistics import mean
from time import perf_counter_ns
import csv
import json

import mujoco

from .agent import VehicleAgent
from .backend_mujoco import Backend
from .comm import CommBus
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
TRACE_FIELDS = (*META, "decision_step", "sim_time", "agent", "x", "y", "vx", "vy", "state", "active_grant")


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


def simulate(config, spec, directory, *, trace=False, viewer=None):
    directory.mkdir(exist_ok=True, parents=True)
    orders = Random(spec.seed)
    agents_config = {name: {**item, "start_step": item["start_step"] + orders.randint(0, spec.start_jitter)}
                     for name, item in sorted(config["agents"].items())}
    model_path = ROOT / config["model"]
    backend = Backend(model_path, agents_config)
    epoch = f"{spec.case}:{spec.seed}"
    resource = ResourceAgent(epoch, (name for name, item in agents_config.items() if item["direction"]))
    agents = {
        name: VehicleAgent(name, item, epoch, spec.policy, spec.period, config["retry_steps"], config["max_attempts"])
        for name, item in agents_config.items()
    }
    bus = CommBus(config["link"], spec.profile, spec.seed)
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
        observations = backend.observations(positions)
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
                    "agent": name, "x": obs.x, "y": obs.y, "vx": obs.vx, "vy": obs.vy,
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
                entries.setdefault(name, timestamp)
            for name in occupants - current:
                exits.setdefault(name, timestamp)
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

    bus.finish()
    duration = round(completed_steps * decision_dt, 6)
    deliveries = [
        {**metadata, **row, "sim_time": round(row["decision_step"] * decision_dt, 6),
         "delivered_at": "" if row["delivered_step"] == "" else round(row["delivered_step"] * decision_dt, 6)}
        for row in bus.deliveries
    ]
    packets = [{**metadata, **row, "sim_time": round(row["decision_step"] * decision_dt, 6)}
               for row in bus.packets]
    waits = {name: round(entries[name] - agent.wait_since * decision_dt, 6)
             for name, agent in agents.items() if name in entries and agent.wait_since is not None}
    started_orders = {row["agent"]: row["sim_time"] for row in actions if row["event"] == "order_started"}
    completed_orders = {row["agent"]: row["sim_time"] for row in actions if row["event"] == "order_completed"}
    travel = [timestamp - started_orders[name] for name, timestamp in completed_orders.items()]
    grant_received = {row["agent"]: row["sim_time"] for row in actions if row["event"] == "grant_received"}
    grants_sent_b = [row["sim_time"] for row in packets if row["type"] == "GRANT" and row["intended_dest"] == "B"]
    bits = 8 * sum(row["payload_bytes"] + row["header_bytes"] for row in packets)
    released = len(started_orders)
    delivered = len(completed_orders)
    backlog = released - delivered
    valid = not (collision_steps or overlap_steps or unauthorized_steps)
    receives = sum(row["delivered_step"] != "" for row in deliveries)
    summary = {
        **metadata, "period_steps": spec.period if spec.policy == "P" else "",
        "duration_s": duration, "released_orders": released, "completed_orders": delivered, "backlog": backlog,
        "completion_rate": delivered / released if released else "",
        "throughput_per_minute": 60 * delivered / duration if duration else "",
        "mean_order_s": average(travel), "p95_order_s": percentile95(travel),
        "mean_entry_wait_s": average(list(waits.values())), "p95_entry_wait_s": percentile95(list(waits.values())),
        "max_entry_wait_s": max(waits.values()) if waits else "",
        "waiting_without_entry": sum(agent.wait_since is not None and name not in entries
                                     for name, agent in agents.items()),
        "b_wait_s": waits.get("B"), "b_grant_s": grant_received.get("B"), "b_enter_s": entries.get("B"),
        "b_grant_latency_s": (round(grant_received["B"] - grants_sent_b[0], 6)
                              if "B" in grant_received and grants_sent_b else ""),
        "a_fully_exit_s": exits.get("A"), "b_fully_exit_s": exits.get("B"),
        "grants_issued": resource.grant_count, "max_c1_occupancy": max_occupancy,
        "collision_steps": collision_steps, "overlap_steps": overlap_steps, "unauthorized_steps": unauthorized_steps,
        "sent_packets": len(packets), "sent_bits": bits, "bits_per_completed_order": bits / delivered if delivered else "",
        "received_packets": receives, "irrelevant_received": sum(row["disposition"] == "irrelevant" for row in deliveries),
        "c_irrelevant_received": sum(row["receiver"] == "C" and row["disposition"] == "irrelevant" for row in deliveries),
        "link_drops": sum(bool(row["dropped_reason"]) for row in deliveries),
        "mean_decision_us": average(decision_times), "p95_decision_us": percentile95(decision_times),
        "safety_pass": valid, "horizon_completed": completed_steps == config["duration_steps"],
        "protocol_complete": all(agent.acknowledged for agent in agents.values() if agent.request),
        "transport_complete": delivered == len(agents),
    }
    for filename, rows, fields in (
        ("packets.csv", packets, PACKET_FIELDS), ("deliveries.csv", deliveries, DELIVERY_FIELDS),
        ("actions.csv", actions, ACTION_FIELDS), ("runs.csv", [summary], tuple(summary)),
    ):
        write_csv(directory / filename, rows, fields)
    if trace:
        write_csv(directory / "trajectory.csv", trajectory, TRACE_FIELDS)
    write_json(directory / "manifest.json", {
        **metadata, "mujoco": mujoco.__version__, "model": config["model"],
        "model_sha256": sha256(model_path.read_bytes()).hexdigest(), "physics_dt_s": physics_dt,
        "decision_dt_s": decision_dt, "duration_steps": config["duration_steps"], "reached_steps": completed_steps,
        "period_steps": spec.period, "retry_steps": config["retry_steps"], "max_attempts": config["max_attempts"],
        "order_start_jitter_steps": spec.start_jitter, "agents": agents_config,
        "link": config["link"], "profile": spec.profile,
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
                "b_wait_delta_s": (round(a["b_wait_s"] - b["b_wait_s"], 6)
                                   if a["b_wait_s"] is not None and b["b_wait_s"] is not None else ""),
                "both_safe": a["safety_pass"] and b["safety_pass"],
                "transport_tolerance_met": transport,
                "all_conditions_met": a["safety_pass"] and b["safety_pass"] and transport
                and a["sent_bits"] < b["sent_bits"],
            })
    if pairs:
        write_csv(root / "paired.csv", pairs, tuple(pairs[0]))
