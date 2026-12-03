"""Floor filter, standalone preview or local-navigation output; no hardware launch."""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    share = get_package_share_directory('launch_rosie')
    return LaunchDescription([
        DeclareLaunchArgument('rviz', default_value='false'),
        DeclareLaunchArgument('publish_navigation', default_value='false'),
        DeclareLaunchArgument('params_file', default_value=os.path.join(share, 'params', 'ground_filter.yaml')),
        Node(package='launch_rosie', executable='ground_filter_preview', name='ground_filter_preview',
             parameters=[LaunchConfiguration('params_file'), {
                 'publish_navigation': ParameterValue(LaunchConfiguration('publish_navigation'), value_type=bool)}],
             output='screen'),
        Node(package='rviz2', executable='rviz2', name='ground_filter_rviz',
             arguments=['-d', os.path.join(share, 'rviz', 'ground_filter.rviz')],
             condition=IfCondition(LaunchConfiguration('rviz')), output='screen'),
    ])
