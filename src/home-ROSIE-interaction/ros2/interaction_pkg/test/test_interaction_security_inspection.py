"""Inspection entry/exit gates with fake Actions; no robot motion."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from rosie_interaction.security_inspection_executor import SecurityInspectionExecutor, exit_authorized
from rosie_interaction.procedure_activation import parse_procedure_command
import test_interaction_procedure_activation as harness_module


class Navigation:
    def __init__(self):
        self.busy = False
        self.calls = []
        self.cancels = 0

    def is_active(self):
        return self.busy

    def send_request(self, target, on_finished, announce):
        assert not self.busy
        assert announce is False
        self.busy = True
        self.callback = on_finished
        self.calls.append(target)
        return True

    def finish(self, success=True):
        self.busy = False
        self.callback(success)

    def cancel_current(self):
        self.cancels += 1
        return True  # Cancellation ACK is not a terminal result.


class Door(Navigation):
    def send_request(self, timeout_seconds, on_finished):
        assert timeout_seconds == 0.0
        self.busy = True
        self.callback = on_finished
        self.calls.append('wait_door')
        return True


@pytest.fixture
def case():
    nav, door, say, done = Navigation(), Door(), Mock(), Mock()
    now = [0.0]
    flow = SecurityInspectionExecutor(nav, say, done, door=door, clock=lambda: now[0])
    return NS(flow=flow, nav=nav, door=door, say=say, done=done, now=now)


def speech(case):
    assert case.flow.speech_finished(case.flow.pending_speech)


def begin_navigation(case):
    assert case.flow.start()
    speech(case)
    assert not case.nav.calls
    case.door.finish()


def reach_secure(case):
    begin_navigation(case)
    case.nav.finish()
    speech(case)
    case.nav.finish()
    speech(case)


@pytest.mark.parametrize('text,expected', [
    ('exit the arena', True), ('Rosie, exit the arena!', True),
    ('yes', False), ('go ahead', False), ('not yet', False),
    ("don't exit the arena", False), ('exit the arena later', False),
    ('I said exit the arena yesterday', False), ('exit', False), (None, False),
])
def test_only_agreed_exit_command(text, expected):
    assert exit_authorized(text) is expected


def test_full_route_door_only_at_start_exit_only_after_referee(case):
    assert case.flow.start()
    assert not case.flow.answer('exit the arena')
    assert not case.nav.calls
    speech(case)
    assert case.door.calls == ['wait_door']
    assert not case.flow.answer('yes')
    case.door.finish()
    assert case.nav.calls == ['Entrance']
    assert case.flow.procedure.door_open_confirmed
    assert not case.flow.procedure.entrance_reached
    case.nav.finish()
    assert "I've entered the arena" in case.flow.pending_speech
    speech(case)
    assert case.nav.calls == ['Entrance', 'Secure']
    case.nav.finish()
    assert 'ready for inspection' in case.flow.pending_speech
    assert not case.flow.answer('exit the arena')  # Wait for announcement to finish.
    speech(case)
    case.done.assert_not_called()
    assert not case.flow.answer('yes')
    assert case.flow.answer('Rosie, exit the arena')
    assert case.nav.calls == ['Entrance', 'Secure']
    speech(case)
    assert case.nav.calls == ['Entrance', 'Secure', 'Exit']
    assert case.door.calls == ['wait_door']
    case.nav.finish()
    assert 'route is complete' in case.flow.pending_speech
    case.done.assert_not_called()
    speech(case)
    case.done.assert_called_once_with('completed')
    assert case.flow.procedure.exit_reached
    assert case.flow.procedure.committee_approval == 'not_assessed'


@pytest.mark.parametrize('leg', ['entrance', 'secure', 'exit'])
def test_navigation_failure_never_announces_completion(case, leg):
    begin_navigation(case)
    if leg != 'entrance':
        case.nav.finish()
        speech(case)
    if leg == 'exit':
        case.nav.finish()
        speech(case)
        case.flow.answer('exit the arena')
        speech(case)
    case.nav.finish(False)
    case.done.assert_called_once_with('failed')
    assert not any('route is complete' in c.args[0] for c in case.say.call_args_list)


def test_door_failure_never_enters(case):
    case.flow.start()
    speech(case)
    case.door.finish(False)
    assert not case.nav.calls
    case.done.assert_called_once_with('failed')


def test_missing_door_interface_rejects_start(case):
    case.flow.door = None
    assert not case.flow.start()
    assert not case.nav.calls


@pytest.mark.parametrize('waiting_door', [True, False])
def test_cancel_retains_lock_until_terminal_and_ignores_late_result(case, waiting_door):
    case.flow.start()
    speech(case)
    if not waiting_door:
        case.door.finish()
    requester = case.door if waiting_door else case.nav
    old = requester.callback
    assert case.flow.request_cancel()
    assert case.flow.active and requester.cancels == 1
    case.done.assert_not_called()
    assert not case.flow.start()
    requester.finish(True)
    case.done.assert_called_once_with('cancelled')
    assert case.flow.start()
    old(True)
    assert not case.flow.procedure.door_open_confirmed


def test_preparation_wait_does_not_consume_test_time(case):
    case.flow.start()
    speech(case)
    case.now[0] = 500
    case.flow.update()
    case.done.assert_not_called()
    assert not case.nav.calls
    case.door.finish()
    assert case.flow.started == 500
    case.now[0] = 680
    case.flow.update()
    assert case.nav.cancels == 1 and case.flow.active
    case.nav.finish(False)
    case.done.assert_called_once_with('timeout')


def test_timeout_in_secure_never_authorizes_exit(case):
    reach_secure(case)
    case.now[0] = 180
    case.flow.update()
    case.done.assert_called_once_with('timeout')
    assert not case.flow.answer('exit the arena')
    assert case.nav.calls == ['Entrance', 'Secure']


def test_cancel_transport_error_keeps_lock(case):
    begin_navigation(case)
    case.nav.cancel_current = Mock(side_effect=RuntimeError('transport unavailable'))
    case.flow.request_cancel()
    assert case.flow.active
    case.done.assert_not_called()
    case.nav.finish(False)
    case.done.assert_called_once_with('cancelled')


@pytest.fixture
def node_case():
    harness = harness_module.TestProcedureNode()
    harness.setUp()
    try:
        node = harness.configured_node_for_announcements()
        nav, door = Navigation(), Door()
        node.security_inspection_executor.navigation = nav
        node.security_inspection_executor.door = door
        harness.nav.is_active.side_effect = nav.is_active
        yield NS(node=node, nav=nav, door=door, pipeline=harness.pipeline)
    finally:
        harness.doCleanups()


def test_node_routes_exit_command_without_qwen(node_case):
    node, nav, door = node_case.node, node_case.nav, node_case.door
    node.handle_text(NS(data='start safety inspection'))
    flow = node.security_inspection_executor
    node._speech_finished(NS(data=flow.pending_speech))
    node.handle_text(NS(data='exit the arena'))
    assert not nav.calls
    door.finish()
    nav.finish()
    node._speech_finished(NS(data=flow.pending_speech))
    nav.finish()
    node._speech_finished(NS(data=flow.pending_speech))
    node.handle_text(NS(data='exit the arena'))  # STT stripped the wake word.
    node._speech_finished(NS(data=flow.pending_speech))
    nav.finish()
    node._speech_finished(NS(data=flow.pending_speech))
    assert node.procedures.active is None
    assert nav.calls == ['Entrance', 'Secure', 'Exit']
    node_case.pipeline.processar_texto.assert_not_called()


def test_node_stop_during_door_wait_keeps_selection(node_case):
    node = node_case.node
    node.start_procedure('security_inspection')
    node._speech_finished(NS(data=node.security_inspection_executor.pending_speech))
    node.handle_text(NS(data='stop inspection'))
    assert node.procedures.stop_pending
    assert not node.start_procedure('verbal_interaction')[0]
    node_case.door.finish(True)
    assert node.procedures.active is None
    assert not node_case.nav.calls


@pytest.mark.parametrize('alias', ['safety inspection', 'security inspection', 'inspection', 'robot inspection'])
def test_voice_start_stop_aliases(alias):
    assert parse_procedure_command('Rosie, start ' + alias) == ('start', 'security_inspection')
    assert parse_procedure_command('Rosie, stop ' + alias) == ('stop', 'security_inspection')


@pytest.mark.parametrize('entry_node', ['start_gate', 'go_to_entrance'])
def test_rejects_competing_bringup_entry_controller(node_case, entry_node):
    node_case.node.get_node_names = lambda: [entry_node, 'door_ir_action']
    accepted, message = node_case.node.start_procedure('security_inspection')
    assert not accepted and 'start_gate disabled' in message
    assert node_case.node.procedures.active is None
    assert not node_case.nav.calls and not node_case.door.calls


def test_door_observer_alone_is_not_a_competing_controller(node_case):
    node_case.node.get_node_names = lambda: ['door_ir_action']
    assert node_case.node.start_procedure('security_inspection')[0]
