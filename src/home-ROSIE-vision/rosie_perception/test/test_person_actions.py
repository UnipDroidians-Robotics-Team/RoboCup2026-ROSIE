"""Task completion must reflect navigation/persistence, not request acceptance."""
import asyncio
from concurrent.futures import Future
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from rclpy.action import GoalResponse, CancelResponse
from rosie_vision_interfaces.action import ApproachPerson, ApproachRaisedHand, FollowPerson, RegisterPerson
from person_actions import ACTIONS, PersonActions
from register_person_action import RegistrationAction
from person import PersonSelection, RaisedHandTrigger
from test_raised_hand import controller, frame, person


def handle(request):
    goal = Mock()
    goal.request = request
    goal.is_cancel_requested = False
    return goal


class PersonActionTests(unittest.TestCase):
    def setUp(self):
        self.node, nav = controller()
        self.node.navigation = nav
        self.node.selection = PersonSelection()
        self.node.hand_trigger = RaisedHandTrigger()
        self.node.frame = frame(0., person())
        self.node.received = 0.
        self.node.position_timeout = 1.
        with patch('approach_raised_hand_action.ActionServer'), patch('follow_person_action.ActionServer'), \
                patch('approach_person_action.ActionServer'):
            self.actions = PersonActions(self.node)
        self.clock = patch('person_actions.time.monotonic', return_value=0.)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)

    def start(self, kind='approach', **kwargs):
        cls = ACTIONS[kind]
        self.goal = handle(cls.Goal(**kwargs))
        self.assertEqual(self.actions.goal(self.goal.request, kind), GoalResponse.ACCEPT)
        self.actions.accepted(self.goal, kind)
        return self.actions.session

    def selected(self):
        self.node.selection.select_raised_hand(7, self.node.frame)
        self.actions.distance = lambda now: 1.1

    def finish_result(self):
        self.actions.tick()
        self.assertTrue(self.actions.session['done'].done())
        return self.actions.session['done'].result()[0]

    def test_arrival_requires_nav2_success_not_proximity(self):
        s = self.start()
        self.selected()
        self.actions.tick()
        self.assertIsNone(s['ending'])
        self.node.navigation.last_goal_reached = True
        self.actions.tick()
        self.assertEqual(s['ending'][0], 'SUCCEEDED')
        self.assertEqual(self.node.selection.mode, 'stopped')
        self.assertFalse(self.node.hand_trigger.armed)
        self.assertEqual(self.finish_result(), 'SUCCEEDED')
        self.assertEqual(s['target_id'], 7)

    def test_arrival_at_nav2_goal_even_when_person_is_farther_than_one_meter(self):
        s = self.start()
        self.selected()
        self.node.navigation.last_goal_reached = True
        self.actions.distance = lambda now: 1.6
        self.actions.tick()
        self.assertEqual(s['ending'][0], 'SUCCEEDED')
        self.assertEqual(s['distance'], 1.6)

    def test_current_nav2_result_closes_immediately_without_new_person_measurement(self):
        s = self.start()
        self.selected()
        self.actions.distance = lambda now: None
        nav = self.node.navigation
        future = Future()
        future.set_result(SimpleNamespace(status=4))
        nav.finished(future, nav.epoch-1, nav.serial)
        self.assertIsNone(s['ending'], 'Old goal result must not complete new attendance')
        nav.finished(future, nav.epoch, nav.serial)
        self.assertEqual(s['ending'][0], 'SUCCEEDED')
        self.assertEqual(s['distance'], -1.)

    def test_follow_action_does_not_finish_at_arrival(self):
        s = self.start('follow', id=7)
        self.actions.distance = lambda now: 1.1
        self.node.navigation.last_goal_reached = True
        for t in (0., 1., 2.):
            self.now.return_value = t
            self.actions.tick()
        self.assertIsNone(s['ending'])

    def test_custom_distance_also_updates_near_alignment_threshold(self):
        self.start(distance=.6)
        self.assertEqual(self.node.navigation.filter.distance, .6)
        self.assertEqual(self.node.navigation.filter.near_distance, .6)
        self.assertEqual(self.node.navigation.filter.resume_distance, 1.)

    def test_cancel_waits_for_actual_nav2_result(self):
        s = self.start()
        self.selected()
        future = Future()
        self.node.navigation.action.send_goal_async.return_value = future
        from geometry_msgs.msg import PoseStamped
        self.node.navigation.send(PoseStamped(), (2., 0., 0.))
        self.assertEqual(self.actions.cancel(self.goal), CancelResponse.ACCEPT)
        self.goal.is_cancel_requested = True
        self.actions.tick()
        self.actions.tick()
        self.assertFalse(s['done'].done())
        h = Mock(accepted=True)
        result = Future()
        h.get_result_async.return_value = result
        future.set_result(h)
        h.cancel_goal_async.assert_called_once()
        self.actions.tick()
        self.assertFalse(s['done'].done())
        result.set_result(SimpleNamespace(status=5))
        self.assertEqual(self.finish_result(), 'CANCELED')

    def test_cancel_timeout_blocks_new_motion(self):
        s = self.start()
        self.node.navigation.pending = Future()
        self.actions.cancel(self.goal)
        self.actions.tick()
        self.now.return_value = 6.
        self.assertEqual(self.finish_result(), 'STOP_UNCONFIRMED')
        self.assertTrue(self.actions.stop_fault)
        self.assertEqual(self.actions.goal(ApproachRaisedHand.Goal(), 'approach'), GoalResponse.REJECT)

    def test_timeout_while_waiting_gesture(self):
        self.start(timeout_seconds=1.)
        self.now.return_value = 1.1
        self.actions.tick()
        self.assertEqual(self.finish_result(), 'TIMEOUT')

    def test_target_loss_and_navigation_failure(self):
        self.start(target_loss_timeout=.5)
        self.selected()
        self.actions.distance = lambda now: None
        self.actions.tick()
        self.now.return_value = .6
        self.actions.tick()
        self.assertEqual(self.finish_result(), 'TARGET_LOST')

    def test_failure_is_not_retried_forever(self):
        self.start()
        self.node.navigation.failed('unreachable')
        self.actions.tick()
        self.assertEqual(self.finish_result(), 'NAVIGATION_FAILED')

    def test_follow_loss_is_announced_once_and_keeps_searching_until_give_up(self):
        s = self.start('follow', id=7, target_loss_timeout=.5)
        nav = self.node.navigation
        self.assertFalse(nav.stop_on_target_loss, 'A short gap must not cancel Nav2')
        self.assertTrue(nav.continuous)
        self.actions.follow_give_up = 3.
        self.actions.distance = lambda now: None
        self.actions.tick()
        self.assertEqual(self.goal.publish_feedback.call_args.args[0].state, 'WAITING_TARGET')
        for t in (.6, 1., 2., 2.9):
            self.now.return_value = t
            self.actions.tick()
        events = [c.args[0].state for c in self.goal.publish_feedback.call_args_list]
        self.assertEqual(events.count('TARGET_LOST'), 1)
        event = next(c.args[0] for c in self.goal.publish_feedback.call_args_list
                     if c.args[0].state == 'TARGET_LOST')
        self.assertEqual((event.selected_id, event.distance), (7, -1.))
        self.assertIsNone(s['ending'], 'Losing the person asks for them, it does not stop following')
        self.now.return_value = 3.1
        self.actions.tick()
        self.assertEqual(self.finish_result(), 'TARGET_LOST')
        asyncio.run(self.actions.execute(self.goal))
        self.assertFalse(nav.continuous)

    def test_follow_recovery_starts_a_new_loss_episode(self):
        s = self.start('follow', id=7, target_loss_timeout=.5)
        self.actions.distance = lambda now: None
        self.actions.tick()
        self.now.return_value = .6
        self.actions.tick()
        self.now.return_value = 1.
        self.actions.distance = lambda now: 1.1
        self.actions.tick()
        self.assertEqual(self.goal.publish_feedback.call_args.args[0].state, 'FOLLOWING')
        # A gap shorter than target_loss_timeout stays silent.
        self.now.return_value = 1.2
        self.actions.distance = lambda now: None
        self.actions.tick()
        self.now.return_value = 1.6
        self.actions.tick()
        events = [c.args[0].state for c in self.goal.publish_feedback.call_args_list]
        self.assertEqual(events.count('TARGET_LOST'), 1)
        # A long one is a new episode: Interaction asks again.
        self.now.return_value = 1.8
        self.actions.tick()
        events = [c.args[0].state for c in self.goal.publish_feedback.call_args_list]
        self.assertEqual(events.count('TARGET_LOST'), 2)
        self.assertIsNone(s['ending'])

    def test_follow_retries_nav2_failures_instead_of_ending(self):
        s = self.start('follow', id=7)
        self.actions.distance = lambda now: 1.1
        self.node.navigation.failed('planning failed')
        self.actions.tick()
        self.assertIsNone(s['ending'])
        self.assertEqual(self.goal.publish_feedback.call_args.args[0].state, 'FOLLOWING')

    def test_only_follow_is_continuous_and_keeps_goals_on_loss(self):
        self.start('approach_person', id=7)
        self.assertFalse(self.node.navigation.continuous)
        self.assertTrue(self.node.navigation.stop_on_target_loss)

    def test_busy_disabled_invalid_and_missing_pose_rejected(self):
        for kwargs in (dict(distance=0.), dict(tolerance=float('nan')), dict(timeout_seconds=0.)):
            self.assertEqual(self.actions.goal(ApproachRaisedHand.Goal(**kwargs), 'approach'), GoalResponse.REJECT)
        self.node.hand_trigger = None
        self.assertEqual(self.actions.goal(ApproachRaisedHand.Goal(), 'approach'), GoalResponse.REJECT)
        self.node.hand_trigger = RaisedHandTrigger()
        self.start()
        self.assertEqual(self.actions.goal(FollowPerson.Goal(), 'follow'), GoalResponse.REJECT)

    def named(self, name='Ricardo', tid=7):
        target = person(tid, raised=False)
        target.update(identified=True, name=name, identity_state='confirmed')
        self.node.frame = frame(0., target, person(8, raised=False))

    def test_approach_person_goes_to_the_named_person_and_ends_on_arrival(self):
        self.named()
        self.node.hand_trigger = None  # No pose model or gesture is needed.
        old = (self.node.navigation.filter.distance, self.node.navigation.filter.near_distance,
               self.node.navigation.filter.resume_distance)
        s = self.start('approach_person', name='ricardo', distance=.8)
        self.assertEqual((self.node.selection.mode, self.node.selection.selected_id), ('name', 7))
        self.assertTrue(self.node.navigation.stop_on_target_loss)
        self.assertEqual((self.node.navigation.filter.distance, self.node.navigation.filter.near_distance), (.8, .8))
        self.actions.distance = lambda now: 2.5
        self.actions.tick()
        self.assertEqual([c.args[0].state for c in self.goal.publish_feedback.call_args_list],
                         ['TARGET_SELECTED', 'APPROACHING'])
        self.assertIsInstance(self.goal.publish_feedback.call_args.args[0], ApproachPerson.Feedback)
        self.assertIsNone(s['ending'], 'Being selected or near is not arrival')
        self.node.navigation.last_goal_reached = True
        self.actions.distance = lambda now: .85
        self.actions.tick()
        self.assertEqual(s['ending'][0], 'SUCCEEDED')
        self.assertEqual(self.node.selection.mode, 'stopped')  # Never keeps following.
        self.assertEqual(self.finish_result(), 'SUCCEEDED')
        result = asyncio.run(self.actions.execute(self.goal))
        self.assertIsInstance(result, ApproachPerson.Result)
        self.assertEqual((result.success, result.code, result.selected_id, result.final_distance),
                         (True, 'SUCCEEDED', 7, .85))
        self.goal.succeed.assert_called_once()
        self.assertFalse(self.actions.busy)
        self.assertEqual((self.node.navigation.filter.distance, self.node.navigation.filter.near_distance,
                          self.node.navigation.filter.resume_distance), old)

    def test_approach_person_by_track_id_or_nearest_never_arms_the_gesture(self):
        s = self.start('approach_person', id=7)
        self.assertEqual((self.node.selection.mode, self.node.selection.selected_id), ('id', 7))
        self.assertFalse(self.node.hand_trigger.armed)
        self.actions.request_stop()
        self.finish_result()
        asyncio.run(self.actions.execute(self.goal))
        self.start('approach_person')
        self.assertEqual(self.node.selection.mode, 'nearest')
        self.assertFalse(self.node.hand_trigger.armed)

    def test_approach_person_waits_for_identification_then_loss_counts_only_after_selection(self):
        s = self.start('approach_person', name='Ricardo', target_loss_timeout=.5)
        self.assertEqual(self.node.selection.selected_id, -1)  # Anonymous people are not the target.
        self.actions.distance = lambda now: None
        for t in (0., 1., 30.):  # Far beyond target_loss_timeout: still waiting to identify.
            self.now.return_value = t
            self.actions.tick()
            self.assertEqual(self.goal.publish_feedback.call_args.args[0].state, 'WAITING_TARGET')
        self.assertIsNone(s['ending'])
        self.named()
        self.node.selection.observe(self.node.frame)
        self.actions.distance = lambda now: 2.
        self.actions.tick()
        self.assertEqual(self.goal.publish_feedback.call_args.args[0].state, 'APPROACHING')
        self.actions.distance = lambda now: None
        self.now.return_value = 30.4
        self.actions.tick()
        self.assertIsNone(s['ending'])
        self.now.return_value = 31.
        self.actions.tick()
        self.assertEqual(self.finish_result(), 'TARGET_LOST')
        events = [c.args[0].state for c in self.goal.publish_feedback.call_args_list]
        self.assertEqual(events.count('TARGET_LOST'), 1)
        self.assertEqual(s['target_id'], 7)

    def test_approach_person_never_identified_ends_at_the_task_timeout_without_moving(self):
        self.start('approach_person', name='Ricardo', timeout_seconds=10., target_loss_timeout=.5)
        self.now.return_value = 9.9
        self.actions.tick()
        self.assertIsNone(self.actions.session['ending'])
        self.now.return_value = 10.
        self.actions.tick()
        self.assertEqual(self.finish_result(), 'TIMEOUT')
        self.assertEqual(self.actions.session['target_id'], -1)
        self.node.navigation.action.send_goal_async.assert_not_called()

    def test_approach_person_rejects_invalid_requests_and_respects_exclusivity(self):
        for kwargs in (dict(distance=.2), dict(distance=5.1), dict(distance=float('nan')), dict(id=-2),
                       dict(timeout_seconds=0.), dict(target_loss_timeout=float('inf'))):
            self.assertEqual(self.actions.goal(ApproachPerson.Goal(**kwargs), 'approach_person'), GoalResponse.REJECT)
        self.node.get_parameter.return_value.value = False  # navigation_enabled
        self.assertEqual(self.actions.goal(ApproachPerson.Goal(), 'approach_person'), GoalResponse.REJECT)
        self.node.get_parameter.return_value.value = True
        self.start('approach_person', id=7)
        for kind in ACTIONS:
            self.assertEqual(self.actions.goal(ACTIONS[kind].Goal(), kind), GoalResponse.REJECT)

    def test_stop_service_ends_active_action(self):
        self.start()
        self.actions.request_stop()
        self.assertEqual(self.finish_result(), 'STOPPED')


class RegistrationActionTests(unittest.TestCase):
    def setUp(self):
        self.node = Mock()
        self.node.registration = self.node.pending_save = None
        self.node.registration_samples = 4
        self.node._start_registration.return_value = (True, 'collecting')
        with patch('register_person_action.ActionServer'):
            self.actions = RegistrationAction(self.node)
        self.clock = patch('register_person_action.time.monotonic', return_value=0.)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.goal = handle(RegisterPerson.Goal(name='Ana'))
        self.assertEqual(self.actions.goal(self.goal.request), GoalResponse.ACCEPT)
        self.actions.accepted(self.goal)

    def test_only_persisted_event_completes_success(self):
        self.actions.on_event(dict(success=True, stage='collecting', name='Ana', track_id=7, samples=4))
        self.node.pending_save = (Future(), {}, 7, 0)
        self.actions.tick()
        self.assertFalse(self.actions.session['done'].done())
        self.assertEqual(self.actions.session['state'], 'SAVING')
        self.actions.on_event(dict(success=True, stage='saved', name='Ana', person_id=3, track_id=7))
        self.actions.tick()
        self.assertEqual(self.actions.session['done'].result()[:2], (True, 'SUCCEEDED'))

    def test_cancel_collecting_but_not_atomic_save(self):
        self.node.pending_save = (Future(), {}, 7, 0)
        self.assertEqual(self.actions.cancel(self.goal), CancelResponse.REJECT)
        self.node.pending_save = None
        self.node.registration = dict(name='Ana')
        self.assertEqual(self.actions.cancel(self.goal), CancelResponse.ACCEPT)
        self.node._cancel_registration.assert_called_once()
        self.actions.tick()
        self.assertEqual(self.actions.session['done'].result()[1], 'CANCELED')

    def test_disk_failure_is_failure_and_legacy_rejection_cannot_finish_action(self):
        self.actions.on_event(dict(success=False, stage='rejected', message='busy'))
        self.assertIsNone(self.actions.session['terminal'])
        self.actions.on_event(dict(success=False, message='disk error'))
        self.actions.tick()
        self.assertEqual(self.actions.session['done'].result()[1], 'REGISTRATION_FAILED')

    def test_save_timeout_reports_unknown_outcome_not_cancellation(self):
        self.node.pending_save = (Future(), {}, 7, 0)
        self.now.return_value = 61.
        self.actions.tick()
        self.assertEqual(self.actions.session['done'].result()[1], 'SAVE_TIMEOUT_UNKNOWN')
        self.assertEqual(self.actions.goal(RegisterPerson.Goal(name='Bia')), GoalResponse.REJECT)


if __name__ == '__main__':
    unittest.main()
