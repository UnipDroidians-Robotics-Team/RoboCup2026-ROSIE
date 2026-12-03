"""Rulebook transitions and ASR aliases, without DDS or robot movement."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest

from rosie_interaction.navigation_follow_executor import NavigationFollowExecutor
from rosie_interaction.personal_recognition_executor import PersonalRecognitionExecutor
from rosie_interaction.object_manipulation_executor import ObjectManipulationExecutor
from rosie_interaction.vision_objects import VisionObjects
from rosie_interaction.verbal_session import VerbalSession
from rosie_interaction.task_control import TaskController
import test_interaction_stt_reporting as stt_harness
import test_interaction_stage17_spin as transport


class DelayedAction:
    def __init__(self):
        self.busy = False
        self.cancel_calls = 0
        self.calls = []

    def send_request(self, *args, on_finished=None, **kwargs):
        self.busy = True
        self.callback = on_finished
        self.calls.append((args, kwargs))
        return True

    def finish(self, ok):
        self.busy = False
        self.callback(ok)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return True


@pytest.fixture
def door_flow():
    nav, door, done = DelayedAction(), DelayedAction(), Mock()
    flow = NavigationFollowExecutor(nav, Mock(), done, door=door, wait_for_door=True)
    assert flow.start('entrance', 'hall', 'exit')
    return flow, nav, door, done


def test_navigation_waits_for_terminal_door_open(door_flow):
    flow, nav, door, done = door_flow
    assert flow.procedure.state == 'waiting_for_door'
    assert not nav.calls
    assert TaskController(navigation=nav, door=door).is_busy()
    door.finish(True)
    assert nav.calls[0][0] == ('entrance',)
    assert flow.procedure.state == 'entering_arena'
    done.assert_not_called()


def test_door_failure_never_enters(door_flow):
    flow, nav, door, done = door_flow
    door.finish(False)
    assert not nav.calls
    done.assert_called_once_with('failed')


def test_cancel_door_wait_holds_until_terminal_result(door_flow):
    flow, nav, door, done = door_flow
    assert flow.request_cancel()
    assert door.cancel_calls == 1
    assert flow.active
    done.assert_not_called()
    door.finish(True)
    assert not nav.calls
    done.assert_called_once_with('cancelled')


def test_missing_door_action_does_not_fall_back_to_assumed_open():
    nav = DelayedAction()
    flow = NavigationFollowExecutor(nav, Mock(), Mock(), wait_for_door=True)
    assert not flow.start('entrance', 'hall', 'exit')
    assert not nav.calls


@pytest.fixture
def crowd_flow():
    from rosie_interaction.vision_persons import VisionPersons
    approach, done = DelayedAction(), Mock()
    people = VisionPersons(clock=lambda: 100)
    vision = NS(is_active=lambda: False, send_count_people_request=Mock(return_value=True))
    flow = PersonalRecognitionExecutor(vision, Mock(), done, persons=people,
                                      approach=approach, clock=lambda: 100)
    flow.start()
    flow.procedure.operator_name = flow.registration_label = 'Alice'
    flow.procedure.person_id = 7
    people.receive(json.dumps([dict(person_id=7, name='Alice', identified=True, track_id=30)]))
    flow.procedure.state = 'turning'  # Registration/wait/spin tested separately.
    assert flow.turn_finished(True)
    return flow, approach, done, people


def recognize_and_count(crowd_flow):
    flow, approach, done, people = crowd_flow
    assert flow.speech_finished(flow.pending_announcement)
    flow.vision.send_count_people_request.call_args.kwargs['on_finished'](True, 3)
    assert flow.procedure.state == 'ready_to_identify'
    assert flow.speech_finished(flow.pending_announcement)
    flow.update()  # The pre-turn frame cannot identify the operator.
    assert flow.procedure.state == 'identifying'
    people.receive(json.dumps([dict(person_id=7, name='Alice', identified=True, track_id=31)]))
    flow.update()
    assert flow.procedure.state == 'announcing_recognition'
    assert not approach.calls
    return flow.recognition_announcement


def test_personal_recognizes_fresh_frame_then_announces_before_target_approach(crowd_flow):
    flow, approach, done, _ = crowd_flow
    assert flow.procedure.state == 'ready_to_count'
    flow.update()  # No counting before the announcement has finished.
    flow.vision.send_count_people_request.assert_not_called()
    assert not approach.calls
    announcement = recognize_and_count(crowd_flow)
    speeches = [call.args[0] for call in flow.say.call_args_list]
    count_index = next(i for i, text in enumerate(speeches) if '3 people' in text)
    assert count_index < speeches.index(announcement)
    flow.say.assert_called_with(announcement)
    assert not flow.speech_finished("Some other sentence")
    assert not approach.calls
    assert flow.speech_finished(announcement)
    assert flow.procedure.state == 'approaching_operator'
    assert approach.calls[0][1]['name'] == 'Alice'
    assert approach.calls[0][1]['track_id'] == -1  # Never pass person_id as track_id.
    assert approach.calls[0][1]['distance'] == 1.0
    assert not flow.speech_finished(announcement)  # No duplicate goal.
    approach.finish(True)
    assert flow.procedure.state == 'awaiting_evidence'
    done.assert_not_called()


def test_approach_failure_never_completes(crowd_flow):
    flow, approach, done, _ = crowd_flow
    flow.speech_finished(recognize_and_count(crowd_flow))
    approach.finish(False)
    done.assert_called_once_with('failed')
    assert flow.procedure.state == 'failed'


def test_cancel_approach_preserves_lock(crowd_flow):
    flow, approach, done, _ = crowd_flow
    flow.speech_finished(recognize_and_count(crowd_flow))
    assert flow.request_cancel()
    assert approach.cancel_calls == 1 and flow.active
    done.assert_not_called()
    approach.finish(True)
    done.assert_called_once_with('cancelled')


def test_evidence_before_approach_cannot_complete_trial(crowd_flow):
    flow, approach, done, _ = crowd_flow
    announcement = recognize_and_count(crowd_flow)
    assert flow.evidence_received(NS(
        kind='person', annotated=True, label='Personal Recognition: crowd',
        evidence_id='frame', names=['Alice', '', ''], classes=['person']*3,
        ids=['31', '32', '33']))
    done.assert_not_called()
    flow.speech_finished(announcement)
    done.assert_not_called()
    approach.finish(True)
    done.assert_called_once_with('completed')


@pytest.mark.parametrize('cancel', [True, False])
def test_cancel_or_timeout_during_announcement_prevents_approach(crowd_flow, cancel):
    flow, approach, done, _ = crowd_flow
    announcement = recognize_and_count(crowd_flow)
    if cancel:
        assert flow.request_cancel()
    else:
        flow.procedure.started_at -= 301
    assert not flow.speech_finished(announcement)
    assert not approach.calls
    done.assert_called_once_with('cancelled' if cancel else 'failed')


def test_missing_registered_name_cannot_approach_by_id(crowd_flow):
    flow, approach, _, people = crowd_flow
    flow.procedure.operator_name = ''
    flow.registration_label = 'Operator'
    assert flow.speech_finished(flow.pending_announcement)
    flow.vision.send_count_people_request.call_args.kwargs['on_finished'](True, 3)
    assert flow.speech_finished(flow.pending_announcement)
    people.receive(json.dumps([dict(person_id=7, name='Alice', identified=True)]))
    flow.update()
    assert flow.procedure.state == 'identifying'
    assert not approach.calls


@pytest.fixture
def stt():
    h = stt_harness.TestSTTReporting()
    h.setUp()
    try:
        yield h.node
    finally:
        h.doCleanups()


@pytest.mark.parametrize('alias', ['Rules', 'Rosen', 'Rosey', 'Rossie', 'Rozzy',
                                   'Rosi', 'Rozi', 'Rozie', 'Rossi', 'Rosé', 'Rose\u0301', 'Ruth', 'Bruce'])
@pytest.mark.parametrize('verbal', [False, True])
def test_extra_aliases_work_in_general_and_verbal_modes(stt, alias, verbal):
    cmd = stt.text_publisher.publish
    phrase = f'{alias}, what is the capital of Brazil?'
    stt.handle_verbal_active(NS(data='true' if verbal else 'false'))
    stt.handle_transcription(phrase)
    cmd.assert_called_once()
    assert cmd.call_args.args[0].data == 'what is the capital of Brazil?'
    assert stt.transcript_publisher.publish.call_args.args[0].data == phrase


@pytest.mark.parametrize('phrase', ['Rules.', 'Rosen!', 'Someone said Rules, who are you?',
                                   'Ruleset, who are you?', 'Roséwine, who are you?', 'The rose is red.', '[BLANK_AUDIO]'])
def test_alias_does_not_bypass_addressing_and_nonempty_command(stt, phrase):
    stt.handle_verbal_active(NS(data='true'))
    stt.handle_transcription(phrase)
    stt.text_publisher.publish.assert_not_called()
    stt.wake_only_publisher.publish.assert_not_called()
    stt.transcript_publisher.publish.assert_called_once()  # Preserve rejected ASR evidence.


def test_queue_and_whisper_time_consume_response_budget():
    now = [100.0]
    trial = VerbalSession(clock=lambda: now[0])
    trial.start()
    def answer(_):
        now[0] += 2
        return 'Answer'
    item = trial.receive('Question', answer, speech_end=91)
    assert item['generation_seconds'] == 2
    assert item['status'] == 'timeout' and item['answer'] == ''


@pytest.fixture
def object_flow():
    now = [100.0]
    objects = VisionObjects(clock=lambda: now[0])
    nav, vision, done = DelayedAction(), Mock(), Mock()
    vision.send_count_object_request.return_value = True
    flow = ObjectManipulationExecutor(nav, Mock(), done, vision=vision,
                                      objects=objects, clock=lambda: now[0])
    flow.start('collection')
    nav.finish(True)
    frame = {'frame_id': 'camera', 'count': 2, 'width': 100, 'height': 100,
             'objects': [dict(object_id=str(i), name='bottle', category='drink', track_id=i,
                              class_name='bottle', confidence=.9,
                              bbox=dict(x1=1, y1=1, x2=90, y2=90)) for i in (1, 2)]}
    objects.receive(json.dumps(frame))
    flow.update()
    return flow, vision, done


def photo(identifier, evidence_id=None, name='bottle'):
    return NS(kind='object', annotated=True, label=f'{name}-01',
              evidence_id=evidence_id or 'photo-' + identifier,
              names=[name], classes=[name], ids=[identifier])


def test_updated_vision_crops_close_scan_only_after_all_saved(object_flow):
    flow, vision, done = object_flow
    assert vision.send_count_object_request.call_args.args == ('bottle',)
    # Images and service result can arrive in either order.
    assert flow.evidence_received(photo('1'))
    flow.update()
    assert flow.procedure.state == 'scanning'
    vision.send_count_object_request.call_args.kwargs['on_finished'](True, 2)
    flow.update()
    assert flow.procedure.state == 'scanning'
    assert flow.evidence_received(photo('2'))
    flow.update()
    assert flow.procedure.state == 'ready_to_transfer'
    assert set(flow.procedure.objects) == {'1', '2'}
    assert len(flow.procedure.evidence) == 2
    done.assert_not_called()


def test_unrelated_or_duplicate_crop_does_not_cover_missing_objects(object_flow):
    flow, vision, _ = object_flow
    assert not flow.evidence_received(photo('99'))
    assert not flow.evidence_received(photo('1', name='cup'))
    assert flow.evidence_received(photo('1'))
    assert not flow.evidence_received(photo('1'))
    vision.send_count_object_request.call_args.kwargs['on_finished'](True, 2)
    flow.update()
    assert flow.procedure.state == 'scanning'


def test_capture_failure_never_authorizes_transfer(object_flow):
    flow, vision, done = object_flow
    vision.send_count_object_request.call_args.kwargs['on_finished'](False, -1)
    flow.update()
    done.assert_called_once_with('failed')


@pytest.mark.parametrize('status,success,code,expected', [
    (4, True, 'OPEN', True), (4, True, 'TIMEOUT', False),
    (4, False, 'OPEN', False), (6, True, 'OPEN', False), (5, True, 'OPEN', False)])
def test_real_door_schema_and_terminal_contract(status, success, code, expected):
    # Real generated action + CDR serialization; fake transport only.
    from rosie_vision_interfaces.action import WaitForDoorOpen
    from rclpy.serialization import serialize_message, deserialize_message
    client = Mock()
    pending = transport.Future()
    client.send_goal_async.return_value = pending
    path = Path(__file__).parents[1] / 'rosie_interaction' / 'door_request.py'
    spec = importlib.util.spec_from_file_location('test_door_local', path)
    module = importlib.util.module_from_spec(spec)
    with patch('rclpy.action.ActionClient', return_value=client):
        spec.loader.exec_module(module)
        door = module.DoorRequester(NS(get_logger=lambda: Mock()))
    done = Mock()
    assert door.send_request(on_finished=done)
    goal = client.send_goal_async.call_args.args[0]
    restored = deserialize_message(serialize_message(goal), WaitForDoorOpen.Goal)
    assert restored.require_closed and restored.timeout_seconds == 60.0
    door._feedback(NS(feedback=NS(state='OPEN')))
    done.assert_not_called()
    handle = transport.GoalHandle()
    pending.finish(handle)
    handle.result_future.finish(NS(status=status, result=WaitForDoorOpen.Result(success=success, code=code)))
    done.assert_called_once_with(expected)
    assert not door.is_active()


def test_cancel_during_capture_waits_for_service_reply(object_flow):
    flow, vision, done = object_flow
    callback = vision.send_count_object_request.call_args.kwargs['on_finished']
    assert flow.request_cancel()
    assert flow.active and flow.procedure.state == 'cancelling'
    done.assert_not_called()
    callback(True, 2)
    done.assert_called_once_with('cancelled')
    assert not flow.active


def test_timeout_during_capture_waits_for_service_reply(object_flow):
    flow, vision, done = object_flow
    callback = vision.send_count_object_request.call_args.kwargs['on_finished']
    flow.procedure.started_at -= 301
    flow.update()
    assert flow.active and flow.procedure.state == 'failed'
    done.assert_not_called()
    callback(True, 2)
    done.assert_called_once_with('failed')


def test_late_spin_success_cannot_start_new_motion():
    nav, done = DelayedAction(), Mock()
    flow = PersonalRecognitionExecutor(NS(is_active=lambda: False), Mock(), done,
                                      approach=nav, clock=lambda: 100)
    flow.start()
    flow.procedure.state = 'turning'
    flow.procedure.started_at -= 301
    assert not flow.turn_finished(True)
    assert not nav.calls
    done.assert_called_once_with('failed')


def test_scene_count_change_requires_new_trial_not_incomplete_evidence(object_flow):
    flow, vision, done = object_flow
    vision.send_count_object_request.call_args.kwargs['on_finished'](True, 1)
    flow.update()
    done.assert_called_once_with('failed')


def test_node_accepts_stop_during_noncancellable_object_capture():
    import test_interaction_object_execution_stage1 as harness_module
    h = harness_module.TestObjectNode()
    h.setUp()
    try:
        node = h.node
        assert node.start_procedure('object_manipulation')[0]
        h.finish_stage_speech()
        h.nav.send_request.call_args.kwargs['on_finished'](True)
        exe = node.object_manipulation_executor
        exe.scan_pending = True
        h.vision.count_pending = True
        h.vision.is_active.return_value = True
        h.vision.cancel_current.return_value = False
        assert node.stop_procedure()[0]
        assert exe.active and node.procedures.stop_pending
        assert node.procedures.active == 'object_manipulation'
        h.vision.is_active.return_value = False
        h.vision.count_pending = False
        exe._scan_count_finished(True, 2)
        assert not exe.active and node.procedures.active is None
    finally:
        h.doCleanups()


def test_navigation_starts_without_door_by_default():
    nav, door = DelayedAction(), DelayedAction()
    flow = NavigationFollowExecutor(nav, Mock(), Mock(), door=door)
    assert flow.start('entrance', 'hall', 'exit')
    assert nav.calls[0][0] == ('entrance',)
    assert not door.calls
    assert flow.procedure.state == 'entering_arena'


def test_navigation_progress_requires_successful_arrival():
    nav, say = DelayedAction(), Mock()
    flow = NavigationFollowExecutor(nav, say, Mock())
    assert flow.start('entrance', 'hall', 'exit')
    say.assert_not_called()
    nav.finish(False)
    assert not any('reached waypoint one' in call.args[0] for call in say.call_args_list)


@pytest.mark.parametrize('name,title', [
    ('navigation_follow', 'Navigation and Follow Me'),
    ('personal_recognition', 'Personal Recognition'),
    ('object_manipulation', 'Object Recognition and Manipulation'),
    ('restaurant', 'Restaurant'),
])
def test_stopped_announcement_waits_for_terminal_idle_and_occurs_once(name, title):
    import test_interaction_procedure_activation as harness_module
    h = harness_module.TestProcedureNode()
    h.setUp()
    try:
        node = h.node
        node.say = Mock()
        node.procedures.active = name
        node.procedures.stop_pending = True
        node.task_controller.is_busy = Mock(return_value=True)
        node._close_procedure_selection(name)
        node.say.assert_not_called()
        assert node.procedures.active == name
        node.task_controller.is_busy.return_value = False
        node._close_procedure_selection(name)
        node.say.assert_called_once_with(f'{title} has ended.')
        assert node.procedures.active is None
        node._close_procedure_selection(name)
        node.say.assert_called_once()
    finally:
        h.doCleanups()
