"""Post-turn reidentification and crowd count, without inventing a turn Action."""
from rule_flow_fakes import ConfirmedAction

import json
import unittest
from unittest.mock import Mock

from rosie_interaction.personal_recognition_executor import PersonalRecognitionExecutor
from rosie_interaction.vision_persons import VisionPersons


class FakeVision:
    def __init__(self):
        self.count_callback = None
        self.count_calls = 0
        self.busy = False
        self.allow_count = True
        self.cancel_calls = 0

    def send_count_people_request(self, on_finished=None):
        self.count_calls += 1
        if not self.allow_count:
            return False
        self.count_callback = on_finished
        self.busy = True
        return True

    def finish_count(self, count, success=True):
        callback = self.count_callback
        self.count_callback = None
        self.busy = False
        callback(success, count)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return False  # CountPeople is a Service, not a cancellable Action.


class TestVisionFrameOrder(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.stream = VisionPersons(clock=lambda: self.now)

    def send(self, payload):
        return self.stream.receive(json.dumps({"persons": payload}))

    def test_first_frame_increment(self):
        self.assertEqual(self.stream.frame_number, 0)
        self.send([])
        self.assertEqual(self.stream.frame_number, 1)

    def test_invalid_frames_do_not_advance(self):
        self.send([{"person_id": 4}])
        self.assertFalse(self.stream.receive('{'))
        self.assertFalse(self.stream.receive('{"persons":1}'))
        self.assertEqual(self.stream.frame_number, 1)

    def test_only_subsequent_frame_may_match(self):
        self.send([{"identified": True, "person_id": 4, "name": "Alice"}])
        current = self.stream.frame_number
        self.assertIsNone(self.stream.find_registered("Alice", after_frame=current))
        self.send([{"identified": True, "person_id": 4, "name": "Alice"}])
        self.assertEqual(self.stream.find_registered("Alice", after_frame=current)["name"], "Alice")

    def test_changed_id_matches_but_stale_frame_does_not(self):
        self.send([{"identified": True, "person_id": 5, "name": "Alice"}])
        self.assertIsNotNone(self.stream.find_registered("Alice", after_frame=0))
        self.now += 3
        self.assertIsNone(self.stream.find_registered("Alice", after_frame=0))


class TestPostTurnRecognition(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.stream = VisionPersons(clock=lambda: self.now)
        self.vision = FakeVision()
        self.say = Mock()
        self.done = Mock()
        self.perception = Mock()
        self.executor = PersonalRecognitionExecutor(
            self.vision, self.say, self.done, persons=self.stream,
            clock=lambda: self.now, on_perception=self.perception, approach=ConfirmedAction())
        self.executor.start()
        proc = self.executor.procedure
        proc.operator_name = "Alice"
        self.assertTrue(proc.registration_finished(True, 4))
        self.assertTrue(proc.registration_announcement_finished())
        self.now += 60
        self.executor.update()
        self.assertEqual(proc.state, 'ready_to_turn')

    def push(self, people):
        self.assertTrue(self.stream.receive(json.dumps({"persons": people})))

    def start_count(self):
        self.assertTrue(self.executor.turn_started())
        self.assertTrue(self.executor.turn_finished(True))
        self.assertEqual(self.executor.procedure.state, 'ready_to_count')
        self.assertEqual(self.vision.count_calls, 0)
        self.executor.speech_finished(self.executor.pending_announcement)
        self.assertEqual(self.executor.procedure.state, 'counting')

    def finish_turn(self):
        self.start_count()
        self.vision.finish_count(3)
        self.assertEqual(self.executor.procedure.state, 'ready_to_identify')
        self.executor.speech_finished(self.executor.pending_announcement)
        self.assertEqual(self.executor.procedure.state, 'identifying')

    def identify(self):
        self.finish_turn()
        self.push([{"identified": True, "person_id": 4, "name": "Alice", "track_id": 30}])
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'announcing_recognition')
        self.assertEqual(self.vision.count_calls, 1)

    def test_turn_does_not_start_without_state(self):
        self.finish_turn()
        self.assertFalse(self.executor.turn_started())
        self.assertFalse(self.executor.turn_finished(True))

    def test_turn_failure_stops_and_does_not_count(self):
        self.assertTrue(self.executor.turn_started())
        self.assertFalse(self.executor.turn_finished(False))
        self.done.assert_called_once_with('failed')
        self.assertEqual(self.vision.count_calls, 0)

    def test_pre_turn_observation_does_not_identify(self):
        self.push([{"identified": True, "person_id": 4, "name": "Alice"}])
        self.finish_turn()
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'identifying')
        self.assertEqual(self.vision.count_calls, 1)

    def test_malformed_frame_does_not_satisfy_new_frame_rule(self):
        self.push([{"identified": True, "person_id": 4, "name": "Alice"}])
        self.finish_turn()
        self.stream.receive('wrong-json')
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'identifying')

    def test_unidentified_person_does_not_advance(self):
        self.finish_turn()
        self.push([{"identified": False, "person_id": 4, "name": "Alice"}])
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'identifying')

    def test_changed_ids_do_not_block_recognized_name(self):
        self.finish_turn()
        self.push([{"identified": True, "person_id": 9, "track_id": 4, "name": "Alice"}])
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'announcing_recognition')

    def test_name_conflict_does_not_advance(self):
        self.finish_turn()
        self.push([{"identified": True, "person_id": 4, "name": "Bob"}])
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'identifying')

    def test_new_frame_matches_registered_name_among_crowd(self):
        self.finish_turn()
        self.push([{"identified": True, "person_id": 9, "name": "Bob"},
                   {"identified": True, "person_id": 4, "name": "Alice"},
                   {"identified": False, "track_id": 33}])
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'announcing_recognition')
        self.assertTrue(any("I found" in call.args[0] for call in self.say.call_args_list))
        self.perception.assert_any_call(
            'Personal Recognition confirmed operator: Alice')
        self.assertEqual(self.vision.count_calls, 1)

    def test_count_precedes_identification_once(self):
        self.identify()
        self.executor.update()
        self.assertEqual(self.vision.count_calls, 1)
        self.assertEqual(self.executor.procedure.crowd_count, 3)
        self.assertEqual(self.executor.procedure.state, 'announcing_recognition')
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()
        self.say.assert_any_call(
            "I found Alice in the crowd. "
            "I'll approach the registered operator now.")
        self.perception.assert_any_call('Personal Recognition crowd count: 3')

    def test_count_zero_is_valid_service_result(self):
        self.start_count()
        self.vision.finish_count(0)
        self.assertEqual(self.executor.procedure.crowd_count, 0)
        self.assertEqual(self.executor.procedure.state, 'ready_to_identify')

    def test_count_unavailable_is_failure(self):
        self.start_count()
        self.vision.finish_count(-1, False)
        self.done.assert_called_once_with('failed')
        self.assertFalse(self.executor.active)

    def test_count_dispatch_failure_is_failure(self):
        self.executor.turn_started()
        self.executor.turn_finished(True)
        self.vision.allow_count = False
        self.executor.speech_finished(self.executor.pending_announcement)
        self.done.assert_called_once_with('failed')

    def test_cancel_count_holds_until_result(self):
        self.start_count()
        self.assertTrue(self.executor.request_cancel())
        self.assertTrue(self.executor.active)
        self.done.assert_not_called()
        self.vision.finish_count(5)
        self.done.assert_called_once_with('cancelled')
        self.assertFalse(self.executor.active)

    def test_timeout_count_holds_until_result(self):
        self.start_count()
        self.now = 410
        self.executor.update()
        self.assertTrue(self.executor.active)
        self.assertEqual(self.vision.cancel_calls, 1)
        self.vision.finish_count(3)
        self.done.assert_called_once_with('failed')

    def test_evidence_is_not_implied_by_recognition(self):
        self.start_count()
        self.vision.finish_count(3)
        self.assertFalse(self.executor.procedure.person_evidence)
        self.assertFalse(self.executor.procedure.crowd_evidence)
        self.done.assert_not_called()

    def test_cancel_after_count_is_immediate(self):
        self.start_count()
        self.vision.finish_count(3)
        self.assertTrue(self.executor.request_cancel())
        self.done.assert_called_once_with('cancelled')

    def test_no_new_frame_cannot_claim_identity(self):
        self.finish_turn()
        self.now += 5
        self.executor.update()
        self.assertEqual(self.executor.procedure.state, 'identifying')
        self.assertEqual(self.vision.count_calls, 1)


if __name__ == '__main__':
    unittest.main()
