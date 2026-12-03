"""Two complete Restaurant runs, no hardware, explicit human/robot evidence."""
import json
from types import SimpleNamespace as Box
from unittest.mock import Mock

import pytest

from rosie_interaction.restaurant_executor import RestaurantExecutor
from rosie_interaction.restaurant_order import parse_confirmation
from rosie_interaction.procedure_activation import parse_procedure_command
from rosie_interaction.restaurant_reporting import restaurant_snapshot
from test_interaction_restaurant_table_stage3 import FakeRegistrar, FakeVision
from test_interaction_restaurant_tray_delivery_stage7 import FakeNavigation, FakeTray


class Vision(FakeVision):
    def send_register_request(self, name, *, track_id, on_finished, announce):
        assert track_id > 0 and announce is False
        self.registered = (name, track_id)
        self.registration_done = on_finished
        self.active = True
        return True

    def register_result(self, success=True, person_id=101):
        self.active = False
        self.registration_done(success, person_id)

    def cancel_register(self):
        self.cancels += 1
        return True


class Run:
    def __init__(self, assisted=True, **options):
        self.now = 1000.0
        self.vision, self.nav, self.tray = Vision(), FakeNavigation(), FakeTray()
        self.map = FakeRegistrar()
        self.finished, self.say = Mock(), Mock()
        self.manipulation = Mock()
        self.manipulation.is_active.return_value = False
        self.manipulation.held_object_name = ''
        self.e = RestaurantExecutor(
            self.vision, self.say, self.finished, clock=lambda: self.now,
            evidence_clock=lambda: self.now,
            bar_registrar=self.map, table_registrar=self.map,
            navigation=self.nav, manipulation=self.manipulation,
            tray_transfer=self.tray, tray_mode=True,
            tray_loading_enabled=True, tray_delivery_enabled=True,
            register_customers=True, return_to_bar=True,
            menu_items=['bottle', 'apple'], **options)
        assert self.e.start('bar', assisted=assisted)
        self.map.finish()

    def spoken(self):
        text = self.say.call_args.args[0]
        assert self.e.speech_finished(text), (self.e.procedure.state, text)

    def reply(self, text):
        self.spoken()
        assert self.e.answer_received(text)

    def photo(self, name='Alex', track=3, stamp=None, identifier='photo1'):
        return Box(kind='person', annotated=True, evidence_id=identifier,
                   names=[name], classes=['person'], ids=[str(track)],
                   image=Box(header=Box(stamp=Box(sec=int(self.now if stamp is None else stamp), nanosec=0))))

    def register(self, name='Alex', track=3):
        self.vision.arrive(track)
        self.map.finish()
        assert self.e.procedure.state == 'asking_customer_name'
        self.reply('My name is ' + name)
        self.spoken()
        self.vision.register_result(person_id=100+track)
        assert self.e.procedure.state == 'awaiting_customer_photo'
        assert self.e.evidence_received(self.photo(name, track, identifier='photo'+str(track)))
        self.e.update()
        assert self.e.procedure.state == 'listening_order'

    def order(self):
        self.reply('two bottles and an apple')
        self.reply('Yes, Rosie')
        assert self.nav.goals == [] or self.nav.goals[-1] == 'bar'
        self.spoken()
        assert self.nav.goals[-1] == 'bar'
        self.nav.finish()
        self.spoken()
        assert self.e.procedure.state == 'collecting_order'


@pytest.mark.parametrize('assisted', [True, False])
def test_two_customers_registered_served_and_return_to_bar_after_each(assisted):
    r = Run(assisted)
    for index, (name, track) in enumerate([('Alex', 3), ('Maria', 8)], 1):
        r.register(name, track)
        r.order()
        if assisted:
            before = len(r.nav.goals)
            r.reply('No, Rosie')
            assert len(r.nav.goals) == before
            r.reply('Yes, Rosie')
        else:
            for _ in range(3):
                r.tray.load_result()
        assert r.e.procedure.state == 'ready_to_return_customer'
        r.spoken()
        assert r.nav.goals[-1] == f'restaurant_table_{index}'
        r.nav.finish()
        if assisted:
            assert not r.e.answer_received('yes')  # no listening before TTS finishes
            r.reply('Yes Rosie')
        else:
            for _ in range(3):
                r.tray.table_result()
        assert r.e.procedure.state == 'ready_to_return_bar'
        assert r.vision.requests == index  # never search next customer at the table
        r.finished.assert_not_called()
        r.spoken()
        assert r.nav.goals[-1] == 'bar'
        r.nav.finish()
        r.finished.assert_not_called()  # announce at bar before closing/restarting
        r.spoken()
    assert r.nav.goals == ['bar', 'restaurant_table_1', 'bar', 'bar', 'restaurant_table_2', 'bar']
    r.finished.assert_called_once_with('completed')
    snapshot = restaurant_snapshot(r.e.procedure, 'completed')
    assert snapshot['confirmed_delivered_units'] == 6
    assert [c['name'] for c in snapshot['customers']] == ['Alex', 'Maria']
    assert all(c['evidence_id'] and c['returned_to_bar'] for c in snapshot['customers'])
    assert snapshot['assisted'] == assisted
    if assisted:
        assert r.tray.pick_requests == r.tray.delivery_requests == []
        assert r.manipulation.mock_calls == []
        assert all(c['delivery_method'] == 'human_confirmed_on_table' for c in snapshot['customers'])
    else:
        assert len(r.tray.pick_requests) == len(r.tray.delivery_requests) == 6


@pytest.mark.parametrize('answer', ['Yes Rosie', 'Yes, Rosie.', 'Rosie, yes', 'yes', 'Yes, Rose!'])
def test_natural_positive_confirmation(answer):
    assert parse_confirmation(answer) is True


@pytest.mark.parametrize('answer', ['No Rosie', 'No, Rosie.', 'Rosie, no', 'no'])
def test_natural_negative_confirmation(answer):
    assert parse_confirmation(answer) is False


@pytest.mark.parametrize('answer', ['maybe Rosie', 'yesterday Rosie', 'yes but an item is missing', 'yes Rosie no'])
def test_ambiguous_answers_do_not_confirm(answer):
    assert parse_confirmation(answer) is None


def test_voice_names_remain_distinct():
    assert parse_procedure_command('Rosie, start restaurant') == ('start', 'restaurant')
    assert parse_procedure_command('Rosie, start restaurant assisted') == ('start', 'restaurant_assisted')
    assert parse_procedure_command('Rosie, stop restaurant assisted') == ('stop', 'restaurant_assisted')


def test_name_required_and_photo_matches_name_despite_changed_track():
    r = Run()
    r.vision.arrive(3); r.map.finish()
    r.reply('skip')
    assert r.e.procedure.state == 'asking_customer_name'
    r.reply('Alex'); r.spoken()
    assert not r.e.evidence_received(r.photo('Other'))
    assert r.e.evidence_received(r.photo(track=4))
    assert not r.e.evidence_received(r.photo(stamp=900))
    # Evidence can arrive before Action result; only both let us proceed.
    assert r.e.evidence_received(r.photo())
    r.e.update()
    assert r.e.procedure.state == 'registering_customer'
    r.vision.register_result()
    r.e.update()
    assert r.e.procedure.state == 'listening_order'


def test_registration_failure_retries_without_anonymous_customer():
    r = Run()
    r.vision.arrive(3); r.map.finish()
    r.reply('Alex'); r.spoken()
    r.vision.register_result(False, -1)
    assert r.e.procedure.state == 'registering_customer'
    assert 'try again' in r.say.call_args.args[0]
    r.spoken()
    assert r.vision.registered == ('Alex', 3)


def test_missing_photo_fails_explicitly():
    r = Run()
    r.vision.arrive(3); r.map.finish()
    r.reply('Alex'); r.spoken(); r.vision.register_result()
    r.now += 31; r.e.update()
    r.finished.assert_called_once_with('failed')
    assert r.nav.goals == []


def test_manual_wait_does_not_guess_or_end_after_three_reminders():
    r = Run(); r.register(); r.order(); r.spoken()
    for _ in range(5):
        r.now += 15; r.e.update(); r.spoken()
    r.finished.assert_not_called()
    assert r.e.procedure.customer['collected'] == []
    assert r.nav.goals == ['bar']
    r.e.answer_received('yes Rosie')
    assert r.e.manual_loaded


def test_stop_assisted_does_not_call_manipulation_or_replay_old_navigation():
    r = Run(); r.register(); r.order(); r.reply('yes'); r.spoken()
    assert r.e.request_cancel()
    assert r.nav.cancels == 1
    r.finished.assert_not_called()
    r.nav.finish(False)
    r.finished.assert_called_once_with('cancelled')
    assert r.e.procedure.state == 'cancelled'
    assert r.tray.cancels == 0
    assert r.manipulation.mock_calls == []


def test_failed_return_to_bar_is_not_reported_as_complete():
    r = Run(); r.register(); r.order(); r.reply('yes'); r.spoken(); r.nav.finish()
    r.reply('yes'); r.spoken(); r.nav.finish(False)
    r.finished.assert_called_once_with('failed')
    assert r.vision.requests == 1


def test_stop_during_registration_waits_for_result():
    r = Run(); r.vision.arrive(3); r.map.finish(); r.reply('Alex'); r.spoken()
    r.e.request_cancel()
    assert r.vision.cancels == 1
    r.finished.assert_not_called()
    r.vision.register_result(False, -1)
    r.finished.assert_called_once_with('cancelled')


def test_duplicate_yes_does_not_confirm_next_handover():
    r = Run(); r.register(); r.order(); r.reply('yes')
    assert not r.e.answer_received('yes')
    assert r.e.procedure.delivered_count == 0
    assert r.e.procedure.state == 'ready_to_return_customer'


def test_manual_wait_respects_total_task_deadline():
    r = Run(); r.register(); r.order(); r.spoken()
    r.now += 901
    r.e.update()
    assert not r.e.active
    r.finished.assert_called_once_with('failed')
    assert r.e.procedure.delivered_count == 0
    assert not r.e.answer_received('Yes, Rosie')
    assert not r.manipulation.mock_calls


def test_stop_assisted_voice_preserves_action_result_barrier():
    # Exercise the node's named stop path as well as executor cancellation.
    import test_interaction_procedure_activation as harness_module
    harness = harness_module.TestProcedureNode()
    harness.setUp()
    try:
        n = harness.node
        assert n.start_procedure('restaurant_assisted')[0]
        harness.vision.is_active.return_value = True
        harness.vision.cancel_current.return_value = True
        n.handle_text(Box(data='stop restaurant assisted'))
        assert n.procedures.stop_pending
        assert n.restaurant_executor.cancel_requested
        assert n.procedures.active == 'restaurant_assisted'
        harness.vision.is_active.return_value = False
        n.restaurant_executor._approach_finished(False, -1)
        assert n.procedures.active is None
        harness.manip.send_pick_request.assert_not_called()
    finally:
        harness.doCleanups()
