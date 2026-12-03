"""MoveIt para o braco direito da ROSIE.

Rode depois do robo (simulado ou real) ja estar publicando /joint_states e
com o openarm_right_arm_controller ativo. No Gazebo:

  ros2 launch launch_rosie gazebo.launch.py
  ros2 launch rosie_moveit_config move_group.launch.py

O gazebo_manipulation.launch.py (launch_rosie) ja sobe este launch sozinho.

O RViz com o painel MotionPlanning abre junto (rviz:=false para nao abrir).
No braco real, o real_arm.launch.py (rosie_arm_bridge) sobe este launch com
os limites do braco real (joint_limits:=<arquivo gerado>) e o modelo com as
medidas do braco real (urdf:=<arquivo gerado>).
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from moveit_configs_utils import MoveItConfigsBuilder


def build_moveit_config(joint_limits='config/joint_limits.yaml', urdf=''):
    urdf_path = urdf or os.path.join(
        get_package_share_directory('rosie_moveit_config'),
        'urdf', 'rosie_full.urdf',
    )
    return (
        MoveItConfigsBuilder('rosie', package_name='rosie_moveit_config')
        .robot_description(file_path=urdf_path)
        .robot_description_semantic(file_path='config/rosie.srdf')
        .robot_description_kinematics(file_path='config/kinematics.yaml')
        .joint_limits(file_path=joint_limits)
        .trajectory_execution(file_path='config/moveit_controllers.yaml')
        .planning_pipelines(pipelines=['ompl'], default_planning_pipeline='ompl')
        .planning_scene_monitor(
            publish_robot_description=False,
            publish_robot_description_semantic=True,
        )
        .to_moveit_configs()
    )


def launch_setup(context):
    moveit_config = build_moveit_config(LaunchConfiguration('joint_limits').perform(context),
                                        LaunchConfiguration('urdf').perform(context))
    use_sim_time = LaunchConfiguration('use_sim_time').perform(context) == 'true'
    rviz_config = os.path.join(
        get_package_share_directory('rosie_moveit_config'), 'config', 'moveit.rviz'
    )

    move_group = Node(
        package='moveit_ros_move_group',
        executable='move_group',
        output='screen',
        parameters=[
            moveit_config.to_dict(),
            {'use_sim_time': use_sim_time},
        ],
    )

    # LC_NUMERIC=C: com o sistema em portugues o RViz le "0.05" como texto
    # (o separador decimal vira virgula) e o painel do MoveIt nao carrega.
    rviz = Node(
        package='rviz2',
        executable='rviz2',
        name='moveit_rviz',
        output='log',
        additional_env={'LC_NUMERIC': 'C'},
        arguments=['-d', rviz_config],
        parameters=[
            moveit_config.robot_description,
            moveit_config.robot_description_semantic,
            moveit_config.robot_description_kinematics,
            moveit_config.planning_pipelines,
            moveit_config.joint_limits,
            {'use_sim_time': use_sim_time},
        ],
        condition=IfCondition(LaunchConfiguration('rviz')),
    )

    return [move_group, rviz]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument(
            'use_sim_time',
            default_value='true',
            description='true no Gazebo; false no robo real',
        ),
        DeclareLaunchArgument(
            'joint_limits',
            default_value='config/joint_limits.yaml',
            description='Limites de cada junta (no pacote ou caminho completo)',
        ),
        DeclareLaunchArgument(
            'urdf',
            default_value='',
            description='Modelo do robo (caminho completo); vazio = urdf/rosie_full.urdf deste pacote',
        ),
        DeclareLaunchArgument(
            'rviz',
            default_value='true',
            description='Abre o RViz com o painel MotionPlanning',
        ),
        OpaqueFunction(function=launch_setup),
    ])
