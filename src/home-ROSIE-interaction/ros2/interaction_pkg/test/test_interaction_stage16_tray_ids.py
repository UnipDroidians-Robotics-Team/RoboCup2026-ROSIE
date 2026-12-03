"""Stage 16: strict numeric manipulation ID -> fixed tray point tracking."""

import unittest
from types import SimpleNamespace as Result

from rosie_interaction.restaurant_tray_points import RestaurantTrayPointTransfer


class Arm:
    def __init__(self):
        self.held_object_name = None
        self.pending = None
        self.goals = []
        self.next_object_id = 41
        self.last_location = {}
        self.current_object_id = None
        self.cancel_count = 0

    def is_active(self):
        return self.pending is not None

    def send_pick_request(self, name, on_finished=None, allow_base_motion=True,
                          object_id=0):
        if self.pending is not None:
            return False
        self.goals.append(('pick', name, object_id, allow_base_motion))
        self.pending = ('pick', name, object_id, on_finished)
        return True

    def send_place_request(self, target, on_finished=None, allow_base_motion=True):
        if self.pending is not None:
            return False
        self.goals.append(('place', target, allow_base_motion))
        self.pending = ('place', target, on_finished)
        return True

    def finish(self, outcome='succeeded', result_id=None, result_name=None,
               result_held=None, override_success=None, place_result_id=None):
        step, value, *rest = self.pending
        self.pending = None
        if step == 'pick':
            requested_id, callback = rest
            if requested_id:
                actual_id = requested_id
            else:
                actual_id = self.next_object_id
                self.next_object_id += 1
            if result_id is not None:
                actual_id = result_id
            name = result_name or value
            holding = name if result_held is None else result_held
            result = Result(success=(outcome == 'succeeded' if override_success is None
                                     else override_success), object_id=actual_id,
                            object_name=name, holding=holding)
            self.held_object_name = holding or None
            if outcome == 'succeeded' and result.success:
                self.current_object_id = actual_id
            callback(outcome, result)
        else:
            callback = rest[0]
            name = result_name or self.held_object_name or 'bottle'
            holding = '' if result_held is None else result_held
            data = dict(success=(outcome == 'succeeded' if override_success is None
                                 else override_success), object_name=name,
                        holding=holding)
            if place_result_id is not None:
                data['object_id'] = place_result_id
            self.held_object_name = holding or None
            if outcome == 'succeeded' and data['success']:
                self.last_location[self.current_object_id] = value
            callback(outcome, Result(**data))

    def cancel_current(self):
        self.cancel_count += 1
        return True


class TestTrayIdTracking(unittest.TestCase):
    def setUp(self):
        self.arm = Arm()
        self.adapter = RestaurantTrayPointTransfer(
            self.arm, ['water=bottle', 'juice=bottle', 'apple=apple'],
            id_protocol_verified=True)
        self.results = []

    def begin_load(self, name='water'):
        return self.adapter.transfer_to_tray(name, lambda *result: self.results.append(result))

    def load(self, name='water'):
        self.assertTrue(self.begin_load(name))
        self.arm.finish()
        self.arm.finish()
        self.assertEqual(self.results[-1][0], 'succeeded')

    def begin_delivery(self, name='water'):
        return self.adapter.transfer_to_customer_table(
            name, lambda *result: self.results.append(result))

    def test_three_items_with_duplicate_class_preserve_unique_ids(self):
        for n in ('water', 'juice', 'apple'):
            self.load(n)
        self.assertEqual(self.adapter.stored, [
            ('tray_point_1', 'water', 'bottle', 41),
            ('tray_point_2', 'juice', 'bottle', 42),
            ('tray_point_3', 'apple', 'apple', 43)])
        self.assertEqual(self.arm.last_location, {
            41: 'tray_point_1', 42: 'tray_point_2', 43: 'tray_point_3'})

    def test_retrieves_by_id_without_passing_slot_as_object_name(self):
        self.load()
        self.assertTrue(self.begin_delivery())
        self.assertEqual(self.arm.goals[-1], ('pick', 'bottle', 41, False))
        self.arm.finish()
        self.assertEqual(self.arm.goals[-1], ('place', 'table', False))
        self.arm.finish()
        self.assertEqual(self.results[-1][1].object_id, 41)
        self.assertEqual(self.results[-1][1].tray_slot, 'tray_point_1')
        self.assertEqual(self.results[-1][1].destination, 'customer_table')

    def test_all_three_delivered_in_order_using_ids(self):
        for item in ('water', 'juice', 'apple'):
            self.load(item)
        for i, item in enumerate(('water', 'juice', 'apple'), 41):
            self.assertTrue(self.begin_delivery(item))
            self.assertEqual(self.arm.goals[-1][2], i)
            self.arm.finish()
            self.arm.finish()
        self.assertEqual(self.adapter.stored, [])
        self.assertEqual(len(self.results), 6)
        self.assertNotIn('person', [g[1] for g in self.arm.goals])

    def test_cannot_load_without_explicit_protocol_ack(self):
        gate = RestaurantTrayPointTransfer(self.arm, ['water=bottle'])
        self.assertFalse(gate.transfer_to_tray('water', lambda *a: None))
        self.assertEqual(self.arm.goals, [])

    def test_missing_numeric_id_cannot_be_stored(self):
        self.assertTrue(self.begin_load())
        # Legacy fake may not provide an object_id. Fail closed.
        _step, _name, _id, callback = self.arm.pending
        self.arm.pending = None
        callback('succeeded', Result(success=True, object_name='bottle', holding='bottle'))
        self.assertTrue(self.adapter.uncertain)
        self.assertEqual(self.adapter.stored, [])
        self.assertEqual(len(self.arm.goals), 1)

    def test_zero_id_cannot_be_stored(self):
        self.assertTrue(self.begin_load())
        self.arm.finish(result_id=0)
        self.assertTrue(self.adapter.uncertain)
        self.assertEqual(self.adapter.stored, [])

    def test_string_vision_uuid_is_not_manipulation_id(self):
        self.assertTrue(self.begin_load())
        self.arm.finish(result_id='obj_1')
        self.assertTrue(self.adapter.uncertain)
        self.assertEqual(self.adapter.stored, [])

    def test_boolean_id_is_not_manipulation_id(self):
        self.assertTrue(self.begin_load())
        self.arm.finish(result_id=True)
        self.assertTrue(self.adapter.uncertain)

    def test_out_of_range_id_rejected(self):
        self.assertTrue(self.begin_load())
        self.arm.finish(result_id=2147483648)
        self.assertTrue(self.adapter.uncertain)

    def test_duplicate_id_for_two_bottles_latches(self):
        self.load()
        self.assertTrue(self.begin_load('juice'))
        self.arm.finish(result_id=41)
        self.assertTrue(self.adapter.uncertain)
        self.assertEqual(len(self.adapter.stored), 1)
        self.assertEqual(self.arm.goals[-1], ('pick', 'bottle', 0, False))

    def test_wrong_id_on_tray_pick_never_places_on_table(self):
        self.load()
        self.assertTrue(self.begin_delivery())
        self.arm.finish(result_id=888)
        self.assertTrue(self.adapter.uncertain)
        self.assertEqual(len(self.adapter.stored), 1)
        self.assertFalse(any(g[0] == 'place' and g[1] == 'table' for g in self.arm.goals))

    def test_correct_id_wrong_class_never_places(self):
        self.load()
        self.assertTrue(self.begin_delivery())
        self.arm.finish(result_name='apple', result_held='apple')
        self.assertTrue(self.adapter.uncertain)

    def test_wrong_id_on_tray_place_result_blocks_inventory(self):
        self.assertTrue(self.begin_load())
        self.arm.finish()
        self.arm.finish(place_result_id=999)
        self.assertTrue(self.adapter.uncertain)
        self.assertEqual(self.adapter.stored, [])

    def test_wrong_id_on_table_place_result_blocks_delivery(self):
        self.load()
        self.assertTrue(self.begin_delivery())
        self.arm.finish()
        self.arm.finish(place_result_id=999)
        self.assertTrue(self.adapter.uncertain)
        self.assertEqual(len(self.adapter.stored), 1)

    def test_missing_pick_return_cannot_erase_tray_item(self):
        self.load()
        self.assertTrue(self.begin_delivery())
        self.arm.finish(result_id=0)
        self.assertTrue(self.adapter.uncertain)
        self.assertEqual(len(self.adapter.stored), 1)

    def test_cancel_latches_and_callback_ignored(self):
        self.load()
        self.assertTrue(self.begin_delivery())
        callback = self.arm.pending[3]
        self.assertTrue(self.adapter.cancel_current())
        self.arm.pending = None
        callback('succeeded', Result(success=True, object_id=41,
                                     object_name='bottle', holding='bottle'))
        self.assertTrue(self.adapter.uncertain)
        self.assertEqual(len(self.adapter.stored), 1)
        self.assertFalse(any(g[0] == 'place' and g[1] == 'table' for g in self.arm.goals))


if __name__ == '__main__':
    unittest.main()
