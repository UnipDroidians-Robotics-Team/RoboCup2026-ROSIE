"""Test the real-result bridge for the first two Navigation Follow waypoints."""
from rule_flow_fakes import ConfirmedAction

import unittest
from unittest.mock import Mock

from rosie_interaction.navigation_follow_executor import NavigationFollowExecutor


class FakeNavigation:
    def __init__(self):
        self.sent = []
        self.callback = None
        self.busy = False
        self.accept = True
        self.cancel_ok = True
        self.cancel_calls = 0

    def send_request(self, target, on_finished=None, announce=True):
        if not self.accept or self.busy:
            return False
        self.sent.append(target)
        self.callback = on_finished
        self.busy = True
        return True

    def finish(self, success=True):
        callback = self.callback
        self.callback = None
        self.busy = False
        callback(success)

    def is_active(self):
        return self.busy

    def cancel_current(self):
        self.cancel_calls += 1
        return self.cancel_ok


class TestNavigationFollowExecutor(unittest.TestCase):
    def setUp(self):
        self.nav = FakeNavigation()
        self.say = Mock()
        self.done = Mock()
        self.time = 10.0
        self.runner = NavigationFollowExecutor(self.nav, self.say, self.done,
                                                clock=lambda: self.time, door=ConfirmedAction())

    def start(self):
        started = self.runner.start('doorway', 'hall', 'exit')
        if started:
            self.nav.finish(True)  # Complete the entrance leg before testing WP1/WP2.
        return started

    def test_start_signal_requests_only_waypoint_one(self):
        self.assertTrue(self.start())
        self.assertEqual(self.nav.sent, ['entrance', 'doorway'])
        self.assertEqual(self.runner.procedure.state, 'navigating_waypoint_1')
        self.done.assert_not_called()

    def test_result_drives_second_waypoint(self):
        self.start()
        self.nav.finish(True)
        self.assertEqual(self.nav.sent, ['entrance', 'doorway', 'hall'])
        self.assertEqual(self.runner.procedure.state, 'navigating_waypoint_2')

    def test_second_success_waits_for_operator_not_completion(self):
        self.start()
        self.nav.finish(True)
        self.nav.finish(True)
        self.assertEqual(self.runner.procedure.state, 'waiting_for_operator')
        self.done.assert_not_called()
        self.assertIn('waiting for the operator', self.say.call_args.args[0])

    def test_first_navigation_failure_never_starts_waypoint_two(self):
        self.start()
        self.nav.finish(False)
        self.assertEqual(self.nav.sent, ['entrance', 'doorway'])
        self.done.assert_called_once_with('failed')
        self.assertFalse(self.runner.active)

    def test_second_navigation_failure_finishes_with_failure(self):
        self.start()
        self.nav.finish(True)
        self.nav.finish(False)
        self.done.assert_called_once_with('failed')

    def test_rejects_missing_destination(self):
        self.assertFalse(self.runner.start('', 'hall', 'exit'))
        self.nav.sent.clear()
        self.assertFalse(self.runner.start('doorway', '', 'exit'))
        self.assertFalse(self.runner.start('doorway', 'hall', ''))
        self.assertFalse(self.nav.sent)

    def test_rejects_duplicate_start(self):
        self.start()
        self.assertFalse(self.start())
        self.assertEqual(self.nav.sent, ['entrance', 'doorway'])

    def test_goal_request_rejected_releases_runner(self):
        self.nav.accept = False
        self.assertFalse(self.start())
        self.done.assert_called_once_with('failed')
        self.assertFalse(self.runner.active)

    def test_can_start_fresh_after_failure(self):
        self.start()
        self.nav.finish(False)
        self.assertTrue(self.start())
        self.assertEqual(self.nav.sent, ['entrance', 'doorway', 'entrance', 'doorway'])

    def test_cancel_while_navigating_waits_for_result(self):
        self.start()
        self.assertTrue(self.runner.request_cancel())
        self.done.assert_not_called()
        self.assertEqual(self.runner.procedure.state, 'cancelling')
        self.nav.finish(False)
        self.done.assert_called_once_with('cancelled')

    def test_cancel_even_if_action_finishes_successfully(self):
        self.start()
        self.runner.request_cancel()
        self.nav.finish(True)
        self.assertEqual(self.nav.sent, ['entrance', 'doorway'])
        self.done.assert_called_once_with('cancelled')

    def test_cancel_waiting_operator_releases_immediately(self):
        self.start()
        self.nav.finish(True)
        self.nav.finish(True)
        self.assertTrue(self.runner.request_cancel())
        self.done.assert_called_once_with('cancelled')

    def test_time_limit_requests_cancel_but_waits_for_final_result(self):
        self.start()
        self.time += 301
        self.runner.update()
        self.assertEqual(self.nav.cancel_calls, 1)
        self.assertTrue(self.runner.active)
        self.runner.update()
        self.assertEqual(self.nav.cancel_calls, 1)
        self.nav.finish(False)
        self.done.assert_called_once_with('failed')

    def test_time_limit_while_idle_releases_without_motor_action(self):
        self.start()
        self.nav.finish(True)
        self.nav.finish(True)
        self.time += 301
        self.runner.update()
        self.done.assert_called_once_with('failed')

    def test_update_when_idle_is_safe(self):
        self.runner.update()
        self.done.assert_not_called()


if __name__ == '__main__':
    unittest.main()
