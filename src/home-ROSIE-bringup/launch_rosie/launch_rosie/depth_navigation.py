"""Local live depth plus shared confirmed geometry and a velocity gate."""
import os

from launch.actions import GroupAction, IncludeLaunchDescription
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PythonExpression
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def depth_rewrites():
    filtered = LaunchConfiguration('use_ground_filter', default='true')
    return {
        'local_costmap.local_costmap.ros__parameters.depth_layer.enabled':
            LaunchConfiguration('use_depth'),
        # use_depth must never silently turn global depth back on.
        'global_costmap.global_costmap.ros__parameters.depth_layer.enabled': 'false',
        'local_costmap.local_costmap.ros__parameters.geometry_layer.enabled': LaunchConfiguration('use_depth'),
        'global_costmap.global_costmap.ros__parameters.geometry_layer.enabled': LaunchConfiguration('use_depth'),
        # Semantic records remain available to actions; geometry owns collision marking.
        'local_costmap.local_costmap.ros__parameters.semantic_layer.enabled': 'false',
        'global_costmap.global_costmap.ros__parameters.semantic_layer.enabled': 'false',
        'local_costmap.local_costmap.ros__parameters.depth_layer.depth_mark.topic':
            PythonExpression(["'/rosie/navigation/depth/filtered' if '", filtered,
                              "'.lower() == 'true' else '/rosie/navigation/depth/points'"]),
    }


def depth_memory_action(share):
    return Node(package='launch_rosie', executable='depth_memory', name='depth_memory',
                condition=IfCondition(LaunchConfiguration('use_depth')),
                parameters=[os.path.join(share, 'params', 'depth_memory.yaml'), {
                    'use_ground_filter': ParameterValue(
                        LaunchConfiguration('use_ground_filter', default='true'), value_type=bool)}],
                output='screen')


def ground_filter_action(share):
    return GroupAction(scoped=True, condition=IfCondition(PythonExpression([
        "'", LaunchConfiguration('use_depth'), "'.lower() == 'true' and '",
        LaunchConfiguration('use_ground_filter', default='true'), "'.lower() == 'true'"
    ])), actions=[IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(share, 'launch', 'ground_filter.launch.py')),
        launch_arguments={
            'params_file': os.path.join(share, 'params', 'ground_filter.yaml'),
            'publish_navigation': 'true', 'rviz': 'false',
        }.items())])
