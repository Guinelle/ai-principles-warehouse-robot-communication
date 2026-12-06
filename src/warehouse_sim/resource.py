"""Message-driven, exclusive ownership for one corridor."""

from dataclasses import dataclass

from .messages import Kind, Message, Outbound


@dataclass(frozen=True)
class Grant:
    vehicle: str
    request: str
    identifier: str


class ResourceAgent:
    def __init__(self, epoch, vehicles):
        self.epoch = epoch
        self.vehicles = frozenset(vehicles)
        self.active = None
        self.pending = {}
        self.completed = {}
        self.grant_count = 0

    def reply(self, kind, grant, step, reason):
        message = Message(kind, "C1", self.epoch, grant.request, grant.identifier, step)
        return Outbound(message, grant.vehicle, reason)

    def decide(self, step, inbox):
        outbox = []
        for msg in inbox:
            if msg.epoch != self.epoch or msg.resource != "C1" or msg.sender not in self.vehicles:
                continue
            key = (msg.sender, msg.request)
            if msg.kind == Kind.REQUEST:
                if self.active and key == (self.active.vehicle, self.active.request):
                    if not any(sent.message.kind == Kind.GRANT for sent in outbox):
                        outbox.append(self.reply(Kind.GRANT, self.active, step, "request_retry"))
                elif key not in self.completed:
                    self.pending.setdefault(key, step)
            elif msg.kind == Kind.RELEASE:
                if self.active == Grant(*key, msg.grant):
                    self.completed[key] = self.active
                    self.active = None
                if key in self.completed and self.completed[key].identifier == msg.grant:
                    outbox.append(self.reply(Kind.ACK, self.completed[key], step, "release_ack"))

        if self.active is None and self.pending:
            key = min(self.pending, key=lambda item: (self.pending[item], *item))
            del self.pending[key]
            self.grant_count += 1
            self.active = Grant(*key, f"g{self.grant_count}")
            outbox.append(self.reply(Kind.GRANT, self.active, step, "new_grant"))
        return outbox
