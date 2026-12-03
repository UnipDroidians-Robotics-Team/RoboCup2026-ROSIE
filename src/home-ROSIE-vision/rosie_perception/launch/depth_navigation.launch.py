"""Camera/depth navigation without loading YOLO or face models."""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('camera', default_value='true',
                              description='False if the RealSense driver already runs.'),
        DeclareLaunchArgument('color_profile', default_value='1280x720x15',
                              description='RealSense color profile WxHxFPS.'),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(PathJoinSubstitution([
                FindPackageShare('realsense2_camera'), 'launch', 'rs_launch.py'])),
            launch_arguments={
                'align_depth.enable': 'true',
                'rgb_camera.color_profile': LaunchConfiguration('color_profile'),
                'depth_module.depth_profile': '640x480x15',
            }.items(),
            condition=IfCondition(LaunchConfiguration('camera'))),
        Node(package='rosie_perception', executable='depth_obstacles_node',
             name='depth_obstacles', output='screen',
             parameters=[PathJoinSubstitution([
                 FindPackageShare('rosie_perception'), 'config', 'depth_navigation.yaml'])]),
    ])
