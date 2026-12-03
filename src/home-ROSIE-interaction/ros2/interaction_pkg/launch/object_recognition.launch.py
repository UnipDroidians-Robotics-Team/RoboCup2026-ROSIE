"""Select recognition only in the running Interaction node."""
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    return LaunchDescription([
        Node(package="rosie_interaction", executable="procedure_request",
             arguments=["object_recognition"], output="screen"),
    ])
