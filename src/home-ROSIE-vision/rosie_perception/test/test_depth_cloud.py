import sys
import unittest
from pathlib import Path

import numpy as np
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from depth import image_depth_array, project_depth


class DepthCloudTests(unittest.TestCase):
    def test_mm_and_m_projection_preserve_measured_rays(self):
        k = [[100., 0., 1.], [0., 100., 1.], [0., 0., 1.]]
        depth = np.array([[1000, 2000, 0], [3000, 4000, 0]], np.uint16)
        mm = project_depth(depth, k, pixel_stride=1, voxel_size=.001)
        metres = project_depth(depth.astype(np.float32)/1000, k, pixel_stride=1, voxel_size=.001)
        np.testing.assert_allclose(mm, metres)
        expected = [[-.01, -.01, 1.], [0., -.02, 2.], [-.03, 0., 3.], [0., 0., 4.]]
        self.assertEqual({tuple(np.round(p, 4)) for p in mm.tolist()},
                         {tuple(p) for p in expected})

    def test_unknown_and_out_of_range_never_become_free_rays(self):
        depth = np.array([[0., np.nan, np.inf, -.1, .1, 7., 2.]], np.float32)
        points = project_depth(depth, np.eye(3), pixel_stride=1)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0, 2], 2.)
        self.assertEqual(len(project_depth(np.zeros((10, 10), np.uint16), np.eye(3))), 0)

    def test_padding_and_big_endian(self):
        raw = b'\x03\xe8\x07\xd0PAD!\x0b\xb8\x0f\xa0PAD!'
        depth = image_depth_array(raw, 2, 2, 8, '16UC1', True)
        np.testing.assert_array_equal(depth, [[1000, 2000], [3000, 4000]])
        points = project_depth(depth, np.eye(3), pixel_stride=1)
        self.assertEqual(set(points[:, 2]), {1., 2., 3., 4.})
        with self.assertRaises(ValueError):
            image_depth_array(raw, 2, 2, 3, '16UC1', True)
        with self.assertRaises(ValueError):
            image_depth_array(raw, 2, 2, 8, 'rgb8', True)

    def test_voxels_keep_a_real_point_not_interpolated_space(self):
        depth = np.array([[1., 1.01, 1.02]], np.float32)
        k = [[1000., 0, 0], [0, 1000., 0], [0, 0, 1.]]
        full = project_depth(depth, k, pixel_stride=1, voxel_size=.001)
        compact = project_depth(depth, k, pixel_stride=1, voxel_size=.1)
        self.assertLess(len(compact), len(full))
        self.assertTrue(all(any(np.array_equal(point, old) for old in full) for point in compact))

    def test_invalid_intrinsics_or_settings_rejected(self):
        for k, opts in ((np.zeros((3, 3)), {}), (np.eye(3), dict(pixel_stride=0)),
                        (np.eye(3), dict(voxel_size=0)), (np.eye(3), dict(max_depth=.1))):
            with self.assertRaises(ValueError):
                project_depth(np.ones((2, 2), np.uint16), k, **opts)

    def test_nav2_restored_depth_layers_have_bounded_temporal_memory(self):
        # launch_rosie is a workspace sibling, not inside the vision repository.
        root = Path(__file__).resolve().parents[3]
        config = root / 'launch_rosie' / 'params'
        if not config.is_dir():
            from ament_index_python.packages import get_package_share_directory, PackageNotFoundError
            try:
                config = Path(get_package_share_directory('launch_rosie')) / 'params'
            except PackageNotFoundError:
                self.skipTest('Integração Nav2 requer o pacote opcional launch_rosie.')
        for profile in ('nav2_params.yaml', 'nav2_mapping_params.yaml'):
            params = yaml.safe_load((config/profile).read_text())
            for name in ('local_costmap', 'global_costmap'):
                costmap = params[name][name]['ros__parameters']
                depth = costmap['depth_layer']
                self.assertEqual(depth['plugin'], 'spatio_temporal_voxel_layer/SpatioTemporalVoxelLayer')
                self.assertLess(costmap['plugins'].index('depth_layer'),
                                costmap['plugins'].index('inflation_layer'))
                self.assertEqual(depth['voxel_decay'], 3.)
                self.assertEqual(depth['decay_model'], 0)
                self.assertEqual(depth['observation_sources'], 'depth_mark')
                source = depth['depth_mark']
                self.assertGreater(source['min_obstacle_height'], 0.)
                self.assertGreaterEqual(source['max_obstacle_height'], 1.8)
                self.assertTrue(source['marking'])
                self.assertFalse(source['clearing'])
                self.assertTrue(source['clear_after_reading'])
                self.assertEqual(source['observation_persistence'], 0.)
                # Navigation now filters the floor locally; global depth stays
                # disabled. The perception publisher still emits raw points.
                self.assertEqual(depth['enabled'], name == 'local_costmap')
                expected_topic = ('/rosie/navigation/depth/filtered' if name == 'local_costmap'
                                  else '/rosie/navigation/depth/points')
                self.assertEqual(source['topic'], expected_topic)
            # Existing motion limits are unchanged by this obstacle-only work.
            self.assertEqual(params['controller_server']['ros__parameters']['FollowPath']['max_vel_theta'], 2.)
            self.assertEqual(params['behavior_server']['ros__parameters']['max_rotational_vel'], 2.)
        saved = yaml.safe_load((config/'nav2_params.yaml').read_text())
        self.assertEqual(saved['amcl']['ros__parameters']['scan_topic'], '/scan_limpo')
        self.assertIn('static_layer', saved['global_costmap']['global_costmap']['ros__parameters']['plugins'])
        mapping = yaml.safe_load((config/'nav2_mapping_params.yaml').read_text())
        for name in ('local_costmap', 'global_costmap'):
            costmap = mapping[name][name]['ros__parameters']
            self.assertNotIn('static_layer', costmap['plugins'])
            if name == 'local_costmap':
                self.assertEqual(costmap['lidar_layer']['plugin'], 'launch_rosie/TemporalLidarLayer')
                self.assertEqual(costmap['lidar_layer']['obstacle_keep_time'], 3.)
            else:
                self.assertEqual(costmap['lidar_layer']['plugin'],
                                 'spatio_temporal_voxel_layer/SpatioTemporalVoxelLayer')
                self.assertEqual(costmap['lidar_layer']['voxel_decay'], 3.)
                self.assertIn('lidar_free_space', costmap['plugins'])
                scan = costmap['lidar_free_space']['scan']
                self.assertFalse(scan['marking'])
                self.assertTrue(scan['clearing'])


if __name__ == '__main__':
    unittest.main()
