"""Planar shuttle motion, local proximity and independent physical inspection."""

from math import copysign

import mujoco

from .agent import Observation
from .fleet import APRON

RADIO = "C1"


class Backend:
    def __init__(self, path, agents, *, model_xml=None, obstacles=(), braking=None):
        # Read the self-contained MJCF in Python so Windows Unicode paths work.
        self.model = mujoco.MjModel.from_xml_string(
            model_xml if model_xml is not None else path.read_text(encoding="utf-8"),
        )
        self.data = mujoco.MjData(self.model)
        self.agents = agents
        braking = braking or {}
        self.brake_gap = braking.get("gap_m", 0.12)
        self.brake_lookahead = braking.get("lookahead_s", 0.15)
        self.merge_lookahead = braking.get("merge_lookahead_m", 0.0)
        if min(self.brake_gap, self.brake_lookahead, self.merge_lookahead) < 0:
            raise ValueError("Proximity braking parameters must be nonnegative")
        self.joints = {
            name: [self.model.joint(f"{name}_{axis}") for axis in "xy"] for name in agents
        }
        self.actuators = {
            name: [self.model.actuator(f"{name}_{axis}").id for axis in "xy"] for name in agents
        }
        self.hulls = {name: self.model.geom(f"{name}_hull").id for name in agents}
        self.racks = [self.model.geom(name).id for name in ("rack_north", "rack_south")]
        self.obstacles = self.racks + [self.model.geom(name).id for name in obstacles]
        self.hull_ids = frozenset(self.hulls.values())
        self.collision_ids = self.hull_ids.union(self.obstacles)
        self.west = self.model.site("C1_entry_w").pos[0]
        self.east = self.model.site("C1_entry_e").pos[0]
        self.half_width = self.model.site("C1_entry_w").size[1]
        self.corridor_bounds = {}
        for name, axes in self.joints.items():
            half_x, half_y = self.model.geom_size[self.hulls[name], :2]
            self.corridor_bounds[name] = (
                *(int(joint.qposadr[0]) for joint in axes),
                self.west - half_x, self.east + half_x, self.half_width + half_y,
            )
        for name, spec in agents.items():
            for joint, value in zip(self.joints[name], spec["start"], strict=True):
                self.data.qpos[joint.qposadr[0]] = value
        mujoco.mj_forward(self.model, self.data)

    def positions(self):
        positions = {name: tuple(self.data.qpos[joint.qposadr[0]] for joint in axes)
                     for name, axes in self.joints.items()}
        positions[RADIO] = tuple(self.model.site("C1_radio").pos[:2])
        return positions

    def observations(self, positions, directions=None):
        observations = {}
        for name, joints in self.joints.items():
            x, y = positions[name]
            vx, vy = (self.data.qvel[joint.dofadr[0]] for joint in joints)
            half_x, half_y = self.model.geom_size[self.hulls[name], :2]
            direction = self.agents[name]["direction"] if directions is None else directions[name]
            cleared = ((direction == 1 and x - half_x >= self.east)
                       or (direction == -1 and x + half_x <= self.west))
            occupies = (x + half_x > self.west and x - half_x < self.east
                        and abs(y) < self.half_width + half_y)
            observations[name] = Observation(
                x, y, vx, vy, occupies, cleared, self.local_blocks(name, positions, (vx, vy)),
                self.aisle_is_busy(name, positions),
            )
        return observations

    def aisle_is_busy(self, name, positions):
        x, y = positions[name]
        if not self.merge_lookahead or not -0.08 <= y <= 0.24:
            return False
        side = copysign(1, x)
        return any(abs(positions[other][1] - APRON) < 0.3
                   and -0.78 <= side * (positions[other][0] - x) <= self.merge_lookahead
                   for other in self.hulls if other != name)

    def local_blocks(self, name, positions, velocity):
        center = positions[name]
        extent = self.model.geom_size[self.hulls[name], :2]
        neighbors = [(positions[other], self.model.geom_size[hull, :2])
                     for other, hull in self.hulls.items() if other != name]
        neighbors.extend((self.model.geom_pos[geom, :2], self.model.geom_size[geom, :2])
                         for geom in self.obstacles)
        blocked = set()
        for other, other_extent in neighbors:
            for axis in (0, 1):
                cross = 1 - axis
                delta = other[axis] - center[axis]
                gap = abs(delta) - extent[axis] - other_extent[axis]
                lateral_gap = abs(other[cross] - center[cross]) - extent[cross] - other_extent[cross]
                if gap < self.brake_gap + abs(velocity[axis]) * self.brake_lookahead and lateral_gap < 0.035:
                    blocked.add((axis, int(copysign(1, delta))))
        return frozenset(blocked)

    def detects_blockage(self, name, obstacle, max_range, positions):
        geom = self.model.geom(obstacle)
        x, y = positions[name]
        return (abs(y - geom.pos[1]) < geom.size[1] + 0.1
                and abs(x - geom.pos[0]) - geom.size[0] <= max_range)

    def set_motion(self, actions):
        for name, motion in actions.items():
            for actuator, velocity in zip(self.actuators[name], motion, strict=True):
                self.data.ctrl[actuator] = velocity

    def advance(self):
        mujoco.mj_step(self.model, self.data)

    def physical_occupants(self):
        qpos = self.data.qpos
        return {name for name, (x, y, west, east, limit) in self.corridor_bounds.items()
                if west < qpos[x] < east and abs(qpos[y]) < limit}

    def collision_pairs(self):
        return {tuple(sorted((contact.geom1, contact.geom2))) for contact in self.data.contact
                if contact.geom1 in self.collision_ids and contact.geom2 in self.collision_ids
                and (contact.geom1 in self.hull_ids or contact.geom2 in self.hull_ids)}
