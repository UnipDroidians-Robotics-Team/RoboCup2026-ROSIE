"""Display only. Perception and speech run on other nodes/computers."""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    share = get_package_share_directory('rosie_face')
    return LaunchDescription([
        DeclareLaunchArgument('params_file', default_value=os.path.join(share, 'config', 'face.yaml')),
        DeclareLaunchArgument('fullscreen', default_value='true'),
        Node(package='rosie_face', executable='face_node', name='rosie_face',
             parameters=[LaunchConfiguration('params_file'), {
                 'fullscreen': ParameterValue(LaunchConfiguration('fullscreen'), value_type=bool)}],
             output='screen'),
    ])
