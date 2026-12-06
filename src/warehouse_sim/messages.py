"""Shared application payload and transport envelope."""

from dataclasses import asdict, dataclass
from enum import StrEnum
import json


class Kind(StrEnum):
    REQUEST = "REQUEST"
    GRANT = "GRANT"
    RELEASE = "RELEASE"
    ACK = "RELEASE_ACK"
    ROAD_BLOCKED = "ROAD_BLOCKED"


@dataclass(frozen=True)
class Message:
    kind: Kind
    sender: str
    epoch: str
    request: str
    grant: str = ""
    observed_step: int = 0
    resource: str = "C1"
    sent_step: int = 0
    sequence: int = 0

    def encode(self):
        return json.dumps(asdict(self), separators=(",", ":")).encode("utf-8")

    @classmethod
    def decode(cls, data):
        fields = json.loads(data)
        fields["kind"] = Kind(fields["kind"])
        return cls(**fields)


@dataclass(frozen=True)
class Outbound:
    message: Message
    destination: str
    reason: str
