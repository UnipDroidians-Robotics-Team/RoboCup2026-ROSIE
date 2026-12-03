import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from person import horizontal_error


class CenteringTests(unittest.TestCase):
    def test_direction_center_and_image_resolution(self):
        for width in (640, 1280):
            for fraction, expected in ((.25, -.5), (.5, 0), (.75, .5)):
                frame = {'width': width, 'persons': [
                    {'track_id': 7, 'center': {'x': width * fraction}},
                    {'track_id': 8, 'center': {'x': 0}}]}
                self.assertEqual(horizontal_error(frame, 7), expected)
                self.assertIsNone(horizontal_error(frame, 98))

    def test_invalid_or_ambiguous_detection(self):
        person = {'track_id': 7, 'center': {'x': 320}}
        for frame in (None, {}, {'width': 640, 'persons': [person, person]},
                      {'width': 640, 'persons': [{'track_id': 7, 'center': {'x': float('nan')}}]},
                      {'width': 0, 'persons': [person]}):
            self.assertIsNone(horizontal_error(frame, 7))


class TurnControllerTests(unittest.TestCase):
    def test_sign_speed_limit_and_acceleration(self):
        from person import TurnController
        c = TurnController()
        self.assertAlmostEqual(c.update(.8, .05), -.03)
        for _ in range(50):
            value = c.update(.8, .05)
        self.assertAlmostEqual(value, -.35)
        c.reset()
        self.assertGreater(c.update(-.8, .05), 0)

    def test_hysteresis_loss_and_reentry(self):
        from person import TurnController
        c = TurnController()
        self.assertEqual(c.update(.10, .05), 0)
        self.assertLess(c.update(.20, .05), 0)
        self.assertLess(c.update(.10, .05), 0)
        self.assertEqual(c.update(.07, .05), 0)
        self.assertEqual(c.update(.10, .05), 0)
        c.update(.8, .05)
        self.assertEqual(c.update(None, .05), 0)
        self.assertFalse(c.turning)

    def test_invalid_settings_are_rejected(self):
        from person import TurnController
        for settings in ({'max_speed': -1}, {'gain': float('nan')}, {'start_error': .01}):
            with self.assertRaises(ValueError):
                TurnController(**settings)


class ImageHeadingTests(unittest.TestCase):
    def frame(self, x=320):
        return dict(width=640, height=480,
                    camera_intrinsics=dict(fx=500., fy=500., cx=320., cy=240.),
                    persons=[dict(track_id=7, center=dict(x=x,y=240),
                                  xyz=dict(x=2.,y=0.,z=1.))])

    def test_optical_right_turns_clockwise_and_depth_pixel_is_ignored(self):
        import math
        from types import SimpleNamespace
        from person import image_heading
        q=SimpleNamespace(x=-.5,y=.5,z=-.5,w=.5)
        self.assertAlmostEqual(image_heading(self.frame(),7,q,q),0.)
        self.assertAlmostEqual(image_heading(self.frame(520),7,q,q),-math.atan(.4))
        self.assertAlmostEqual(image_heading(self.frame(120),7,q,q),math.atan(.4))

    def test_missing_calibration_does_not_invent_angle(self):
        from person import image_heading
        f=self.frame();f.pop('camera_intrinsics')
        self.assertIsNone(image_heading(f,7,None,None))

    def test_mounting_yaw_and_world_yaw_are_accounted_for(self):
        import math
        from types import SimpleNamespace
        from person import image_heading
        # Camera optical z points toward base +Y (90 degree mount offset).
        base=SimpleNamespace(x=-2**-.5,y=0.,z=0.,w=2**-.5)
        # Base is at world -90 degrees: optical frame in world points +X.
        world=SimpleNamespace(x=-.5,y=.5,z=-.5,w=.5)
        self.assertAlmostEqual(image_heading(self.frame(),7,world,base),-math.pi/2)
