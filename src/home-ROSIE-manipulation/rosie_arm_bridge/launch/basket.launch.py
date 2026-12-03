"""Bracos para a cesta, com um comando so: a ponte do Arduino + o arm_sequence (sem MoveIt).

    ros2 launch rosie_arm_bridge basket.launch.py
    ros2 launch rosie_arm_bridge basket.launch.py port:=/dev/serial/by-id/<outro>

Nao precisa do "arm_jog enable": o primeiro pedido libera os ombros sozinho (auto_enable).
O Arduino SUPOE os ombros no home ao liberar, entao eles precisam estar la antes do
primeiro pedido (pick_basket, close_basket ou release_basket). Pedido do Joao em 2026-11-28.
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

# Arduino dos dois bracos ligado no PC em 2026-11-28 (chip CH340). Outro Arduino: port:=
PORT = '/dev/serial/by-path/pci-0000:00:14.0-usb-0:7.4:1.0-port0'


def generate_launch_description():
    config = LaunchConfiguration('config')
    return LaunchDescription([
        DeclareLaunchArgument('port', default_value=PORT, description='porta do Arduino dos bracos'),
        DeclareLaunchArgument('config', default_value='both_arms', description='yaml da ponte'),
        DeclareLaunchArgument('auto_enable', default_value='true',
                              description='o primeiro pedido libera os ombros sozinho'),
        Node(package='rosie_arm_bridge', executable='arm_bridge', name='arm_bridge', output='screen',
             parameters=[{'config': config, 'port': LaunchConfiguration('port')}]),
        Node(package='rosie_arm_bridge', executable='arm_sequence', name='arm_sequence', output='screen',
             parameters=[{'config': config, 'auto_enable': LaunchConfiguration('auto_enable')}]),
    ])
