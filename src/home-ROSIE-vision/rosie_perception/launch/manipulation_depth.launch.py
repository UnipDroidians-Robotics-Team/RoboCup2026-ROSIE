"""Nuvem de pontos leve para a manipulação (garra), mandada pelo Wi-Fi.

A manipulação roda no NUC e precisa dos pontos da câmera para achar a altura
da mesa/prateleira e dos objetos. A nuvem inteira da RealSense não passa pelo
Wi-Fi, então este launch sobe uma segunda cópia do depth_obstacles_node (o
mesmo programa da navegação, sem mudar código) com outros parâmetros:
1 ponto por cm³, até 2,5 m, 3 vezes por segundo, em
/rosie/manipulation/depth/points (frame da câmera colorida).

Não mexe na percepção nem na nuvem da navegação (/rosie/navigation/depth/*).
Use junto com o perception.launch.py (que já abre a câmera):

  ros2 launch rosie_perception manipulation_depth.launch.py

No NUC, a manipulação lê com cloud_topic:=/rosie/manipulation/depth/points.
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    def arg(name):
        return LaunchConfiguration(name)

    return LaunchDescription([
        DeclareLaunchArgument('max_rate', default_value='3.0',
                              description='Nuvens por segundo (mais = mais Wi-Fi).'),
        DeclareLaunchArgument('voxel_size', default_value='0.01',
                              description='Um ponto por cubo deste tamanho (m).'),
        DeclareLaunchArgument('pixel_stride', default_value='2',
                              description='Usa 1 de cada N pixels em cada direção.'),
        DeclareLaunchArgument('max_depth', default_value='2.5',
                              description='Ignora o que está mais longe (m).'),
        DeclareLaunchArgument('use_sim_time', default_value='false',
                              description='true só no Gazebo.'),
        Node(
            package='rosie_perception', executable='depth_obstacles_node',
            name='manipulation_depth', output='screen',
            parameters=[{
                'depth_topic': '/camera/camera/aligned_depth_to_color/image_raw',
                'info_topic': '/camera/camera/color/camera_info',
                'cloud_topic': '/rosie/manipulation/depth/points',
                # sem classificar pessoas: a manipulação só quer os pontos
                'persons_topic': '/rosie/manipulation/depth/unused_persons',
                'max_rate': ParameterValue(arg('max_rate'), value_type=float),
                'max_image_age': 0.5,
                'pixel_stride': ParameterValue(arg('pixel_stride'), value_type=int),
                'min_depth': 0.2,
                'max_depth': ParameterValue(arg('max_depth'), value_type=float),
                'voxel_size': ParameterValue(arg('voxel_size'), value_type=float),
                'use_sim_time': ParameterValue(arg('use_sim_time'), value_type=bool),
            }],
            # estes nomes são fixos no código: separa dos da navegação
            remappings=[
                ('/rosie/navigation/depth/classified', '/rosie/manipulation/depth/classified'),
                ('/rosie/navigation/depth/status', '/rosie/manipulation/depth/status'),
            ],
        ),
    ])
