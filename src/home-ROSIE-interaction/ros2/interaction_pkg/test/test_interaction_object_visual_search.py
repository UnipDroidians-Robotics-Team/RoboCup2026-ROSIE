"""Offline visual search, catalogue constraints and physical-stop handoff tests."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS, ModuleType
from unittest.mock import Mock, patch
import pytest

from rosie_interaction.object_catalog import ObjectCatalog, CatalogObjects
from rosie_interaction.object_search import WorldObjects, ObjectSearch
from rosie_interaction.object_recognition_executor import ObjectRecognitionExecutor
from rosie_interaction.vision_objects import VisionObjects
from rosie_interaction.task_control import TaskController
from test_interaction_restaurant_search import Motion
from test_interaction_stage17_spin import GoalHandle
import test_interaction_stage17_spin as spin_harness

CATALOG = Path(__file__).parents[1] / 'config/object_recognition_catalog.yaml'


def catalog():
    return ObjectCatalog.load(CATALOG)


def stamp(now):
    return NS(sec=int(now), nanosec=round(now % 1 * 1e9))


def world_frame(now, objects=(), session='session', valid=True):
    return NS(header=NS(stamp=stamp(now), frame_id='odom'), session_id=session,
              observation_valid=valid, objects=list(objects))


def obj(now, identifier='world:cup', label='cup', **changes):
    fields = dict(id=identifier, class_name=label, visible=True, confidence=.9,
                  radius=.1, position=NS(x=1., y=2., z=.8), last_seen=stamp(now))
    fields.update(changes)
    return NS(**fields)


class Run:
    def __init__(self):
        self.now = 1000.
        self.turn, self.approach = Motion(), Motion()
        self.world = WorldObjects(catalog(), clock=lambda: self.now, ros_clock=lambda: self.now)
        self.search = ObjectSearch(self.turn, self.approach, self.world, clock=lambda: self.now)
        self.done = Mock()
        assert self.search.start(self.done)

    def feed(self, objects=(), delta=0, **changes):
        self.now += delta
        self.world.receive(world_frame(self.now, objects, **changes))
        self.search.update()

    def target(self):
        for delta in (.1, .5, .5):
            self.now += delta
            self.feed([obj(self.now)])


def test_provisional_catalogue_is_explicit_and_rulebook_limited():
    c = catalog()
    assert c.status == 'provisional'
    assert c.lookup('plate') == {'name': 'dish', 'category': 'Tableware'}
    assert c.lookup('fork')['category'] == 'Cutlery'
    for label in ('bottle', 'person', 'chair', 'apple', 'unknown', ''):
        assert c.lookup(label) is None
    with pytest.raises(ValueError):
        ObjectCatalog({'status': 'official', 'source': 'TC', 'objects': [
            {'name': 'chair', 'category': 'Furniture', 'detector_classes': ['chair']}]})


def test_catalog_filters_extras_and_waits_on_ambiguous_duplicates():
    source = NS(frame_number=1)
    def item(key, x, label='cup', track=0):
        return dict(object_id=key, class_name=label, confidence=.9, track_id=track,
                    bbox=dict(x1=x, y1=0, x2=x+20, y2=20))
    scene = [item('a', 0), item('b', 40), item('chair', 80, 'chair')]
    source.current_objects = lambda: scene
    filtered = CatalogObjects(source, catalog())
    assert [o['object_id'] for o in filtered.current_objects()] == ['a', 'b']
    scene.append(item('duplicate_box', 0))
    assert filtered.current_objects() is None
    scene[:] = [item('a', 0), item('a', 40)]
    assert filtered.current_objects() is None
    scene[:] = [item('a', 0, track=3), item('b', 40, track=3)]
    assert filtered.current_objects() is None


def test_scan_waits_for_terminal_stop_and_approaches_world_id():
    r = Run(); r.feed()
    assert r.turn.is_active()
    r.target()
    assert r.turn.cancels == 1 and not r.approach.calls
    r.search.update()
    assert not r.approach.calls  # cancel acknowledgement is insufficient
    r.turn.finish('cancelled')
    assert r.approach.calls[0][0] == ('world:cup',)
    r.approach.finish(True)
    r.done.assert_called_once_with(True)


def test_already_visible_target_does_not_require_rotation_or_waypoint():
    r = Run(); r.target()
    assert not r.turn.calls
    assert r.approach.is_active()


@pytest.mark.parametrize('changes', [dict(visible=False), dict(confidence=.2),
    dict(radius=float('nan')), dict(position=NS(x=float('inf'), y=0, z=0)),
    dict(last_seen=stamp(900))])
def test_invalid_or_remembered_targets_never_approach(changes):
    r = Run()
    for delta in (0, .5, .5):
        r.now += delta
        r.feed([obj(r.now, **changes)])
    assert not r.approach.calls


def test_unlisted_class_never_selected():
    r = Run()
    for _ in range(4):
        r.now += .5
        r.feed([obj(r.now, label='bottle')])
    assert not r.approach.calls


def test_heartbeats_do_not_count_as_new_detections():
    r = Run()
    fixed = obj(r.now)
    for delta in (0, .5, .5):
        r.feed([fixed], delta)
    assert not r.approach.calls


def test_camera_loss_cancels_scan_and_keeps_lock_until_stopped():
    r = Run(); r.feed(); r.now += 2; r.search.update()
    assert r.turn.cancels == 1 and r.search.active
    r.done.assert_not_called()
    r.turn.finish('cancelled')
    r.done.assert_called_once_with(False)
    assert not r.approach.calls


def test_lost_target_during_spin_cancellation_never_approaches():
    r = Run(); r.feed(); r.target(); r.feed(delta=.1)
    r.turn.finish('cancelled')
    r.done.assert_called_once_with(False)
    assert not r.approach.calls


def test_changed_session_aborts_search():
    r = Run(); r.feed(); r.feed([obj(r.now)], session='new')
    assert r.turn.cancels == 1
    r.turn.finish('cancelled')
    assert not r.approach.calls


@pytest.mark.parametrize('phase', ['waiting', 'scanning', 'approaching'])
def test_cancel_never_leaks_a_new_goal(phase):
    r = Run()
    if phase == 'scanning':
        r.feed()
    elif phase == 'approaching':
        r.target()
    r.search.cancel()
    if phase != 'waiting':
        r.done.assert_not_called()
        (r.turn if phase == 'scanning' else r.approach).finish('cancelled' if phase == 'scanning' else True)
    r.done.assert_called_once_with(False)
    r.search.update()


def test_executor_visual_start_waits_for_speech_and_cancels_on_total_timeout():
    r = Run(); r.search.active = False
    navigation = Mock()
    e = ObjectRecognitionExecutor(navigation, Mock(), Mock(), search=r.search,
                                  catalog=catalog(), objects=VisionObjects(), clock=lambda: r.now)
    assert e.start()
    e.update()
    assert not r.search.active
    e.speech_finished(e.start_notice); e.update()
    r.feed(); assert r.turn.is_active()
    r.now += 301; e.update()
    assert e.active and r.turn.cancels == 1
    r.turn.finish('cancelled')
    assert not e.active
    navigation.send_request.assert_not_called()


def test_task_controller_guards_new_motion_clients():
    motion = Motion(); motion.active = True
    for name in ('object_scan', 'object_approach'):
        ctl = TaskController(**{name: motion})
        assert ctl.is_busy() and ctl.active_task() == name
        assert ctl.cancel_current()


@pytest.fixture
def requester():
    h = spin_harness.TestSpinRequester(methodName='test_result_only_completes_after_success')
    h.setUp()
    action = ModuleType('rosie_map_interfaces.action')
    class NavigateToObject:
        class Goal:
            OBJECT_ID = 0
    action.NavigateToObject = NavigateToObject
    std = ModuleType('std_msgs.msg'); std.String = NS
    try:
        with patch.dict('sys.modules', {'rosie_map_interfaces.action': action,
                                      'std_msgs.msg': std,
                                      'rosie_interaction.spin_request': NS(SpinRequester=type(h.turn))}):
            path = Path(__file__).parents[1] / 'rosie_interaction/object_approach_request.py'
            spec = importlib.util.spec_from_file_location('rosie_interaction._approach_test', path)
            module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            node = NS(get_logger=lambda: h.logger, create_subscription=Mock(), destroy_subscription=Mock())
            client = module.ObjectApproachRequester(node)
            yield h, client
    finally:
        h.doCleanups()


def test_approach_terminal_waits_for_new_idle_status(requester):
    h, client = requester
    assert client.send_request('world:cup', on_finished=h.done)
    goal = h.client.send_goal_async.call_args.args[0]
    assert goal.object_id == 'world:cup' and goal.face_object and goal.clearance == .5
    handle = GoalHandle(); h.goal_future.finish(handle)
    client.node.create_subscription.assert_not_called()
    handle.result_future.finish(NS(status=4, result=NS(success=True)))
    assert client.node.create_subscription.call_args.args[3] == 1
    callback = client.node.create_subscription.call_args.args[2]
    callback(NS(data='{"busy":true,"blocked":false}'))  # Humble supplies one argument
    h.done.assert_not_called()
    client._status(NS(data='{"busy":false,"blocked":false}'), client._generation - 1)
    client._status(NS(data='{"busy":false,"blocked":true}'), client._generation)
    assert client.is_active()
    client._status(NS(data='{"busy":false,"blocked":false}'), client._generation)
    h.done.assert_called_once_with(True)
    assert not client.is_active()


def test_abort_and_cancel_ack_do_not_unlock_unsafe_navigation(requester):
    h, client = requester
    client.send_request('world:cup', on_finished=h.done)
    handle = GoalHandle(); h.goal_future.finish(handle)
    client.cancel_current()
    handle.cancel_future.finish(NS(goals_canceling=[1]))
    assert client.is_active()
    handle.result_future.finish(NS(status=6, result=NS(success=False)))
    client._status(NS(data='{"busy":false,"blocked":true}'), client._generation)
    assert client.is_active()
    h.done.assert_not_called()


def test_unknown_acceptance_and_result_keep_lock(requester):
    h, client = requester
    client.send_request('world:cup', on_finished=h.done)
    h.goal_future.finish(error=OSError('lost connection'))
    assert client.is_active()
    h.done.assert_not_called()


def test_permitted_scene_announces_each_instance_once_with_catalogue_labels():
    from test_interaction_object_recognition_only import observations, evidence, Vision
    r = Run(); r.search.active = False
    source = VisionObjects(clock=lambda: r.now)
    vision, say, done, nav = Vision(), Mock(), Mock(), Mock()
    e = ObjectRecognitionExecutor(nav, say, done, vision=vision, objects=source,
                                  catalog=catalog(), search=r.search, clock=lambda: r.now)
    assert e.start()
    e.speech_finished(e.start_notice); e.update()
    r.target(); r.approach.finish(True)
    e.update(); e.speech_finished(e.expected_speech)
    frame = observations(3)
    for i, item in enumerate(frame['objects']):
        item.update(name='cup' if i < 2 else 'chair', class_name='cup' if i < 2 else 'chair')
    source.receive(json.dumps(frame)); e.update()
    assert vision.calls == ['cup'] and len(e.scan_objects) == 2
    vision.finish(count=2)
    assert e.evidence_received(evidence(names=['cup', 'cup'], classes=['cup', 'cup']))
    e.update()
    for i in range(2):
        line = f'Object {i+1}. Name: cup. Class: Tableware.'
        assert e.expected_speech == line
        # Changing tracker IDs while speaking cannot add new announcements.
        frame['objects'][0]['object_id'] = 'new-track'
        source.receive(json.dumps(frame))
        e.update(); assert say.call_args.args[0] == line
        assert e.speech_finished(line)
        assert not e.speech_finished(line)
        e.update()
    assert len(e.procedure.announced_objects) == 2
    assert 'I identified 2 objects' in e.expected_speech
    e.speech_finished(e.expected_speech)
    done.assert_called_once_with('completed')
    nav.send_request.assert_not_called()
    assert e.procedure.delivered == 0
    assert e.procedure.catalog_status == 'provisional'


def test_world_replayed_and_stale_timestamps_are_not_fresh_evidence():
    r = Run(); r.feed()
    r.now += .2
    assert not r.world.receive(world_frame(1000, [obj(1000)]))
    assert r.world.current() == []
    r.now += 2
    assert r.world.current() is None
    assert not r.world.receive(world_frame(r.now, [obj(r.now)], valid=False))


def test_missing_catalogue_never_starts_visual_search():
    r = Run(); r.search.active = False
    e = ObjectRecognitionExecutor(Mock(), Mock(), Mock(), search=r.search)
    assert not e.start()
    assert not r.search.active


def test_object_scan_launch_has_own_collision_checked_server_and_limit():
    import runpy
    launch = ModuleType('launch'); launch.LaunchDescription = lambda actions: actions
    actions = ModuleType('launch_ros.actions'); actions.Node = lambda **kwargs: kwargs
    with patch.dict('sys.modules', {'launch': launch, 'launch_ros.actions': actions}):
        desc = runpy.run_path(str(Path(__file__).parents[1] / 'launch/object_scan.launch.py'))
        nodes = desc['generate_launch_description']()
    behavior = nodes[0]
    assert behavior['package'] == 'nav2_behaviors'
    assert behavior['parameters'][0]['max_rotational_vel'] == .5
    assert behavior['parameters'][0]['behavior_plugins'] == ['object_scan']
    assert ('object_scan', '/rosie/interaction/object_scan') in behavior['remappings']
