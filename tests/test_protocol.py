import unittest

from warehouse_sim.agent import Observation, VehicleAgent
from warehouse_sim.comm import CommBus
from warehouse_sim.messages import Kind, Message, Outbound
from warehouse_sim.resource import ResourceAgent


class ResourceProtocolTest(unittest.TestCase):
    def setUp(self):
        self.resource = ResourceAgent("test", ("A", "B"))

    def message(self, kind, vehicle, request, grant="", epoch="test"):
        return Message(kind, vehicle, epoch, request, grant)

    def test_tie_break_retry_and_old_release(self):
        a = self.message(Kind.REQUEST, "A", "a1")
        b = self.message(Kind.REQUEST, "B", "b1")
        expected = self.resource.decide(4, [b, a, a])
        self.assertEqual([(sent.destination, sent.message.grant) for sent in expected], [("A", "g1")])
        self.assertEqual(len(self.resource.pending), 1)
        retry = self.resource.decide(8, [a, a, b])
        self.assertEqual([sent.message.grant for sent in retry], ["g1"])
        self.assertEqual(self.resource.decide(10, [self.message(Kind.RELEASE, "B", "b1", "g1")]), [])
        release = self.message(Kind.RELEASE, "A", "a1", "g1")
        result = self.resource.decide(11, [release])
        self.assertEqual([(sent.message.kind, sent.destination) for sent in result],
                         [(Kind.ACK, "A"), (Kind.GRANT, "B")])
        duplicate = self.resource.decide(12, [release])
        self.assertEqual([sent.message.kind for sent in duplicate], [Kind.ACK])
        self.assertEqual(self.resource.active.vehicle, "B")
        self.assertEqual(self.resource.active.identifier, "g2")

    def test_stale_epoch_and_timeout_never_revoke(self):
        self.assertEqual(self.resource.decide(4, [self.message(Kind.REQUEST, "A", "a1", epoch="old")]), [])
        self.resource.decide(5, [self.message(Kind.REQUEST, "A", "a1")])
        self.assertEqual(self.resource.decide(1000, [self.message(Kind.REQUEST, "B", "b1")]), [])
        self.assertEqual(self.resource.active.vehicle, "A")

    def test_earlier_release_cannot_clear_new_grant_for_same_vehicle(self):
        old = self.message(Kind.RELEASE, "A", "a1", "g1")
        self.resource.decide(1, [self.message(Kind.REQUEST, "A", "a1")])
        self.resource.decide(2, [old])
        self.resource.decide(3, [self.message(Kind.REQUEST, "A", "a2")])
        replies = self.resource.decide(4, [old, self.message(Kind.RELEASE, "A", "a2", "g1")])
        self.assertEqual([(reply.message.kind, reply.message.request) for reply in replies], [(Kind.ACK, "a1")])
        self.assertEqual(self.resource.active.request, "a2")
        self.assertEqual(self.resource.active.identifier, "g2")


class VehicleProtocolTest(unittest.TestCase):
    def setUp(self):
        self.vehicle = VehicleAgent("A", {
            "direction": 1, "approach": (-2.58, 0.98), "route": [(-2.58, 0), (3.7, 0)], "start_step": 0,
        }, "test", "U", 1, 15, 16)
        self.waiting = Observation(-2.58, 0.98, 0, 0, False, False, frozenset())
        self.vehicle.decide(6, self.waiting, [])

    def grant(self, request="A-1", epoch="test", observed=7):
        return Message(Kind.GRANT, "C1", epoch, request, "g1", observed)

    def test_waits_for_matching_fresh_grant_and_local_clearance(self):
        motion, _ = self.vehicle.decide(8, self.waiting, [
            self.grant("B-1"), self.grant(epoch="old"), self.grant(observed=5),
        ])
        self.assertEqual(motion, (0, 0))
        self.assertEqual(self.vehicle.phase, "waiting")
        blocked = Observation(-2.58, 0.98, 0, 0, False, False, frozenset({(1, -1)}))
        motion, _ = self.vehicle.decide(9, blocked, [self.grant()])
        self.assertEqual(motion, (0, 0))
        self.assertEqual(self.vehicle.phase, "authorized")
        motion, _ = self.vehicle.decide(10, self.waiting, [])
        self.assertLess(motion[1], 0)

    def test_release_only_after_footprint_clears_and_retry_uses_same_grant(self):
        self.vehicle.decide(9, self.waiting, [self.grant()])
        crossing = Observation(2.1, 0, 0, 0, True, False, frozenset())
        self.assertEqual(self.vehicle.decide(10, crossing, [])[1], [])
        clear = Observation(2.34, 0, 0, 0, False, True, frozenset())
        first = self.vehicle.decide(11, clear, [])[1][0].message
        retry = self.vehicle.decide(26, clear, [])[1][0].message
        self.assertEqual(first, retry)
        self.assertEqual(first.kind, Kind.RELEASE)
        ack = Message(Kind.ACK, "C1", "test", "A-1", first.grant)
        self.assertEqual(self.vehicle.decide(41, clear, [ack])[1], [])


class LinkTest(unittest.TestCase):
    def test_broadcast_is_one_send_and_unicast_keeps_same_encoding(self):
        positions = {"A": (0, 0), "B": (2, 0), "C": (2, 2), "C1": (1, 0)}
        settings = {"delay_steps": 1, "header_bytes": 8, "range_m": 5}
        message = Message(Kind.REQUEST, "A", "test", "A-1")
        broadcast = CommBus(settings, {"duplicate": 1.0}, 11)
        broadcast.send(2, Outbound(message, "@nearby", "event"), positions)
        self.assertEqual(len(broadcast.packets), 1)
        self.assertEqual(dict(broadcast.deliver(2)), {})
        self.assertEqual(len(broadcast.deliver(3)["C1"]), 1)
        self.assertEqual(len(broadcast.deliver(4)["C1"]), 1)
        self.assertEqual(sum(row["disposition"] == "irrelevant" for row in broadcast.deliveries), 4)
        direct = CommBus(settings, {}, 11)
        direct.send(2, Outbound(message, "C1", "event"), positions)
        self.assertEqual(direct.packets[0]["payload_bytes"], broadcast.packets[0]["payload_bytes"])
        self.assertEqual(len(direct.deliver(3)["C1"]), 1)
        self.assertEqual(len(direct.deliveries), 1)


if __name__ == "__main__":
    unittest.main()
