from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    """Publish ROSie's fixed URDF transforms with robot_state_publisher.

    This launch intentionally does NOT publish map/odom and does NOT run a
    joint_state_publisher. All joints in the URDF are fixed, so
    robot_state_publisher publishes them on /tf_static without /joint_states.
    """
    pkg_share = Path(get_package_share_directory('rosie_description'))
    urdf_path = pkg_share / 'urdf' / 'rosie_rviz.urdf'
    robot_description = urdf_path.read_text(encoding='utf-8')

    return LaunchDescription([
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        Node(
            package='robot_state_publisher',
            executable='robot_state_publisher',
            name='robot_state_publisher',
            output='screen',
            parameters=[{
                'robot_description': robot_description,
                'use_sim_time': LaunchConfiguration('use_sim_time'),
            }],
        ),
    ])
