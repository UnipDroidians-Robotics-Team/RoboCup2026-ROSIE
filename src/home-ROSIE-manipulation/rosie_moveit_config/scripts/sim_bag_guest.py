#!/usr/bin/env python3
"""Convidado de mentira para a bolsa no Gazebo (teste do receive_bag/place_bag).

No Gazebo nao tem ninguem para dar a bolsa ao robo. Este programa faz o papel
da pessoa, ouvindo o que o robo fala (/rosie/interaction/say, o mesmo topico
que a voz da Interaction le):
  "... Please put the bag handle in my gripper."  -> cria a bolsa com a alca
      entre os dedos abertos, sem peso (a pessoa esta segurando)
  "Thank you. You can let go of the bag."         -> liga o peso da bolsa (a
      pessoa soltou): ela fica pendurada na garra
  "I could not hold the bag ..."                  -> tira a bolsa do mundo

Precisa: Gazebo com o plugin gazebo_ros_properties no mundo (o rosie_bag.world
tem) e o robo. Sobe junto no bag_sim.launch.py; sozinho:

  ros2 run rosie_moveit_config sim_bag_guest.py --ros-args -p use_sim_time:=true

A bolsa: corpo de 26 x 10 x 24 cm, alca deitada, atravessada na frente da
garra (para os dedos fecharem de cima para baixo: bag_grip vertical), presa
por duas tiras, 0,5 kg. A alca e uma barra achatada de 4 cm de altura: com uma
alca redonda de 3 cm, a garra de pinca do simulador espremia a bolsa para fora
(ela flutua sem ninguem segurando). A bolsa tem um pouco de amortecimento
(velocity_decay 0,02: o Gazebo tira essa fracao da velocidade a cada passo de
1 ms; acima de 1 a fisica "explode" e o gzserver fecha). A posicao vem do TF
(odom -> base da garra); no Gazebo o odom comeca no mesmo lugar do mundo.
"""
import math
import time

import numpy as np
import rclpy
from gazebo_msgs.srv import DeleteEntity, SetLinkProperties, SpawnEntity
from geometry_msgs.msg import Pose
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.time import Time
from std_msgs.msg import String
from tf2_ros import Buffer, TransformListener

from pick_object import EE_LINK, ODOM, grasp_offset, tf_matrix

NAME = 'bag'
MASS = 0.5
# alca: altura (direcao em que os dedos fecham), fundo e comprimento
HANDLE = (0.04, 0.02, 0.12)
# corpo da bolsa: largura (ao longo da alca), fundo e altura
BODY = (0.26, 0.10, 0.24)
STRAP_LENGTH = 0.10
# inercia de uma caixa com a massa toda no corpo (no modelo: x = fundo, y =
# largura ao longo da alca, z = altura)
IXX = MASS * (BODY[0] ** 2 + BODY[2] ** 2) / 12
IYY = MASS * (BODY[1] ** 2 + BODY[2] ** 2) / 12
IZZ = MASS * (BODY[0] ** 2 + BODY[1] ** 2) / 12
COM_Z = -(STRAP_LENGTH + BODY[2] / 2)

# Modelo: origem no meio da alca; x = para onde a garra aponta (no chao), y = ao
# longo da alca, z = para cima. Sem gravidade ate a pessoa soltar.
SDF = f'''<?xml version="1.0"?>
<sdf version="1.6">
  <model name="{NAME}">
    <link name="link">
      <gravity>false</gravity>
      <velocity_decay><linear>0.02</linear><angular>0.05</angular></velocity_decay>
      <inertial>
        <pose>0 0 {COM_Z:.3f} 0 0 0</pose>
        <mass>{MASS}</mass>
        <inertia><ixx>{IXX:.5f}</ixx><iyy>{IYY:.5f}</iyy><izz>{IZZ:.5f}</izz><ixy>0</ixy><ixz>0</ixz><iyz>0</iyz></inertia>
      </inertial>
      <collision name="handle">
        <geometry><box><size>{HANDLE[1]} {HANDLE[2]} {HANDLE[0]}</size></box></geometry>
        <surface><friction><ode><mu>2.0</mu><mu2>2.0</mu2></ode></friction></surface>
      </collision>
      <visual name="handle">
        <geometry><box><size>{HANDLE[1]} {HANDLE[2]} {HANDLE[0]}</size></box></geometry>
        <material><ambient>0.15 0.1 0.05 1</ambient><diffuse>0.15 0.1 0.05 1</diffuse></material></visual>
      <collision name="strap_left"><pose>0 0.065 {-STRAP_LENGTH / 2:.3f} 0 0 0</pose>
        <geometry><box><size>0.02 0.01 {STRAP_LENGTH}</size></box></geometry></collision>
      <visual name="strap_left"><pose>0 0.065 {-STRAP_LENGTH / 2:.3f} 0 0 0</pose>
        <geometry><box><size>0.02 0.01 {STRAP_LENGTH}</size></box></geometry>
        <material><ambient>0.15 0.1 0.05 1</ambient><diffuse>0.15 0.1 0.05 1</diffuse></material></visual>
      <collision name="strap_right"><pose>0 -0.065 {-STRAP_LENGTH / 2:.3f} 0 0 0</pose>
        <geometry><box><size>0.02 0.01 {STRAP_LENGTH}</size></box></geometry></collision>
      <visual name="strap_right"><pose>0 -0.065 {-STRAP_LENGTH / 2:.3f} 0 0 0</pose>
        <geometry><box><size>0.02 0.01 {STRAP_LENGTH}</size></box></geometry>
        <material><ambient>0.15 0.1 0.05 1</ambient><diffuse>0.15 0.1 0.05 1</diffuse></material></visual>
      <collision name="body"><pose>0 0 {COM_Z:.3f} 0 0 0</pose>
        <geometry><box><size>{BODY[1]} {BODY[0]} {BODY[2]}</size></box></geometry></collision>
      <visual name="body"><pose>0 0 {COM_Z:.3f} 0 0 0</pose>
        <geometry><box><size>{BODY[1]} {BODY[0]} {BODY[2]}</size></box></geometry>
        <material><ambient>0.7 0.15 0.15 1</ambient><diffuse>0.7 0.15 0.15 1</diffuse></material></visual>
    </link>
  </model>
</sdf>
'''


class BagGuest(Node):
    def __init__(self):
        super().__init__('sim_bag_guest')
        self.declare_parameter('say_topic', '/rosie/interaction/say')
        group = ReentrantCallbackGroup()
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.spawn = self.create_client(SpawnEntity, '/spawn_entity', callback_group=group)
        self.delete = self.create_client(DeleteEntity, '/delete_entity', callback_group=group)
        self.props = self.create_client(SetLinkProperties, '/set_link_properties', callback_group=group)
        topic = str(self.get_parameter('say_topic').value)
        self.create_subscription(String, topic, self.on_say, 10, callback_group=group)
        self.get_logger().info(f'convidado de mentira pronto: ouvindo o robo em {topic}')

    def call(self, client, req, timeout=10.0):
        if not client.wait_for_service(timeout_sec=5.0):
            self.get_logger().error(f'{client.srv_name} nao responde (Gazebo/plugin?)')
            return None
        future = client.call_async(req)
        start = time.time()
        while not future.done() and time.time() - start < timeout:
            time.sleep(0.02)
        return future.result() if future.done() else None

    def on_say(self, msg):
        text = msg.data.lower()
        if 'bag handle in my gripper' in text:
            time.sleep(0.5)  # a pessoa leva a alca ate a garra
            self.put_bag()
        elif 'let go of the bag' in text:
            self.let_go()
        elif 'could not hold the bag' in text:
            self.remove_bag()

    def put_bag(self):
        try:
            m = tf_matrix(self.tf_buffer.lookup_transform(ODOM, EE_LINK, Time()))
        except Exception as exc:
            self.get_logger().error(f'sem o TF da garra: {exc}')
            return
        p = -m[:3, 2]  # para onde os dedos apontam
        grip = m[:3, 3] + grasp_offset(HANDLE[0] / 2) * p
        yaw = math.atan2(p[1], p[0])
        self.remove_bag(quiet=True)
        req = SpawnEntity.Request(name=NAME, xml=SDF, reference_frame='world')
        req.initial_pose = Pose()
        req.initial_pose.position.x, req.initial_pose.position.y, req.initial_pose.position.z = map(float, grip)
        req.initial_pose.orientation.z, req.initial_pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
        res = self.call(self.spawn, req)
        ok = res is not None and res.success
        self.get_logger().info(
            f'bolsa {"posta" if ok else "NAO posta"} com a alca em {np.round(grip, 3)} (dedos apontando '
            f'{math.degrees(yaw):+.0f} graus)' + ('' if ok else f': {getattr(res, "status_message", "")}'))

    def let_go(self):
        req = SetLinkProperties.Request(link_name=f'{NAME}::link', gravity_mode=True, mass=MASS,
                                        ixx=IXX, iyy=IYY, izz=IZZ, ixy=0.0, ixz=0.0, iyz=0.0)
        req.com.position.z = COM_Z
        req.com.orientation.w = 1.0
        res = self.call(self.props, req)
        ok = res is not None and res.success
        self.get_logger().info('soltei a bolsa (peso ligado)' if ok else 'NAO consegui ligar o peso da bolsa')

    def remove_bag(self, quiet=False):
        res = self.call(self.delete, DeleteEntity.Request(name=NAME), timeout=5.0)
        if not quiet:
            self.get_logger().info('bolsa tirada do mundo' if res is not None and res.success else 'nao tinha bolsa')


def main():
    rclpy.init()
    node = BagGuest()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
