"""Stage 11: simulated, centrally enforced task gates on real InteractionNode.

Mocks replace ROS 2 transport; the InteractionNode, executor selection, and
safety admission code are the production implementation.
"""

import unittest
from types import SimpleNamespace

import test_interaction_global_node as bootstrap


class TestNodeMissionGuards(unittest.TestCase):
    def setUp(self):
        # Use the already-tested fake ROS 2 bootstrap; do not subclass
        # TestGlobalNode, which would duplicate its existing test methods.
        bootstrap.TestGlobalNode.setUp(self)

    def test_personal_ownership_blocks_other_full_procedures(self):
        accepted, _ = self.node.start_procedure('personal_recognition')
        self.assertTrue(accepted)
        self.assertEqual(self.node.procedures.active, 'personal_recognition')
        for next_name in ('restaurant', 'navigation_follow', 'object_manipulation'):
            self.assertFalse(self.node.start_procedure(next_name)[0])
            self.assertEqual(self.node.procedures.active, 'personal_recognition')

    def test_full_task_blocks_manual_approach(self):
        self.assertTrue(self.node.start_procedure('personal_recognition')[0])
        response = self.node.start_approach(None, SimpleNamespace())
        self.assertFalse(response.success)
        self.vision_instance.send_approach_request.assert_not_called()

    def test_personal_immediate_cancel_releases_selection(self):
        self.assertTrue(self.node.start_procedure('personal_recognition')[0])
        accepted, _ = self.node.stop_procedure()
        self.assertTrue(accepted)
        self.assertIsNone(self.node.procedures.active)
        self.assertFalse(self.node.personal_recognition_executor.active)
        self.assertTrue(self.node.start_procedure('personal_recognition')[0])

    def test_unconfigured_navigation_never_locks_selector(self):
        accepted, message = self.node.start_procedure('navigation_follow')
        self.assertFalse(accepted)
        self.assertIn('Configure', message)
        self.assertIsNone(self.node.procedures.active)

    def test_unconfigured_object_manipulation_never_starts_motion(self):
        accepted, message = self.node.start_procedure('object_manipulation')
        self.assertFalse(accepted)
        self.assertIn('Configure', message)
        self.assertIsNone(self.node.procedures.active)
        self.navigation_instance.send_request.assert_not_called()
        self.manipulation_instance.send_pick_request.assert_not_called()

    def test_uncertain_restaurant_keeps_lock_after_stop_request(self):
        self.node.procedures.start('restaurant', execution_connected=True)
        executor = self.node.restaurant_executor
        executor.active = True
        executor.tray_needs_manual_recovery = True
        executor.procedure.state = 'manual_recovery'
        accepted, message = self.node.stop_procedure()
        self.assertFalse(accepted)
        self.assertIn('locked for safety', message)
        self.assertEqual(self.node.procedures.active, 'restaurant')
        self.assertFalse(self.node.start_procedure('personal_recognition')[0])


if __name__ == '__main__':
    unittest.main()
