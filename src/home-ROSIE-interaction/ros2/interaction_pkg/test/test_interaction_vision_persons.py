"""Live ROS 2 people metadata, freshness and Personal Recognition matching."""

import json
import unittest
from unittest.mock import Mock

from rosie_interaction.vision_persons import VisionPersons
from rosie_interaction.personal_recognition_executor import (
    INTRODUCTION, PersonalRecognitionExecutor
)


class TestVisionPersons(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.persons = VisionPersons(clock=lambda: self.now, max_age_seconds=2.5)

    def push(self, people):
        return self.persons.receive(json.dumps({"persons": people}))

    def test_starts_without_observations(self):
        self.assertIsNone(self.persons.visible_count())
        self.assertIsNone(self.persons.find_registered("Alice"))

    def test_empty_frame_is_different_from_no_frame(self):
        self.assertTrue(self.push([]))
        self.assertEqual(self.persons.visible_count(), 0)

    def test_accepts_documented_people_envelope(self):
        self.push([{"identified": False, "track_id": 3, "name": ""}])
        self.assertEqual(self.persons.visible_count(), 1)

    def test_top_level_list_also_supported(self):
        self.assertTrue(self.persons.receive('[{"track_id":2}]'))
        self.assertEqual(self.persons.visible_count(), 1)

    def test_invalid_json_does_not_replace_last_valid_frame(self):
        self.push([{"track_id": 3}])
        for invalid in ('bad-json', '{}', '{"persons": 2}', '{"persons": [3]}', 'false', None):
            self.assertFalse(self.persons.receive(invalid))
        self.assertEqual(self.persons.visible_count(), 1)

    def test_expired_detections_are_not_used(self):
        self.push([{"identified": True, "person_id": 7, "name": "Alice"}])
        self.now += 3.0
        self.assertIsNone(self.persons.visible_count())
        self.assertIsNone(self.persons.find_registered("Alice"))

    def test_matching_requires_confirmed_name_not_id(self):
        self.push([
            {"identified": False, "person_id": 7, "name": "Alice"},
            {"identified": True, "person_id": 7, "name": "Bob"},
            {"identified": True, "person_id": 99, "track_id": 14, "name": " Alice "},
        ])
        self.assertEqual(self.persons.find_registered("alice")["track_id"], 14)
        self.assertIsNone(self.persons.find_registered("Sam"))

    def test_confirmed_name_works_without_numeric_ids(self):
        for metadata in ({}, {"person_id": -1}, {"person_id": True},
                         {"person_id": "7"}, {"track_id": 999, "person_id": 8}):
            self.push([dict(metadata, identified=True, name="Alice")])
            self.assertIsNotNone(self.persons.find_registered(" ALICE "))

    def test_missing_names_and_duplicate_names_do_not_match(self):
        for people in ([{"identified": True, "person_id": 7}],
                       [{"identified": True, "name": ""}],
                       [{"identified": True, "name": "Alice"},
                        {"identified": True, "name": " alice "}]):
            self.push(people)
            self.assertIsNone(self.persons.find_registered("Alice"))
        self.assertIsNone(self.persons.find_registered(""))
        self.assertIsNone(self.persons.find_registered(None))

    def test_new_empty_frame_removes_prior_match(self):
        self.push([{"identified": True, "name": "Alice"}])
        self.assertIsNotNone(self.persons.find_registered("Alice"))
        self.push([])
        self.assertIsNone(self.persons.find_registered("Alice"))


class TestWelcomeWithPersonStream(unittest.TestCase):
    def setUp(self):
        self.now = 20.0
        self.stream = VisionPersons(clock=lambda: self.now)
        self.vision = Mock()
        self.say = Mock()
        self.done = Mock()
        self.executor = PersonalRecognitionExecutor(
            self.vision, self.say, self.done, clock=lambda: self.now,
            persons=self.stream
        )
        self.executor.start()

    def test_waits_two_seconds_and_greets_one_visible_person(self):
        self.stream.receive('{"persons":[{"track_id":5}]}')
        self.executor.update()
        self.say.assert_not_called()
        self.now += 2
        self.executor.update()
        self.say.assert_called_once_with(INTRODUCTION)
        self.vision.send_count_people_request.assert_not_called()

    def test_two_people_are_not_assumed_to_be_nearest(self):
        self.stream.receive('{"persons":[{"track_id":5},{"track_id":6}]}')
        self.now += 2
        self.executor.update()
        self.say.assert_not_called()
        self.vision.send_count_people_request.assert_not_called()

    def test_stream_zero_people_does_not_trigger_false_greeting(self):
        self.stream.receive('{"persons":[]}')
        self.now += 2
        self.executor.update()
        self.say.assert_not_called()
        self.vision.send_count_people_request.assert_not_called()

    def test_stale_stream_falls_back_to_service(self):
        self.stream.receive('{"persons":[{"track_id":5}]}')
        self.now += 3
        self.executor.update()
        self.vision.send_count_people_request.assert_called_once()


if __name__ == '__main__':
    unittest.main()
