"""E12 road observation and a paired drive with or without information sharing."""

from hashlib import sha256
from math import dist
from xml.etree import ElementTree as ET

from .agent import STOP, VehicleAgent
from .backend_mujoco import Backend
from .comm import CommBus
from .messages import Kind, Message, Outbound
from .runner import (ACTION_FIELDS, DELIVERY_FIELDS, META, PACKET_FIELDS, ROOT, TRACE_FIELDS,
                     link_ledger, write_csv, write_json)

OBSTACLE = "e12_blocker"


def blockage_model(base_xml, config):
    root = ET.fromstring(base_xml)
    world = root.find("worldbody")
    world.remove(world.find("body[@name='C']"))
    actuators = root.find("actuator")
    for actuator in list(actuators):
        if actuator.get("name", "").startswith("C_"):
            actuators.remove(actuator)
    camera = world.find("camera")
    camera.set("pos", "0 -3.8 8.6")
    camera.set("fovy", "42")
    obstacle = config["blocker"]
    ET.SubElement(world, "geom", {
        "name": OBSTACLE, "type": "box", "rgba": ".93 .43 .17 1",
        "pos": " ".join(map(str, obstacle["center"])), "size": " ".join(map(str, obstacle["half_size"])),
    })
    detour = [config["branch"], *config["detour"][:-1]]
    for start, finish in zip(detour, detour[1:]):
        x, y = ((p + q) / 2 for p, q in zip(start, finish, strict=True))
        half_x, half_y = (abs(p - q) / 2 + .38 for p, q in zip(start, finish, strict=True))
        ET.SubElement(world, "geom", {
            "class": "decor", "type": "box", "material": "lane",
            "pos": f"{x} {y} .011", "size": f"{half_x} {half_y} .005",
        })
    return ET.tostring(root, encoding="unicode")


class E12Driver:
    def __init__(self, config, epoch):
        self.branch = tuple(config["branch"])
        self.probe = tuple(config["probe"])
        self.detour = list(map(tuple, config["detour"]))
        self.ttl = config["report_ttl_steps"]
        self.epoch = epoch
        self.state = "to_branch"
        self.report = None
        self.targets = []
        self.events = []

    def change(self, label, state):
        self.events.append((label, self.state, state))
        self.state = state

    def decide(self, step, observation, has_local_warning, inbox):
        for message in inbox:
            if (message.kind, message.sender, message.resource, message.epoch) == (
                Kind.ROAD_BLOCKED, "A", "E12", self.epoch,
            ) and 0 <= step - message.observed_step <= self.ttl:
                if self.report is None or message.observed_step > self.report:
                    self.report = message.observed_step
                    self.change("received_blockage", self.state)
        if self.report is not None and step - self.report > self.ttl:
            self.report = None
            self.change("blockage_report_expired", self.state)
        if self.state in ("to_branch", "probing") and has_local_warning:
            self.targets = [self.branch, *self.detour]
            self.change("reroute_after_local_detection", "backtracking")
        if self.state == "to_branch" and VehicleAgent.at(self.branch, observation):
            if self.report is not None:
                self.targets = self.detour.copy()
                self.change("reroute_from_message", "detour")
            else:
                self.change("passed_branch", "probing")
        if self.state == "to_branch":
            return VehicleAgent.track(self.branch, observation)
        if self.state == "probing":
            return VehicleAgent.track(self.probe, observation)
        if self.targets and VehicleAgent.at(self.targets[0], observation):
            self.targets.pop(0)
            if not self.targets:
                self.change("order_completed", "delivered")
            elif self.state == "backtracking":
                self.change("back_at_branch", "detour")
        return VehicleAgent.track(self.targets[0], observation) if self.targets else STOP


def run_blockage(config, shared, directory):
    directory.mkdir(exist_ok=True, parents=True)
    base_path = ROOT / config["model"]
    xml = blockage_model(base_path.read_text(encoding="utf-8"), config)
    (directory / "model.xml").write_bytes(xml.encode("utf-8"))
    backend = Backend(base_path, config["agents"], model_xml=xml, obstacles=(OBSTACLE,))
    case = "shared" if shared else "local-only"
    seed = config["seed"]
    metadata = dict(zip(META, (f"e12-{case}-{seed}", case, seed, "share" if shared else "local"), strict=True))
    driver = E12Driver(config, "E12")
    bus = CommBus(config["link"], {}, seed)
    actions, trajectory = [], []
    substeps = config["decision_substeps"]
    dt = backend.model.opt.timestep * substeps
    collisions = 0
    observed = False
    travelled = 0.0
    last_position = tuple(config["agents"]["B"]["start"])

    def log(step, name, label, before, after, observation):
        actions.append({
            **metadata, "decision_step": step, "sim_time": round(step * dt, 6), "agent": name,
            "task_id": "order-B" if name == "B" else "", "request_id": "", "grant_id": "",
            "event": label, "state_before": before, "state_after": after,
            "x": round(observation.x, 5), "y": round(observation.y, 5),
        })

    for step in range(config["duration_steps"]):
        positions = backend.positions()
        observations = backend.observations(positions)
        travelled += dist(last_position, positions["B"])
        last_position = positions["B"]
        inboxes = bus.deliver(step)
        local = {name: backend.detects_blockage(name, OBSTACLE, config["observation_range_m"], positions)
                 for name in observations}
        if local["A"] and not observed:
            observed = True
            log(step, "A", "observed_blockage", "observing", "observing", observations["A"])
            if shared:
                message = Message(Kind.ROAD_BLOCKED, "A", driver.epoch, "E12-1",
                                  observed_step=step, resource="E12")
                bus.send(step, Outbound(message, "B", "first_observation"), positions)
        motion = driver.decide(step, observations["B"], local["B"], inboxes["B"])
        for label, before, after in driver.events:
            log(step, "B", label, before, after, observations["B"])
        driver.events.clear()
        for name, obs in observations.items():
            trajectory.append({
                **metadata, "decision_step": step, "sim_time": round(step * dt, 6),
                "agent": name, "task_id": "order-B" if name == "B" else "",
                "x": obs.x, "y": obs.y, "vx": obs.vx, "vy": obs.vy,
                "state": driver.state if name == "B" else "observing", "active_grant": "",
            })
        backend.set_motion({"A": STOP, "B": motion})
        for _ in range(substeps):
            backend.advance()
            collisions += bool(backend.collision_pairs())

    packets, deliveries = link_ledger(bus, metadata, dt)
    events = {row["event"]: row["sim_time"] for row in actions}
    completed = driver.state == "delivered"
    summary = {
        **metadata, "completed_orders": int(completed), "transport_complete": completed,
        "observed_s": events.get("observed_blockage"), "message_received_s": events.get("received_blockage"),
        "rerouted_s": events.get("reroute_from_message", events.get("reroute_after_local_detection")),
        "order_completed_s": events.get("order_completed"), "distance_m": round(travelled, 3),
        "sent_packets": len(packets), "sent_bits": 8 * sum(p["payload_bytes"] + p["header_bytes"] for p in packets),
        "collision_steps": collisions, "safety_pass": collisions == 0,
    }
    for filename, rows, fields in (
        ("packets.csv", packets, PACKET_FIELDS), ("deliveries.csv", deliveries, DELIVERY_FIELDS),
        ("actions.csv", actions, ACTION_FIELDS), ("trajectory.csv", trajectory, TRACE_FIELDS),
        ("runs.csv", [summary], tuple(summary)),
    ):
        write_csv(directory / filename, rows, fields)
    write_json(directory / "manifest.json", {
        **metadata, "scenario": "E12", "model": config["model"], "model_file": "model.xml",
        "model_sha256": sha256(xml.encode("utf-8")).hexdigest(), "decision_dt_s": dt,
        "agents": config["agents"], "settings": config,
    })
    return summary
