"""A vehicle consumes its own observation and message inbox."""

from dataclasses import dataclass
from math import hypot

from .messages import Kind, Message, Outbound


@dataclass(frozen=True)
class Observation:
    x: float
    y: float
    vx: float
    vy: float
    occupies_corridor: bool
    cleared_exit: bool
    blocked: frozenset
    yield_to_aisle: bool = False


STOP = (0.0, 0.0)


@dataclass(frozen=True)
class Order:
    identifier: str
    release_step: int
    direction: int
    approach: tuple | None
    route: tuple
    approach_path: tuple = ()

    @classmethod
    def from_spec(cls, name, spec):
        approach = spec.get("approach")
        return cls(f"order-{name}", spec["start_step"], spec["direction"],
                   tuple(approach) if approach is not None else None,
                   tuple(map(tuple, spec["route"])))


class VehicleAgent:
    def __init__(self, name, spec, epoch, policy, period, retry, max_attempts, *, orders=None):
        self.name = name
        self.epoch = epoch
        self.policy = policy
        self.period = period
        self.retry = retry
        self.max_attempts = max_attempts
        self.orders = iter(orders if orders is not None else (Order.from_spec(name, spec),))
        self.order = None
        self.order_count = 0
        self.phase = "idle"
        self.request = self.grant = ""
        self.events = []
        self.next_order()

    @property
    def task(self):
        return self.order.identifier if self.order is not None else ""

    @property
    def direction(self):
        return self.order.direction if self.order is not None else 0

    def next_order(self):
        self.order = next(self.orders, None)
        if self.order is None:
            return
        self.order_count += 1
        self.phase = "ready"
        self.request = f"{self.name}-{self.order_count}" if self.direction else ""
        self.grant = ""
        self.released = False
        self.acknowledged = False
        self.entered = False
        self.wait_since = None
        self.exit_step = None
        self.next_request = 0
        self.next_release = 0
        self.request_attempts = 0
        self.release_attempts = 0
        self.timeout_reported = set()
        self.waypoint = 0
        self.approach_waypoint = 0

    def event(self, label, obs, next_phase=None):
        next_phase = next_phase or self.phase
        self.events.append({
            "agent": self.name, "task_id": self.task, "request_id": self.request,
            "grant_id": self.grant, "event": label, "state_before": self.phase,
            "state_after": next_phase, "x": round(obs.x, 5), "y": round(obs.y, 5),
        })
        self.phase = next_phase

    def send(self, kind, observed, destination, reason):
        message = Message(kind, self.name, self.epoch, self.request, self.grant, observed)
        return Outbound(message, destination, reason)

    def consume(self, obs, inbox):
        for msg in inbox:
            if (msg.sender, msg.epoch, msg.resource, msg.request) != ("C1", self.epoch, "C1", self.request):
                continue
            if msg.kind == Kind.GRANT and self.phase == "waiting" and msg.grant and not self.grant:
                if msg.observed_step >= self.wait_since:
                    self.grant = msg.grant
                    self.event("grant_received", obs, "authorized")
            elif msg.kind == Kind.ACK and self.released and not self.acknowledged and msg.grant == self.grant:
                self.acknowledged = True
                self.event("release_ack_received", obs)

    def request_update(self, step, obs):
        if step - self.wait_since >= self.retry * self.max_attempts:
            self.record_timeout("request_timeout", obs)
            return None
        if self.policy == "P" and step % self.period:
            return None
        if self.policy in ("E", "U") and step < self.next_request:
            return None

        if self.policy == "F":
            destination, reason = "@all", "full_rate"
        elif self.policy == "P":
            destination, reason = "@nearby", "periodic"
        else:
            destination = "C1" if self.policy == "U" else "@nearby"
            reason = "request_retry" if self.request_attempts else "entered_request_area"
        self.request_attempts += 1
        self.next_request = step + self.retry
        return self.send(Kind.REQUEST, self.wait_since, destination, reason)

    def record_timeout(self, label, obs):
        if label not in self.timeout_reported:
            self.event(label, obs)
            self.timeout_reported.add(label)

    @staticmethod
    def at(target, obs):
        return hypot(target[0] - obs.x, target[1] - obs.y) < 0.022 and hypot(obs.vx, obs.vy) < 0.09

    @staticmethod
    def track(target, obs):
        dx, dy = target[0] - obs.x, target[1] - obs.y
        if obs.yield_to_aisle and dy > 0.45:
            return STOP
        if any((axis, 1 if delta > 0 else -1) in obs.blocked
               for axis, delta in enumerate((dx, dy)) if abs(delta) > 0.022):
            return STOP
        distance = hypot(dx, dy)
        scale = min(4.0, 1.15 / max(distance, 1e-9))
        return dx * scale, dy * scale

    def decide(self, step, obs, inbox):
        outbox = []
        if self.order is None:
            return STOP, outbox
        self.consume(obs, inbox)
        if self.phase == "delivered" and (not self.request or self.acknowledged):
            self.next_order()
            if self.order is None:
                return STOP, outbox
        if self.phase == "ready":
            if step < self.order.release_step:
                return STOP, outbox
            self.event("order_started", obs, "approach" if self.request else "bypass")
        if self.phase == "approach":
            path = (*self.order.approach_path, self.order.approach)
            target = path[self.approach_waypoint]
            if not self.at(target, obs):
                return self.track(target, obs), outbox
            if self.approach_waypoint + 1 < len(path):
                self.approach_waypoint += 1
                return self.track(path[self.approach_waypoint], obs), outbox
            self.wait_since = step
            self.event("waiting_at_entry", obs, "waiting")
        if self.phase == "waiting":
            update = self.request_update(step, obs)
            return STOP, [update] if update is not None else outbox

        if self.phase == "authorized" and obs.occupies_corridor:
            self.entered = True
            self.event("entered_c1", obs, "crossing")
        if self.entered and not self.released and obs.cleared_exit:
            self.exit_step = step
            self.released = True
            self.event("fully_exited_c1", obs, "departing")
        if self.released and not self.acknowledged and step >= self.next_release:
            if self.release_attempts < self.max_attempts:
                reason = "actual_exit" if not self.release_attempts else "release_retry"
                outbox.append(self.send(Kind.RELEASE, self.exit_step, "C1", reason))
                self.release_attempts += 1
                self.next_release = step + self.retry
            else:
                self.record_timeout("release_timeout", obs)

        route = self.order.route
        if self.waypoint < len(route) and self.at(route[self.waypoint], obs):
            self.waypoint += 1
            if self.waypoint == len(route):
                self.event("order_completed", obs, "delivered")
        motion = STOP if self.waypoint == len(route) else self.track(route[self.waypoint], obs)
        return motion, outbox
