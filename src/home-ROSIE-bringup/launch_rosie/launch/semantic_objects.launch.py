"""Independent object registry and finite object navigation, running on the NUC."""
import os
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    params = os.path.join(get_package_share_directory('launch_rosie'), 'params', 'semantic_objects.yaml')
    return LaunchDescription([
        Node(package='rosie_map_manager', executable=name, name=name,
             parameters=[params], output='screen')
        for name in ('object_memory', 'object_navigator')
    ])
