import os
from launch import LaunchDescription
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory

def generate_launch_description():

    params_dir = os.path.join(get_package_share_directory('launch_rosie'), 'params')
    filter_params = os.path.join(params_dir, 'laser_filters.yaml')

    laser_filter_node = Node(
        package='laser_filters',
        executable='scan_to_scan_filter_chain',
        name='scan_filter_chain',
        parameters=[filter_params],
        remappings=[
            ('/scan', '/scan'),
            ('/scan_filtered', '/scan_limpo')
        ]
    )

    return LaunchDescription([
        laser_filter_node
    ])
