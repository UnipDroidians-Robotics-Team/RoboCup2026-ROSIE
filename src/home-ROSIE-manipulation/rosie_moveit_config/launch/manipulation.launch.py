"""MoveIt + servidor de pedidos do braco direito.

O servidor atende as acoes /rosie/manipulation/pick_object,
/rosie/manipulation/place_object, /rosie/manipulation/pick_and_place e
/rosie/manipulation.

Rode depois do robo (simulado ou real) ja estar publicando /joint_states e
com o openarm_right_arm_controller ativo. A visao (rosie_perception) tambem
precisa estar rodando para pick e place.

  ros2 launch rosie_moveit_config manipulation.launch.py                       # Gazebo
  ros2 launch rosie_moveit_config manipulation.launch.py use_sim_time:=false   # robo real

O gazebo_manipulation.launch.py (launch_rosie) ja sobe este launch sozinho.
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    pkg = get_package_share_directory('rosie_moveit_config')
    use_sim_time = LaunchConfiguration('use_sim_time')

    move_group = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(pkg, 'launch', 'move_group.launch.py')),
        launch_arguments={
            'use_sim_time': use_sim_time,
            'rviz': LaunchConfiguration('rviz'),
        }.items(),
    )

    server = Node(
        package='rosie_moveit_config',
        executable='manipulation_server.py',
        name='manipulation_server',
        output='screen',
        parameters=[{
            'use_sim_time': ParameterValue(use_sim_time, value_type=bool),
            'handover_timeout': ParameterValue(
                LaunchConfiguration('handover_timeout'), value_type=float),
        }],
    )

    return LaunchDescription([
        DeclareLaunchArgument(
            'use_sim_time', default_value='true',
            description='true no Gazebo; false no robo real'),
        DeclareLaunchArgument(
            'rviz', default_value='false',
            description='Abre o RViz com o painel MotionPlanning'),
        DeclareLaunchArgument(
            'handover_timeout', default_value='10.0',
            description='Segundos esperando a pessoa puxar o objeto antes de soltar'),
        move_group,
        server,
    ])
