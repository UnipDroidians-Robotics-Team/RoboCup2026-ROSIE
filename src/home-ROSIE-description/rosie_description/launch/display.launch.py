from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    """Standalone RobotModel/TF check with robot_state_publisher + RViz2."""
    pkg_share = Path(get_package_share_directory('rosie_description'))
    urdf_path = pkg_share / 'urdf' / 'rosie_rviz.urdf'
    rviz_path = pkg_share / 'rviz' / 'rosie.rviz'
    robot_description = urdf_path.read_text(encoding='utf-8')

    return LaunchDescription([
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        Node(
            package='rviz2',
            executable='rviz2',
            name='rviz2',
            output='screen',
            arguments=['-d', str(rviz_path)],
            parameters=[{'use_sim_time': LaunchConfiguration('use_sim_time')}],
        ),
    ])
