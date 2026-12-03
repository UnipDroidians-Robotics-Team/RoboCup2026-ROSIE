"""Real ROS action protocol with fake Nav2, synthetic people and temporary profiles.

ROS_DOMAIN_ID=217 ROS_LOCALHOST_ONLY=1 required. No camera, models or motors.
"""
import os
if os.environ.get('ROS_DOMAIN_ID') != '217' or os.environ.get('ROS_LOCALHOST_ONLY') != '1':
    raise RuntimeError('Use isolated domain 217 and ROS_LOCALHOST_ONLY=1')
import json
import math
from pathlib import Path
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import rclpy
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.task import Future
from geometry_msgs.msg import TransformStamped
from nav2_msgs.action import NavigateToPose
from std_msgs.msg import String
from action_msgs.msg import GoalStatus
from rosie_vision_interfaces.action import ApproachPerson, ApproachRaisedHand, FollowPerson, RegisterPerson
from rosie_vision_interfaces.srv import StopFollowing, FollowPerson as FollowService

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from follow_person_node import FollowPersonNode
from register_person_action import RegistrationAction
from identity import RegistrationMixin, IdentityMixin, RegistryMixin


class FakeNav(Node):
    def __init__(self):
        super().__init__('fake_nav2_action_probe')
        self.mode = 'success'
        self.jobs = []
        self.goal_count = 0
        self.cancel_count = 0
        self.server = ActionServer(self, NavigateToPose, '/navigate_to_pose',
            execute_callback=self.execute, callback_group=ReentrantCallbackGroup(),
            goal_callback=lambda request: GoalResponse.REJECT if self.mode == 'reject' else GoalResponse.ACCEPT,
            cancel_callback=self.cancel)
        self.create_timer(.02, self.tick)

    def cancel(self, handle):
        self.cancel_count += 1
        return CancelResponse.ACCEPT

    async def execute(self, handle):
        self.goal_count += 1
        future = Future()
        self.jobs.append((handle, future))
        await future
        return NavigateToPose.Result()

    def tick(self):
        for handle, future in list(self.jobs):
            if handle.is_cancel_requested:
                handle.canceled()
            elif self.mode == 'success':
                handle.succeed()
            else:
                continue
            future.set_result(True)
            self.jobs.remove((handle, future))


class RegistrationProbe(RegistrationMixin, IdentityMixin, RegistryMixin, Node):
    def __init__(self, directory):
        Node.__init__(self, 'registration_action_probe')
        self.tracks, self.people = {}, {}
        self.frame_no = 1
        self.registration = self.pending_save = None
        self.track_grace_frames, self.track_grace_seconds = 15, 1.
        self.identity_handoff_frames = 5
        self.face = SimpleNamespace(enabled=True, ensure=lambda: True, model_name='synthetic-test')
        self.face_threshold, self.registration_samples = .6, 4
        self.registration_timeout_seconds = 60.
        self.people_dir = Path(directory)
        self.disk_worker = ThreadPoolExecutor(max_workers=1)
        self.latest_persons = [dict(track_id=7, bbox_tuple=(0,0,100,200), distance_m=1.)]
        self._update_continuity(self.latest_persons)
        self.registration_action = RegistrationAction(self)
        self.create_timer(.02, self._poll_registration_save)


def main():
    rclpy.init(args=['--ros-args', '-p', 'navigation_enabled:=true',
        '-p', 'pose_available:=true', '-p', 'centering_enabled:=false',
        '-p', 'raised_hand_hold_seconds:=0.1'])
    executor = SingleThreadedExecutor()
    node = FollowPersonNode()
    nav = FakeNav()
    peer = Node('vision_actions_client_probe')
    directory = tempfile.TemporaryDirectory(prefix='vision_action_profiles_')
    registration = RegistrationProbe(directory.name)
    for item in (node, nav, peer, registration):
        executor.add_node(item)
    for child in ('camera', 'base_link'):
        transform = TransformStamped()
        transform.header.frame_id, transform.child_frame_id = 'map', child
        transform.transform.rotation.w = 1.
        if child == 'camera':
            transform.transform.rotation.y = math.sin(math.pi/4)
            transform.transform.rotation.w = math.cos(math.pi/4)
        node.tf_buffer.set_transform_static(transform, 'probe')
    feed = dict(enabled=True, visible=True, raised=True, depth=3., tid=7, name=None)
    publisher = peer.create_publisher(String, '/rosie/vision/persons', 10)
    def publish():
        if not feed['enabled']:
            return
        stamp = node.get_clock().now().to_msg()
        person = dict(track_id=feed['tid'], tracking_state='stable',
            identity_state='confirmed' if feed['name'] else 'uncertain',
            identified=feed['name'] is not None, name=feed['name'], xyz=dict(x=0., y=0., z=feed['depth']), depth_status='valid',
            bbox=dict(x1=0, y1=0, x2=100, y2=200), pose_status='matched',
            pose=dict(keypoints=[dict(id=5, valid=True, x=40., y=80., confidence=.9),
                dict(id=9, valid=True, x=40., y=30. if feed['raised'] else 120., confidence=.9)]))
        publisher.publish(String(data=json.dumps(dict(frame_id='camera',
            stamp=dict(sec=stamp.sec, nanosec=stamp.nanosec), persons=[person] if feed['visible'] else []))))
    peer.create_timer(.05, publish)
    approach = ActionClient(peer, ApproachRaisedHand, '/rosie/vision/approach_raised_hand')
    follow = ActionClient(peer, FollowPerson, '/rosie/vision/follow_person')
    approach_person = ActionClient(peer, ApproachPerson, '/rosie/vision/approach_person')
    register = ActionClient(peer, RegisterPerson, '/rosie/person/register')
    feedback = []
    def wait(predicate, seconds=7.):
        deadline = time.monotonic()+seconds
        while not predicate() and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=.02)
        assert predicate(), ('timeout', node.navigation.state, node.motion_actions.session)
    def goal(client, request):
        wait(client.server_is_ready)
        future = client.send_goal_async(request, feedback_callback=lambda msg: feedback.append(msg.feedback))
        wait(future.done)
        result = future.result()
        assert result.accepted, 'goal rejected'
        return result
    def outcome(handle):
        future = handle.get_result_async()
        wait(future.done)
        return future.result()
    def drain(seconds=.3):
        until = time.monotonic()+seconds
        while time.monotonic() < until:
            executor.spin_once(timeout_sec=.02)
    try:
        wait(lambda: node.frame is not None)
        nav.mode = 'hold'
        h = goal(approach, ApproachRaisedHand.Goal())
        wait(lambda: any(f.state == 'APPROACHING' for f in feedback))
        pending_result = h.get_result_async()
        drain(.2)
        assert not pending_result.done(), 'Waiting for Nav2 to reach its goal'
        nav.mode = 'success'
        result = outcome(h)
        assert result.status == GoalStatus.STATUS_SUCCEEDED and result.result.success, result
        assert result.result.selected_id == 7 and result.result.final_distance > 1.2
        assert node.selection.mode == 'stopped' and not node.hand_trigger.armed
        assert any(f.state == 'APPROACHING' for f in feedback), feedback
        count = nav.goal_count
        feed.update(tid=8, depth=3., raised=True)
        drain(.6)
        assert nav.goal_count == count, 'must not follow or select again after arrival'
        print('PASS Nav2 reached its goal with person farther than 1.2 m -> stopped -> no automatic rearm')

        nav.mode = 'hold'
        feed.update(tid=7, depth=3.)
        h = goal(approach, ApproachRaisedHand.Goal())
        wait(lambda: nav.goal_count > count)
        # Existing services remain callable but cannot steal a live action.
        legacy = peer.create_client(FollowService, '/rosie/vision/follow_person')
        wait(legacy.service_is_ready)
        future = legacy.call_async(FollowService.Request(id=8))
        wait(future.done)
        assert not future.result().success
        duplicate = approach.send_goal_async(ApproachRaisedHand.Goal())
        wait(duplicate.done)
        assert not duplicate.result().accepted
        cancel = h.cancel_goal_async()
        wait(cancel.done)
        assert cancel.result().goals_canceling
        result = outcome(h)
        assert result.status == GoalStatus.STATUS_CANCELED and result.result.code == 'CANCELED', result
        assert nav.cancel_count > 0 and not nav.jobs and not node.navigation.handles
        print('PASS concurrency exclusion + cancellation acknowledged by fake Nav2')

        feed['raised'] = False
        h = goal(approach, ApproachRaisedHand.Goal(timeout_seconds=.25))
        result = outcome(h)
        assert result.status == GoalStatus.STATUS_ABORTED and result.result.code == 'TIMEOUT', result
        print('PASS no gesture -> timeout')

        feed['raised'] = True
        h = goal(approach, ApproachRaisedHand.Goal(target_loss_timeout=.3))
        wait(lambda: node.selection.selected_id == 7)
        feed['visible'] = False
        result = outcome(h)
        assert result.result.code == 'TARGET_LOST' and result.status == GoalStatus.STATUS_ABORTED, result
        assert any(f.state == 'TARGET_LOST' for f in feedback), 'Missing loss feedback for Interaction'
        feed['visible'] = True
        print('PASS lost target -> cancellation + aborted result')

        nav.mode = 'reject'
        h = goal(approach, ApproachRaisedHand.Goal())
        result = outcome(h)
        assert result.result.code == 'NAVIGATION_FAILED' and result.status == GoalStatus.STATUS_ABORTED, result
        print('PASS Nav2 rejection -> failed action')

        # Recognized person: selected by confirmed name, no gesture involved.
        del feedback[:]
        nav.mode = 'hold'
        feed.update(tid=7, depth=3., raised=False, name='Ricardo')
        h = goal(approach_person, ApproachPerson.Goal(name='ricardo', distance=.8))
        wait(lambda: any(f.state == 'APPROACHING' for f in feedback))
        pending_result = h.get_result_async()
        drain(.2)
        assert not pending_result.done(), 'Recognizing or seeing the person is not arrival'
        assert node.selection.mode == 'name' and not node.hand_trigger.armed
        nav.mode = 'success'
        result = outcome(h)
        assert result.status == GoalStatus.STATUS_SUCCEEDED and result.result.success, result
        assert result.result.code == 'SUCCEEDED' and result.result.selected_id == 7
        assert result.result.final_distance > .8
        assert node.selection.mode == 'stopped'
        count = nav.goal_count
        drain(.6)
        assert nav.goal_count == count, 'ApproachPerson must not keep following after arrival'
        print('PASS ApproachPerson by confirmed name -> Nav2 arrival -> stopped, no following')

        # Goal sent before the target is identified: wait, then move only on identification.
        feed['name'] = None
        drain(.3)  # Let the node see the person as anonymous before the goal.
        del feedback[:]
        nav.mode = 'hold'
        h = goal(approach_person, ApproachPerson.Goal(name='Ricardo', target_loss_timeout=.3))
        pending_result = h.get_result_async()
        drain(.8)
        assert not pending_result.done(), 'Waiting for identification is not target loss'
        assert nav.goal_count == count, 'An unrecognized person must never be approached by name'
        assert {f.state for f in feedback} == {'WAITING_TARGET'}, feedback
        feed['name'] = 'Ricardo'
        wait(lambda: nav.goal_count > count)
        nav.mode = 'success'
        result = outcome(h)
        assert result.status == GoalStatus.STATUS_SUCCEEDED and result.result.selected_id == 7, result
        print('PASS ApproachPerson waits for the target to be identified, then approaches and ends')

        feed['name'] = None
        drain(.3)
        count = nav.goal_count
        h = goal(approach_person, ApproachPerson.Goal(name='Ricardo', timeout_seconds=.4))
        result = outcome(h)
        assert result.result.code == 'TIMEOUT' and result.status == GoalStatus.STATUS_ABORTED, result
        assert nav.goal_count == count
        print('PASS ApproachPerson target never identified -> TIMEOUT without moving')

        nav.mode = 'hold'
        h = goal(approach_person, ApproachPerson.Goal(id=7))
        wait(lambda: nav.goal_count > count)
        cancel = h.cancel_goal_async()
        wait(cancel.done)
        result = outcome(h)
        assert result.status == GoalStatus.STATUS_CANCELED and result.result.code == 'CANCELED', result
        assert not nav.jobs and not node.navigation.handles
        print('PASS ApproachPerson by track ID -> cancellation acknowledged by fake Nav2')

        nav.mode = 'success'
        feed.update(depth=1.05, raised=False)
        # Legacy ID policy still applies to FollowPerson; this is a stable anonymous track.
        h = goal(follow, FollowPerson.Goal(id=7))
        wait(lambda: node.navigation.last_goal_reached)
        result_future = h.get_result_async()
        drain(.4)
        assert not result_future.done(), 'continuous follow must not complete on proximity'
        stop = peer.create_client(StopFollowing, '/rosie/vision/stop_following')
        wait(stop.service_is_ready)
        future = stop.call_async(StopFollowing.Request())
        wait(future.done)
        wait(result_future.done)
        assert result_future.result().result.code == 'STOPPED'
        print('PASS continuous follow stays active + legacy stop ends action')

        h = goal(register, RegisterPerson.Goal(name='Probe Person'))
        wait(lambda: registration.registration is not None)
        result_future = h.get_result_async()
        drain(.1)
        assert not result_future.done()
        for _ in range(4):
            registration._collect_registration_face(np.array([1., 0.]))
        wait(result_future.done)
        result = result_future.result()
        assert result.status == GoalStatus.STATUS_SUCCEEDED and result.result.person_id > 0, result
        assert (Path(directory.name)/'Probe_Person'/'embeddings.npz').exists()
        print('PASS registration action returns success only after persisted profile')

        h = goal(register, RegisterPerson.Goal(name='Canceled Person'))
        wait(lambda: registration.registration is not None)
        cancel = h.cancel_goal_async()
        wait(cancel.done)
        result = outcome(h)
        assert result.status == GoalStatus.STATUS_CANCELED and result.result.code == 'CANCELED', result
        assert registration.registration is None
        assert not (Path(directory.name)/'Canceled_Person').exists()
        print('PASS registration cancellation does not save a profile')

        feed.update(raised=True, depth=1.05)
        node.motion_actions.start_once()
        wait(lambda: node.motion_actions.busy)
        wait(lambda: not node.motion_actions.busy)
        count = nav.goal_count
        drain(.6)
        assert node.selection.mode == 'stopped' and not node.hand_trigger.armed
        assert nav.goal_count == count
        print('PASS launch autostart sends one real action and never re-arms')
    finally:
        node.navigation.stop()
        registration.disk_worker.shutdown(wait=True)
        executor.shutdown()
        for item in (node, nav, peer, registration):
            item.destroy_node()
        rclpy.shutdown()
        directory.cleanup()


if __name__ == '__main__':
    main()
