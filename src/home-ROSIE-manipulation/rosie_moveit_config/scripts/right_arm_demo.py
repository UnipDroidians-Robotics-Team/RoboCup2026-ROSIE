#!/usr/bin/env python3
"""Teste do braco direito pelo MoveIt (precisa do move_group rodando).

Exemplos:
  ros2 run rosie_moveit_config right_arm_demo.py named ready
  ros2 run rosie_moveit_config right_arm_demo.py pose 0.45 -0.25 0.85
  ros2 run rosie_moveit_config right_arm_demo.py pose 0.1 0.0 0.5 --frame camera_color_optical_frame
  ros2 run rosie_moveit_config right_arm_demo.py gripper open

named:   posicao pronta do SRDF (home, ready)
pose:    leva a base da garra (openarm_right_ee_base_link) ate x y z em metros
         no --frame (padrao base_link); so posicao, a orientacao fica livre
gripper: open/close ou uma forca em N.m em cada dedo (negativo abre, positivo
         fecha), direto no controlador da garra (os dois dedos juntos)
"""
import argparse
import sys
import xml.etree.ElementTree as ET

import rclpy
from geometry_msgs.msg import PoseStamped
from moveit_msgs.action import MoveGroup
from moveit_msgs.msg import (
    BoundingVolume,
    Constraints,
    JointConstraint,
    MoveItErrorCodes,
    PositionConstraint,
)
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import Float64MultiArray, String

GROUP = 'right_arm'
EE_LINK = 'openarm_right_ee_base_link'
GRIPPER_TOPIC = '/openarm_right_gripper_controller/commands'
# Forca (N.m) em cada dedo: a garra do Gazebo e comandada por forca
GRIPPER = {'open': -0.15, 'close': 1.2}


class RightArmDemo(Node):
    def __init__(self):
        super().__init__('right_arm_demo')
        self.client = ActionClient(self, MoveGroup, 'move_action')

    def named_constraints(self, name):
        """Le a posicao pronta do SRDF publicado pelo move_group."""
        qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        received = []
        self.create_subscription(
            String, '/robot_description_semantic',
            lambda msg: received.append(msg.data), qos,
        )
        while rclpy.ok() and not received:
            rclpy.spin_once(self, timeout_sec=0.5)
        for state in ET.fromstring(received[0]).iter('group_state'):
            if state.get('name') == name and state.get('group') == GROUP:
                c = Constraints()
                for joint in state.iter('joint'):
                    c.joint_constraints.append(JointConstraint(
                        joint_name=joint.get('name'),
                        position=float(joint.get('value')),
                        tolerance_above=0.01, tolerance_below=0.01, weight=1.0,
                    ))
                return c
        raise SystemExit(f'Posicao "{name}" nao existe no SRDF para {GROUP}')

    def pose_constraints(self, x, y, z, frame):
        region = BoundingVolume()
        region.primitives.append(SolidPrimitive(type=SolidPrimitive.SPHERE, dimensions=[0.01]))
        target = PoseStamped()
        target.header.frame_id = frame
        target.pose.position.x, target.pose.position.y, target.pose.position.z = x, y, z
        target.pose.orientation.w = 1.0
        region.primitive_poses.append(target.pose)
        c = Constraints()
        c.position_constraints.append(PositionConstraint(
            header=target.header, link_name=EE_LINK,
            constraint_region=region, weight=1.0,
        ))
        return c

    def move(self, constraints):
        goal = MoveGroup.Goal()
        req = goal.request
        req.group_name = GROUP
        req.num_planning_attempts = 5
        req.allowed_planning_time = 5.0
        req.max_velocity_scaling_factor = 0.3
        req.max_acceleration_scaling_factor = 0.3
        req.start_state.is_diff = True
        req.goal_constraints.append(constraints)
        goal.planning_options.plan_only = False

        if not self.client.wait_for_server(timeout_sec=30.0):
            raise SystemExit('move_group nao respondeu (o launch do MoveIt esta rodando?)')
        sent = self.client.send_goal_async(goal)
        rclpy.spin_until_future_complete(self, sent)
        handle = sent.result()
        if not handle.accepted:
            raise SystemExit('Pedido recusado pelo move_group')
        done = handle.get_result_async()
        rclpy.spin_until_future_complete(self, done)
        code = done.result().result.error_code.val
        if code == MoveItErrorCodes.SUCCESS:
            self.get_logger().info('Movimento concluido')
            return True
        names = {v: k for k, v in vars(MoveItErrorCodes).items() if isinstance(v, int)}
        self.get_logger().error(f'Falhou: {names.get(code, code)}')
        return False

    def gripper(self, value):
        pub = self.create_publisher(Float64MultiArray, GRIPPER_TOPIC, 10)
        while rclpy.ok() and pub.get_subscription_count() == 0:
            rclpy.spin_once(self, timeout_sec=0.2)
        pub.publish(Float64MultiArray(data=[value, value]))   # um valor por dedo
        rclpy.spin_once(self, timeout_sec=0.5)
        self.get_logger().info(f'Garra -> {value:.2f} N.m em cada dedo')
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)
    p_named = sub.add_parser('named')
    p_named.add_argument('name')
    p_pose = sub.add_parser('pose')
    p_pose.add_argument('x', type=float)
    p_pose.add_argument('y', type=float)
    p_pose.add_argument('z', type=float)
    p_pose.add_argument('--frame', default='base_link')
    p_grip = sub.add_parser('gripper')
    p_grip.add_argument('value')
    args = parser.parse_args(rclpy.utilities.remove_ros_args(sys.argv)[1:])

    rclpy.init()
    node = RightArmDemo()
    try:
        if args.cmd == 'named':
            ok = node.move(node.named_constraints(args.name))
        elif args.cmd == 'pose':
            ok = node.move(node.pose_constraints(args.x, args.y, args.z, args.frame))
        else:
            ok = node.gripper(GRIPPER[args.value] if args.value in GRIPPER else float(args.value))
    finally:
        node.destroy_node()
        rclpy.shutdown()
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
