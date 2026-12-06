"""Direction-independent link randomness and separate send/delivery ledgers."""

from collections import defaultdict
from dataclasses import replace
from hashlib import blake2b
from heapq import heappop, heappush
from math import dist
from random import Random

from .messages import Kind, Message


class CommBus:
    def __init__(self, settings, profile, seed):
        self.settings = settings
        self.profile = profile
        self.seed = seed
        self.queue = []
        self.packets = []
        self.deliveries = []
        self.link_attempts = defaultdict(int)
        self.held_until = None
        self.dropped_grant = False
        self.delivery_id = 0

    def send(self, step, outbound, positions):
        draft, dest = outbound.message, outbound.destination
        packet = replace(draft, sent_step=step, sequence=len(self.packets) + 1)
        payload = packet.encode()
        broadcast = dest.startswith("@")
        self.packets.append({
            "decision_step": step, "msg_id": packet.sequence, "type": packet.kind,
            "sender": packet.sender, "intended_dest": dest,
            "trigger_reason": outbound.reason,
            "delivery_mode": "broadcast" if broadcast else "unicast",
            "request_id": packet.request, "grant_id": packet.grant,
            "observed_step": packet.observed_step,
            "payload_bytes": len(payload), "header_bytes": self.settings["header_bytes"],
        })
        receivers = sorted(positions.keys() - {packet.sender}) if broadcast else [dest]
        for receiver in receivers:
            self.schedule(step, packet, payload, receiver, positions, dest == "@all")

    def schedule(self, step, packet, payload, receiver, positions, global_range):
        self.delivery_id += 1
        row = {"msg_id": packet.sequence, "receiver": receiver, "decision_step": step,
               "delivered_step": "", "disposition": "", "dropped_reason": "", "copy": 1}
        if not global_range and dist(positions[packet.sender], positions[receiver]) > self.settings["range_m"]:
            self.deliveries.append({**row, "dropped_reason": "out_of_range"})
            return
        key = (packet.sender, receiver, packet.kind, packet.request)
        self.link_attempts[key] += 1
        entropy = repr((self.seed, key, self.link_attempts[key])).encode()
        random = Random(int.from_bytes(blake2b(entropy, digest_size=8).digest(), "big"))
        lost = random.random() < self.profile.get("loss", 0.0)
        duplicate = random.random() < self.profile.get("duplicate", 0.0)
        due = step + self.settings["delay_steps"] + random.randint(0, self.profile.get("jitter_steps", 0))
        if packet.kind == Kind.GRANT and receiver == "B":
            if self.profile.get("block_b_grant"):
                self.deliveries.append({**row, "dropped_reason": "injected_blackout"})
                return
            if self.profile.get("drop_first_b_grant") and not self.dropped_grant:
                self.dropped_grant = True
                self.deliveries.append({**row, "dropped_reason": "injected_drop"})
                return
            hold = self.profile.get("hold_b_grant_steps", 0)
            if hold:
                if self.held_until is None:
                    self.held_until = due + hold
                due = max(due, self.held_until)
        if lost:
            self.deliveries.append({**row, "dropped_reason": "link_loss"})
            return
        heappush(self.queue, (due, self.delivery_id, payload, row))
        if duplicate:
            self.delivery_id += 1
            heappush(self.queue, (due + 1, self.delivery_id, payload, {**row, "copy": 2}))

    def deliver(self, step):
        inboxes = defaultdict(list)
        while self.queue and self.queue[0][0] <= step:
            _, _, payload, row = heappop(self.queue)
            msg = Message.decode(payload)
            receiver = row["receiver"]
            relevant = msg.kind != Kind.REQUEST or receiver == "C1"
            self.deliveries.append({
                **row, "delivered_step": step, "disposition": "protocol" if relevant else "irrelevant",
            })
            if relevant:
                inboxes[receiver].append(msg)
        return inboxes

    def finish(self):
        for _, _, _, row in sorted(self.queue):
            self.deliveries.append({**row, "dropped_reason": "run_ended"})
