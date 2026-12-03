"""Integration of restaurant_test with fake approach/Nav2 actions, isolated domain."""
import os
if os.environ.get('ROS_DOMAIN_ID') != '217' or os.environ.get('ROS_LOCALHOST_ONLY') != '1':
    raise RuntimeError('Use ROS_DOMAIN_ID=217 ROS_LOCALHOST_ONLY=1')
import json
from pathlib import Path
import sys
import tempfile
import threading
import time

import rclpy
from rclpy.action import ActionServer, CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.task import Future
from geometry_msgs.msg import TransformStamped
from nav2_msgs.action import NavigateToPose
from rosie_vision_interfaces.action import ApproachRaisedHand
from tf2_ros import StaticTransformBroadcaster

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from restaurant_test import RestaurantTest, TestStopped, options


class FakeRestaurant(Node):
    def __init__(self):
        super().__init__('fake_restaurant_actions')
        self.calls = []
        self.jobs = []
        self.mode = 'success'
        self.cancel_count = 0
        self.group = ReentrantCallbackGroup()
        self.approach = ActionServer(self, ApproachRaisedHand, '/rosie/vision/approach_raised_hand',
            execute_callback=self.arrive, cancel_callback=self.cancel, callback_group=self.group)
        self.nav = ActionServer(self, NavigateToPose, '/navigate_to_pose',
            execute_callback=self.return_home, cancel_callback=self.cancel, callback_group=self.group)
        self.tf = StaticTransformBroadcaster(self)
        transform = TransformStamped()
        transform.header.frame_id, transform.child_frame_id = 'map', 'base_link'
        transform.transform.translation.x = 2.
        transform.transform.translation.y = -3.
        transform.transform.rotation.w = transform.transform.rotation.z = 2**-.5
        self.tf.sendTransform(transform)
        self.create_timer(.02, self.tick)

    def cancel(self, handle):
        self.cancel_count += 1
        return CancelResponse.ACCEPT

    async def arrive(self, handle):
        self.calls.append('approach')
        if self.mode == 'approach_failure':
            handle.abort()
            return ApproachRaisedHand.Result(success=False, code='TARGET_LOST', message='synthetic loss')
        handle.succeed()
        return ApproachRaisedHand.Result(success=True, code='SUCCEEDED', selected_id=len(self.calls), final_distance=1.)

    async def return_home(self, handle):
        self.calls.append('return')
        pose = handle.request.pose
        assert pose.header.frame_id == 'map'
        assert pose.pose.position.x == 2. and pose.pose.position.y == -3.
        assert abs(pose.pose.orientation.z-2**-.5) < 1e-6
        if self.mode == 'hold_return':
            future = Future()
            self.jobs.append((handle, future))
            await future
        elif self.mode == 'return_failure':
            handle.abort()
        else:
            handle.succeed()
        return NavigateToPose.Result()

    def tick(self):
        for handle, future in list(self.jobs):
            if handle.is_cancel_requested:
                handle.canceled()
                future.set_result(True)
                self.jobs.remove((handle, future))


def main():
    rclpy.init()
    fake = FakeRestaurant()
    executor = SingleThreadedExecutor()
    executor.add_node(fake)
    thread = threading.Thread(target=executor.spin, daemon=True)
    thread.start()
    with tempfile.TemporaryDirectory(prefix='restaurant_cycle_probe_') as directory:
        try:
            for mode in ('success', 'unlimited', 'approach_failure', 'return_failure', 'hold_return'):
                fake.mode = mode
                fake.calls.clear()
                path = Path(directory)/f'{mode}.jsonl'
                with path.open('w+') as journal:
                    args = options(['--clients','0' if mode == 'unlimited' else '3','--order-seconds','0'])
                    node = RestaurantTest(args, journal)
                    if mode == 'unlimited':
                        original_record = node.record
                        def record(event, **data):
                            original_record(event, **data)
                            if event == 'returned_to_start' and data['visit'] == 4:
                                node.cancel_requested = True
                        node.record = record
                    if mode == 'hold_return':
                        def interrupt():
                            if fake.jobs:
                                node.cancel_requested = True
                        node.create_timer(.05, interrupt)
                    try:
                        if mode == 'success':
                            node.run()
                            assert fake.calls == ['approach', 'return']*3, fake.calls
                            journal.seek(0)
                            records = [json.loads(line) for line in journal]
                            assert len([e for e in records if e['event'] == 'order_simulated']) == 3
                            assert records[-1]['event'] == 'test_completed'
                            assert all(e['simulated_order'] for e in records)
                            print('PASS 3 clients -> 3 fictitious orders -> 3 returns to original XY/yaw')
                        elif mode == 'unlimited':
                            try:
                                node.run()
                            except TestStopped:
                                assert node.cancel_active()
                                assert fake.calls == ['approach', 'return']*4
                                journal.seek(0)
                                events = [json.loads(line)['event'] for line in journal]
                                assert events.count('order_simulated') == 4
                                assert 'test_completed' not in events
                                print('PASS unlimited mode continues past 3 clients and exits only on cancellation')
                            else:
                                raise AssertionError('Unlimited mode must not finish by itself')
                        else:
                            try:
                                node.run()
                            except (RuntimeError, TestStopped) as exc:
                                assert node.cancel_active(), 'stop must be confirmed'
                                journal.seek(0)
                                events = [json.loads(line)['event'] for line in journal]
                                assert events.count('waiting_client') == 1
                                assert 'test_completed' not in events
                                if mode == 'approach_failure':
                                    assert fake.calls == ['approach'] and 'order_simulated' not in events
                                else:
                                    assert fake.calls == ['approach','return']
                                if mode == 'hold_return':
                                    assert isinstance(exc, TestStopped) and fake.cancel_count > 0
                                    assert not fake.jobs
                                print(f'PASS {mode}: no next customer; active goal canceled when necessary')
                            else:
                                raise AssertionError('Expected test to stop')
                    finally:
                        node.destroy_node()
        finally:
            executor.shutdown(timeout_sec=2.)
            thread.join(timeout=2.)
            fake.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
