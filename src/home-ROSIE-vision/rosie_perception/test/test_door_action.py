import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np
from rclpy.action import GoalResponse, CancelResponse
from rosie_vision_interfaces.action import WaitForDoorOpen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from wait_for_door_open_action import WaitForDoorOpenAction


class DoorActionTests(unittest.TestCase):
    def setUp(self):
        self.node = Mock()
        self.clock = patch('wait_for_door_open_action.time.monotonic', return_value=0.)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        with patch('wait_for_door_open_action.ActionServer'):
            self.action = WaitForDoorOpenAction(self.node, {})

    def start(self, **kwargs):
        self.handle = Mock(request=WaitForDoorOpen.Goal(**kwargs), is_cancel_requested=False)
        self.assertEqual(self.action.goal(self.handle.request), GoalResponse.ACCEPT)
        self.action.accepted(self.handle)

    def test_timeout_and_cancel_release_reservation(self):
        self.start(timeout_seconds=1.)
        self.assertEqual(self.action.goal(WaitForDoorOpen.Goal()), GoalResponse.REJECT)
        self.now.return_value = 2.
        self.action.tick()
        self.assertEqual(asyncio.run(self.action.execute(self.handle)).code, 'TIMEOUT')
        self.handle.abort.assert_called_once()
        self.start()
        self.assertEqual(self.action.cancel(self.handle), CancelResponse.ACCEPT)
        self.handle.is_cancel_requested = True
        self.action.tick()
        self.assertEqual(asyncio.run(self.action.execute(self.handle)).code, 'CANCELED')
        self.handle.canceled.assert_called_once()

    def test_success_only_after_confirmed_opening(self):
        self.start(require_closed=False)
        monitor = self.action.session['monitor']
        for t in (0., .3, .6):
            stamp = int((100+t)*1e9)
            self.now.return_value = t
            self.node.get_clock.return_value.now.return_value.nanoseconds = stamp
            monitor.observe(np.full((40, 40), 3.), stamp_ns=stamp, now=t, ros_now_ns=stamp)
            self.action.tick()
        result = asyncio.run(self.action.execute(self.handle))
        self.assertTrue(result.success)
        self.assertEqual(result.code, 'OPEN')
        self.handle.succeed.assert_called_once()

    def test_invalid_goals_are_rejected(self):
        for timeout in (0., -1., float('nan'), 3601.):
            self.assertEqual(self.action.goal(WaitForDoorOpen.Goal(timeout_seconds=timeout)), GoalResponse.REJECT)
