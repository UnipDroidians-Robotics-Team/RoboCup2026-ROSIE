import math
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from navigation import approach_pose, ApproachFilter


class ApproachTests(unittest.TestCase):
    def test_person_and_object_share_standoff_geometry(self):
        self.assertEqual(approach_pose((3,0),(0,0),1), (2,0,0))
        self.assertEqual(approach_pose((.7,0),(0,0),1), (0,0,0))
        x,y,yaw=approach_pose((0,3),(0,0),1)
        self.assertAlmostEqual(x,0)
        self.assertAlmostEqual(y,2)
        self.assertAlmostEqual(yaw,math.pi/2)

    def test_jitter_and_rate_gate(self):
        gate=ApproachFilter(alpha=1)
        gate.observe((3,0))
        initial=gate.update((0,0),0)
        for i in range(1,10):
            gate.observe((3+.01*(-1)**i,0))
            self.assertEqual(gate.update((0,0),i*.1),initial)
        gate.observe((4,0))
        new=gate.update((0,0),1)
        self.assertEqual(new,(3,0,0))
        gate.observe((5,0))
        self.assertEqual(gate.update((0,0),1.1),new)
        self.assertEqual(gate.update((0,0),1.6),(4,0,0))

    def test_turning_goal_at_standoff_and_reset(self):
        gate=ApproachFilter(alpha=1)
        gate.observe((.7,0))
        gate.update((0,0),0)
        gate.observe((0,.7))
        self.assertAlmostEqual(gate.update((0,0),1)[2],math.pi/2)
        gate.reset()
        self.assertIsNone(gate.goal)
        self.assertIsNone(gate.target)

    def test_near_goal_stays_at_robot_and_updates_yaw(self):
        gate=ApproachFilter(alpha=1, interval=.2)
        gate.observe((3,0)); gate.update((0,0),0)
        gate.observe((.5,.5))
        goal=gate.update((0,0),.05)
        self.assertEqual(goal[:2],(0,0))
        self.assertAlmostEqual(goal[2],math.pi/4)
        self.assertTrue(gate.near)
        gate.observe((0,.8))
        self.assertAlmostEqual(gate.update((0,0),.3)[2],math.pi/2)
        gate.observe((1.2,0));gate.update((0,0),.6)
        self.assertTrue(gate.near)
        gate.observe((2,0));goal=gate.update((0,0),.65)
        self.assertFalse(gate.near)
        self.assertEqual(goal[:2],(1,0))

    def test_visual_heading_overrides_depth_heading_only_near(self):
        gate=ApproachFilter(alpha=1, interval=.2)
        gate.observe((.8,0))
        self.assertAlmostEqual(gate.update((0,0),0,heading=.3)[2],.3)
        self.assertAlmostEqual(gate.update((0,0),.3,heading=.35)[2],.35)
        gate.observe((3,0))
        self.assertAlmostEqual(gate.update((0,0),.6,heading=.35)[2],0.)

    def test_invalid_settings_and_measurements(self):
        with self.assertRaises(ValueError): ApproachFilter(distance=-1)
        with self.assertRaises(ValueError): approach_pose((math.nan,0),(0,0),1)
