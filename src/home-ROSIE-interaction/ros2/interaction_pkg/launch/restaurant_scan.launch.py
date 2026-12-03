"""Independent, collision-checked Restaurant rotation; no automatic motion.

Uses the same costmap, footprint, TF and /cmd_vel safety path as the robot's
existing Nav2 behavior server. Its velocity limits do not affect other Spins.
"""
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    return LaunchDescription([
        Node(package='nav2_behaviors', executable='behavior_server',
             name='rosie_restaurant_scan', output='screen',
             parameters=[{
                 'use_sim_time': False,
                 'costmap_topic': '/local_costmap/costmap_raw',
                 'footprint_topic': '/local_costmap/published_footprint',
                 'cycle_frequency': 10.0,
                 'behavior_plugins': ['restaurant_scan'],
                 'restaurant_scan.plugin': 'nav2_behaviors/Spin',
                 'global_frame': 'odom', 'robot_base_frame': 'base_footprint',
                 'transform_tolerance': 0.1, 'simulate_ahead_time': 2.0,
                 'max_rotational_vel': 0.5, 'min_rotational_vel': 0.1,
                 'rotational_acc_lim': 0.5,
             }],
             remappings=[('restaurant_scan', '/rosie/interaction/restaurant_scan'),
                         ('cmd_vel', '/cmd_vel')]),
        Node(package='nav2_lifecycle_manager', executable='lifecycle_manager',
             name='rosie_restaurant_scan_lifecycle', output='screen',
             parameters=[{'use_sim_time': False, 'autostart': True,
                          'node_names': ['rosie_restaurant_scan']}]),
    ])
