"""Fixed tray point protocol, deterministic and simulation-only."""

import unittest
from types import SimpleNamespace as Box
from unittest.mock import Mock

from rosie_interaction.restaurant_tray_points import (
    RestaurantTrayPointTransfer, TRAY_POINTS,
)


class FakeManipulation:
    def __init__(self):
        self.pending = None
        self.goals = []
        self.reject = False
        self.held_object_name = None
        self.cancel_calls = 0
        self.next_id = 10

    def is_active(self):
        return self.pending is not None

    def send_pick_request(self, name, on_finished, allow_base_motion=True, object_id=0):
        if self.reject or self.is_active():
            return False
        goal = ('pick', name, allow_base_motion)
        if object_id:
            goal += (object_id,)
        self.goals.append(goal)
        self.pending = ('pick', name, on_finished, object_id)
        return True

    def send_place_request(self, target, on_finished, allow_base_motion=True):
        if self.reject or self.is_active():
            return False
        self.goals.append(('place', target, allow_base_motion))
        self.pending = ('place', target, on_finished)
        return True

    def finish(self, outcome='succeeded', **options):
        pending = self.pending
        step, name, callback = pending[:3]
        object_id = pending[3] if len(pending) == 4 else 0
        self.pending = None
        kind = name if step == 'pick' else (self.held_object_name or 'bottle')
        default = dict(success=True, object_name=kind,
                       holding=kind if step == 'pick' else '', error_code='')
        if step == 'pick':
            if not object_id:
                self.next_id += 1
                object_id = self.next_id
            default['object_id'] = object_id
        default.update(options)
        self.held_object_name = default['holding'] or None
        callback(outcome, Box(**default))

    def cancel_current(self):
        self.cancel_calls += 1
        return True


class TestTrayPointSequence(unittest.TestCase):
    def setUp(self):
        self.arm = FakeManipulation()
        self.a = RestaurantTrayPointTransfer(
            self.arm, ['bottle=bottle', 'apple=apple'],
            id_protocol_verified=True)
        self.replies = []

    def load(self, item='bottle'):
        self.assertTrue(self.a.transfer_to_tray(item, lambda *a: self.replies.append(a)))
        self.arm.finish()
        self.arm.finish()
        self.assertEqual(self.replies[-1][0], 'succeeded')

    def deliver(self, item='bottle'):
        self.assertTrue(self.a.transfer_to_customer_table(item, lambda *a: self.replies.append(a)))
        self.arm.finish()
        self.arm.finish()

    def test_three_confirmed_separate_positions(self):
        for i, item in enumerate(('bottle', 'bottle', 'apple'), 1):
            self.load(item)
            self.assertEqual(self.arm.goals[-1], ('place', f'tray_point_{i}', False))
        self.assertEqual([x[0] for x in self.a.stored], list(TRAY_POINTS))
        self.assertEqual([r[1].tray_slot for r in self.replies], list(TRAY_POINTS))
        self.assertFalse(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))

    def test_loading_only_after_pick_terminal_result(self):
        self.assertTrue(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.assertEqual(self.arm.goals, [('pick', 'bottle', False)])
        self.assertEqual(self.a.stored, [])
        self.arm.finish()
        self.assertEqual(self.arm.goals[-1], ('place', 'tray_point_1', False))
        self.assertEqual(self.a.stored, [])
        self.arm.finish()
        self.assertEqual([s[0] for s in self.a.stored], ['tray_point_1'])

    def test_delivery_uses_manipulation_id_and_customer_table_target(self):
        self.load()
        self.assertTrue(self.a.transfer_to_customer_table('bottle', lambda *a: self.replies.append(a)))
        self.assertEqual(self.arm.goals[-1], ('pick', 'bottle', False, 11))
        self.arm.finish()
        self.assertEqual(self.arm.goals[-1], ('place', 'table', False))
        self.assertEqual(len(self.a.stored), 1)
        self.arm.finish()
        self.assertEqual(self.a.stored, [])
        self.assertEqual(self.replies[-1][0], 'succeeded')
        self.assertEqual(self.replies[-1][1].destination, 'customer_table')

    def test_second_delivery_uses_second_slot(self):
        self.load('bottle')
        self.load('bottle')
        self.deliver('bottle')
        self.assertTrue(self.a.transfer_to_customer_table('bottle', lambda *a: self.replies.append(a)))
        self.assertEqual(self.arm.goals[-1], ('pick', 'bottle', False, 12))
        self.arm.finish()
        self.arm.finish()
        self.assertEqual(self.a.stored, [])

    def test_no_pick_from_tray_without_joao_verified_protocol(self):
        x = RestaurantTrayPointTransfer(self.arm, ['bottle=bottle'])
        self.assertFalse(x.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.assertEqual(self.arm.goals, [])

    def test_unknown_product_or_missing_class_mapping_rejected(self):
        self.assertFalse(self.a.transfer_to_tray('monster', lambda *a: self.replies.append(a)))
        self.assertEqual(self.arm.goals, [])

    def test_pick_mismatch_latches_manual_recovery(self):
        self.assertTrue(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.arm.finish(object_name='apple', holding='apple')
        self.assertTrue(self.a.uncertain)
        self.assertEqual(self.replies[-1][0], 'failed')
        self.assertFalse(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.assertFalse(any(x[0] == 'place' for x in self.arm.goals))

    def test_place_failure_never_marks_slot_loaded(self):
        self.assertTrue(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.arm.finish()
        self.arm.finish(outcome='failed', success=False)
        self.assertEqual(self.a.stored, [])
        self.assertTrue(self.a.uncertain)

    def test_success_flag_from_failed_action_never_counts(self):
        self.assertTrue(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.arm.finish(outcome='failed', success=True)
        self.assertTrue(self.a.uncertain)
        self.assertEqual(self.a.stored, [])

    def test_wrong_gripper_after_place_does_not_count(self):
        self.assertTrue(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.arm.finish()
        self.arm.finish(holding='bottle')
        self.assertTrue(self.a.uncertain)
        self.assertEqual(self.a.stored, [])

    def test_source_pick_unknown_after_loading_stops_delivery(self):
        self.load('bottle')
        self.assertTrue(self.a.transfer_to_customer_table('bottle', lambda *a: self.replies.append(a)))
        self.arm.finish(object_name='not_bottle', holding='not_bottle')
        self.assertTrue(self.a.uncertain)
        self.assertEqual(len(self.a.stored), 1)
        self.assertNotIn(('place', 'table', False), self.arm.goals)

    def test_table_placement_failure_does_not_remove_slot(self):
        self.load()
        self.assertTrue(self.a.transfer_to_customer_table('bottle', lambda *a: self.replies.append(a)))
        self.arm.finish()
        self.arm.finish(success=False, outcome='failed')
        self.assertEqual(len(self.a.stored), 1)
        self.assertTrue(self.a.uncertain)

    def test_never_delivers_to_person(self):
        self.load()
        self.deliver()
        self.assertNotIn(('place', 'person', False), self.arm.goals)

    def test_no_parallel_movements(self):
        self.assertTrue(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.assertFalse(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.assertFalse(self.a.transfer_to_customer_table('bottle', lambda *a: self.replies.append(a)))

    def test_failed_send_latches_uncertain(self):
        self.arm.reject = True
        self.assertFalse(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.assertTrue(self.a.uncertain)
        self.assertEqual(self.replies[-1][0], 'failed')

    def test_cancel_latches_and_late_pick_callback_cannot_place(self):
        self.assertTrue(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        callback = self.arm.pending[2]
        self.assertTrue(self.a.cancel_current())
        self.assertTrue(self.a.uncertain)
        self.arm.pending = None
        callback('succeeded', Box(success=True, object_name='bottle', holding='bottle'))
        self.assertEqual(self.arm.goals, [('pick', 'bottle', False)])
        self.assertEqual(self.a.stored, [])

    def test_unknown_holding_blocks_first_pick(self):
        self.arm.held_object_name = 'bottle'
        self.assertFalse(self.a.transfer_to_tray('bottle', lambda *a: self.replies.append(a)))
        self.assertEqual(self.arm.goals, [])

    def test_no_reuse_occupied_slot(self):
        self.load()
        self.assertTrue(self.a.transfer_to_tray('apple', lambda *a: self.replies.append(a)))
        self.arm.finish(object_name='apple', holding='apple')
        self.arm.finish(object_name='apple', holding='')
        self.assertEqual(self.a.stored[1][0], 'tray_point_2')


if __name__ == '__main__':
    unittest.main()
