"""Full Restaurant stage6/7 mocked workflow via existing Pick/Place callbacks."""

import unittest
from types import SimpleNamespace as Box
from unittest.mock import Mock

from rosie_interaction.restaurant_executor import RestaurantExecutor
from rosie_interaction.restaurant_tray_points import RestaurantTrayPointTransfer


class Arm:
    def __init__(self):
        self.pending = None
        self.goals = []
        self.held_object_name = None
        self.slot_class = {}
        self.slot_id = {}
        self.held_id = None
        self.next_id = 30
        self.cancel_count = 0

    def is_active(self):
        return self.pending is not None

    def send_pick_request(self, name, on_finished, allow_base_motion, object_id=0):
        if self.is_active():
            return False
        self.pending = ('pick', name, on_finished, object_id)
        self.goals.append(('pick', name, allow_base_motion, object_id))
        return True

    def send_place_request(self, target, on_finished, allow_base_motion):
        if self.is_active():
            return False
        self.pending = ('place', target, on_finished)
        self.goals.append(('place', target, allow_base_motion))
        return True

    def finish(self, success=True, name_override=None):
        pending = self.pending
        op, value, callback = pending[:3]
        requested_id = pending[3] if len(pending) == 4 else 0
        self.pending = None
        if op == 'pick':
            if requested_id:
                class_name = value
                actual_id = requested_id
            else:
                class_name = value
                self.next_id += 1
                actual_id = self.next_id
            self.held_object_name = class_name if success else None
            self.held_id = actual_id if success else None
            callback('succeeded' if success else 'failed', Box(
                success=success, object_name=name_override or class_name,
                object_id=actual_id,
                holding=self.held_object_name or ''))
        else:
            class_name = self.held_object_name
            if success and value.startswith('tray_point'):
                self.slot_class[value] = class_name
                self.slot_id[value] = self.held_id
            if success and value == 'table':
                for slot, identity in list(self.slot_id.items()):
                    if identity == self.held_id:
                        self.slot_id.pop(slot)
                        self.slot_class.pop(slot)
                        break
            self.held_object_name = None if success else class_name
            if success:
                self.held_id = None
            callback('succeeded' if success else 'failed', Box(
                success=success, object_name=name_override or class_name,
                holding=self.held_object_name or ''))

    def cancel_current(self):
        self.cancel_count += 1
        return True


class Navigation:
    def __init__(self):
        self.goal = None
        self.callback = None

    def is_active(self):
        return self.goal is not None

    def send_request(self, goal, on_finished):
        if self.goal:
            return False
        self.goal = goal
        self.callback = on_finished
        return True

    def arrive(self, success=True):
        self.goal = None
        self.callback(success)


class TestFixedTrayIntegratedStage8(unittest.TestCase):
    def setUp(self):
        self.arm = Arm()
        self.transfer = RestaurantTrayPointTransfer(
            self.arm, ['bottle=bottle', 'apple=apple'], id_protocol_verified=True)
        self.navigation = Navigation()
        self.say = Mock()
        self.on_finished = Mock()
        self.executor = RestaurantExecutor(
            Mock(), self.say, self.on_finished,
            navigation=self.navigation, tray_transfer=self.transfer,
            tray_mode=True, tray_loading_enabled=True, tray_delivery_enabled=True)
        self.executor.procedure.max_orders = 1

    def ready(self, order):
        e = self.executor
        e.active = True
        e.procedure.state = 'ready_to_collect'
        e.procedure.started_at = e.procedure.clock()
        e.procedure.customer = dict(id='track:3', order=list(order), collected=[],
                                    delivered=[], table_location='restaurant_table_1')
        e.procedure.customers = [e.procedure.customer]

    def load(self, order):
        self.ready(order)
        self.assertTrue(self.executor._start_tray_collection())
        for i, _ in enumerate(order):
            self.arm.finish()
            self.assertEqual(self.arm.goals[-1][1], f'tray_point_{i+1}')
            self.arm.finish()
        self.assertEqual(self.executor.procedure.state, 'ready_to_return_customer')
        self.assertFalse(self.navigation.is_active())

    def test_three_units_no_navigation_until_all_three_loaded(self):
        self.load(['bottle', 'apple', 'bottle'])
        self.assertEqual([x[0] for x in self.transfer.stored],
                         ['tray_point_1', 'tray_point_2', 'tray_point_3'])
        spoken = self.say.call_args.args[0]
        self.assertTrue(self.executor.speech_finished(spoken))
        self.assertEqual(self.navigation.goal, 'restaurant_table_1')

    def test_three_units_delivered_sequentially_to_table(self):
        order = ['bottle', 'apple', 'bottle']
        self.load(order)
        self.assertTrue(self.executor.speech_finished(self.say.call_args.args[0]))
        self.navigation.arrive()
        for i, name in enumerate(order, 1):
            self.assertEqual(self.arm.goals[-1][1], name)
            self.assertEqual(self.arm.goals[-1][3], 30 + i)
            self.arm.finish()
            self.assertEqual(self.arm.goals[-1][1], 'table')
            self.arm.finish()
        self.assertEqual(self.executor.procedure.delivered_count, 3)
        self.assertEqual(self.executor.procedure.orders[0]['delivered'], order)
        self.on_finished.assert_called_once_with('completed')
        self.assertEqual(self.transfer.stored, [])

    def test_failed_pick_after_first_load_does_not_start_navigation(self):
        self.ready(['bottle', 'apple'])
        self.assertTrue(self.executor._start_tray_collection())
        self.arm.finish()
        self.arm.finish()
        self.arm.finish(success=False)
        self.assertEqual(self.executor.procedure.state, 'manual_recovery')
        self.assertFalse(self.navigation.is_active())
        self.on_finished.assert_not_called()

    def test_failed_table_place_keeps_task_locked(self):
        self.load(['bottle'])
        self.executor.speech_finished(self.say.call_args.args[0])
        self.navigation.arrive()
        self.arm.finish()
        self.arm.finish(success=False)
        self.assertEqual(self.executor.procedure.state, 'manual_recovery')
        self.on_finished.assert_not_called()


if __name__ == '__main__':
    unittest.main()
