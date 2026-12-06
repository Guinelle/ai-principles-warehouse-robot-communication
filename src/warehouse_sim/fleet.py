"""Repeatable arrivals and nonintersecting parking bays for a shared corridor."""

from dataclasses import dataclass
from random import Random
from xml.etree import ElementTree as ET

from .agent import Order

APRON = 1.05
GATE_X = 2.68
FIRST_BAY = 3.68
BAY_SPACING = 0.92
FLEET_COLORS = (".14 .61 .96 1", ".97 .34 .24 1", ".26 .84 .58 1", ".70 .58 .96 1")


@dataclass(frozen=True)
class FleetCase:
    name: str
    vehicles: int
    release_period_steps: int
    release_jitter_steps: int = 0
    request_point: str = "bay"

    def __post_init__(self):
        if not 2 <= self.vehicles <= 20:
            raise ValueError("The fleet apron supports two to twenty vehicles")
        if not 0 <= self.release_jitter_steps < self.release_period_steps:
            raise ValueError("Release jitter must be smaller than the positive arrival interval")
        if self.request_point not in ("bay", "gate"):
            raise ValueError("Requests must start in the bay or at the gate")


def shuttle_order(name, index, release_step, x, side, request_point):
    origin = (side * x, 0)
    source_gate = side * GATE_X
    exit_gate = -source_gate
    destination = (-side * x, 0)
    route = (
        (origin[0], APRON), (source_gate, APRON), (source_gate, 0),
        (exit_gate, 0), (exit_gate, -APRON), (destination[0], -APRON), destination,
    )
    if request_point == "gate":
        return Order(f"order-{name}-{index:03d}", release_step, -side, route[1], route[2:], route[:1])
    return Order(f"order-{name}-{index:03d}", release_step, -side, origin, route)


def fleet_schedule(case, seed, horizon):
    arrivals = Random(seed)
    names = [f"V{index + 1:02d}" for index in range(case.vehicles)]
    bays = {name: round(FIRST_BAY + index * BAY_SPACING, 5) for index, name in enumerate(names)}
    sides = {name: -1 if index % 2 == 0 else 1 for index, name in enumerate(names)}
    agents = {name: {"start": [sides[name] * bays[name], 0], "direction": 0} for name in names}
    orders = {name: [] for name in names}
    for index, base_step in enumerate(range(0, horizon, case.release_period_steps)):
        release = base_step + arrivals.randint(0, case.release_jitter_steps)
        if release >= horizon:
            break
        name = names[index % case.vehicles]
        orders[name].append(shuttle_order(name, len(orders[name]) + 1, release, bays[name], sides[name],
                                          case.request_point))
        sides[name] *= -1
    return agents, orders


def fleet_model(base_xml, agents):
    root = ET.fromstring(base_xml)
    world = root.find("worldbody")
    actuators = root.find("actuator")
    for child in list(world.findall("body")):
        world.remove(child)
    for child in list(actuators):
        actuators.remove(child)

    far = max(abs(spec["start"][0]) for spec in agents.values())
    camera = world.find("camera")
    camera.set("pos", f"0 {-far * .72:.3f} {far * .87 + 4.0:.3f}")
    camera.set("fovy", "46")
    for side in (-1, 1):
        mid = side * (GATE_X + far + 0.7) / 2
        half_length = (far + 0.7 - GATE_X) / 2
        for y, rgba in ((APRON, ".32 .49 .56 1"), (-APRON, ".35 .48 .41 1")):
            ET.SubElement(world, "geom", {
                "class": "decor", "type": "box", "pos": f"{mid} {y} .007",
                "size": f"{half_length} .38 .006", "rgba": rgba,
            })
        for spec in agents.values():
            x = side * abs(spec["start"][0])
            ET.SubElement(world, "geom", {
                "class": "decor", "type": "box", "pos": f"{x} 0 .008",
                "size": ".39 .36 .006", "rgba": ".31 .37 .47 1",
            })
    for index, name in enumerate(agents):
        body = ET.SubElement(world, "body", {"name": name, "pos": "0 0 .15"})
        for axis, vector in (("x", "1 0 0"), ("y", "0 1 0")):
            joint = f"{name}_{axis}"
            ET.SubElement(body, "joint", {"name": joint, "class": "car", "axis": vector})
            ET.SubElement(actuators, "velocity", {"name": joint, "class": "car", "joint": joint})
        ET.SubElement(body, "geom", {
            "name": f"{name}_hull", "class": "car", "rgba": FLEET_COLORS[index % len(FLEET_COLORS)],
        })
        ET.SubElement(body, "geom", {
            "class": "decor", "type": "box", "pos": "0 0 .17", "size": ".19 .19 .07", "material": "crate",
        })
    return ET.tostring(root, encoding="unicode")
