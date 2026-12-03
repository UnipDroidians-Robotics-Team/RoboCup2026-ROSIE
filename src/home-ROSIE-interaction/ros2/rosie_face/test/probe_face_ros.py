"""Headless Pygame + real ROS topics; isolated domain, no audio/camera/movement."""
import json
import os
import time

assert os.environ.get('ROS_DOMAIN_ID') == '89' and os.environ.get('ROS_LOCALHOST_ONLY') == '1'
os.environ['SDL_VIDEODRIVER'] = 'dummy'
os.environ['SDL_AUDIODRIVER'] = 'dummy'

import pygame
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import QoSProfile, DurabilityPolicy
from std_msgs.msg import Bool, Int32, String

from rosie_face.face_node import FaceNode


def main():
    rclpy.init()
    peer = Node('face_probe')
    selected = peer.create_publisher(Int32, '/rosie/vision/selected_person_id',
                                     QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    selected.publish(Int32(data=1))  # Renderer starts after the selection.
    persons = peer.create_publisher(String, '/rosie/vision/persons', 1)
    eyes = peer.create_publisher(String, '/rosie/vision/eyes_target', 1)
    speaking = peer.create_publisher(Bool, '/rosie/interaction/speaking', 10)
    say = peer.create_publisher(String, '/rosie/interaction/say', 10)
    node = FaceNode(parameter_overrides=[Parameter('fullscreen', value=False)])
    executor = SingleThreadedExecutor()
    executor.add_node(peer)
    executor.add_node(node)
    pygame.display.init()
    screen = pygame.display.set_mode((800, 600))
    mode = ['selected']
    last_messages = []

    def emit():
        if mode[0] == 'stopped_stream':
            return
        if mode[0] == 'frozen':
            persons.publish(last_messages[0])
            eyes.publish(last_messages[1])
            return
        stamp = peer.get_clock().now().to_msg()
        stamp.sec -= 3600  # Pandora and display clocks differ by one hour.
        if mode[0] == 'stale':
            stamp.sec -= 3
        stamp = dict(sec=stamp.sec, nanosec=stamp.nanosec)
        people = []
        for tid, x, distance in ((1, 20, 2.), (2, 80, 1.)):
            people.append(dict(track_id=tid, distance_m=distance, tracking_state='stable',
                               bbox=dict(x1=x-10, x2=x+10, y1=10, y2=90),
                               face=dict(stamp=stamp, frame_id='camera', width=100, height=100,
                                         pixel=dict(x=x, y=20))))
        persons_msg = String(data=json.dumps(dict(stamp=stamp, frame_id='camera',
                                                width=100, height=100, persons=people)))
        persons.publish(persons_msg)
        payload = dict(target_type='person', track_id=1, valid=True, reason='tracking',
                       stamp=stamp, age_s=.05, normalized=dict(x=-.6, y=-.6))
        if mode[0] == 'lost':
            payload.update(valid=False, reason='waiting_identity_or_target', normalized=None)
        elif mode[0] in ('nearest', 'stale'):
            payload.update(target_type=None, track_id=-1, valid=False, reason='no_selection')
        eyes_msg = String(data=json.dumps(payload))
        eyes.publish(eyes_msg)
        last_messages[:] = [persons_msg, eyes_msg]
    peer.create_timer(.1, emit)

    def wait(check, timeout=6.):
        end = time.monotonic()+timeout
        while not check() and time.monotonic() < end:
            executor.spin_once(timeout_sec=.02)
            node.draw(screen)
        assert check(), (node.gaze, node.selector.selected_id, mode[0])

    try:
        wait(lambda: node.selector.selected_id == 1 and node.gaze[0] > .5)
        mode[0] = 'lost'
        wait(lambda: abs(node.gaze[0]) < .02)
        selected.publish(Int32(data=-1))
        mode[0] = 'nearest'
        wait(lambda: node.gaze[0] < -.5)
        mode[0] = 'stale'
        wait(lambda: abs(node.gaze[0]) < .02)
        mode[0] = 'nearest'
        wait(lambda: node.gaze[0] < -.5)
        mode[0] = 'frozen'
        wait(lambda: abs(node.gaze[0]) < .02)
        mode[0] = 'nearest'
        wait(lambda: node.gaze[0] < -.5)
        mode[0] = 'stopped_stream'
        wait(lambda: abs(node.gaze[0]) < .02)
        say.publish(String(data='Olá, eu sou a Rosie!'))
        wait(lambda: bool(node.speech.pending))
        assert not node.speech.speaking
        speaking.publish(Bool(data=True))
        wait(lambda: node.speech.speaking and node.speech.mouth_shape(time.monotonic()) == 'O')
        node.draw(screen)
        opened = pygame.image.tostring(screen.subsurface((200, 370, 400, 180)), 'RGB')
        wait(lambda: node.speech.mouth_shape(time.monotonic()) == 'M')
        node.draw(screen)
        assert opened != pygame.image.tostring(screen.subsurface((200, 370, 400, 180)), 'RGB')
        speaking.publish(Bool(data=False))
        wait(lambda: not node.speech.speaking)
        node.draw(screen)
        assert opened != pygame.image.tostring(screen.subsurface((200, 370, 400, 180)), 'RGB')
        pygame.image.save(screen, '/tmp/rosie_face_smoke.png')
        speaking.publish(Bool(data=True))  # Text can be missed if the face starts late.
        wait(lambda: node.speech.speaking)
        assert node.speech.mouth_shape(time.monotonic()) != 'REST'
        speaking.publish(Bool(data=False))
        wait(lambda: not node.speech.speaking)
        publishers = peer.get_publisher_names_and_types_by_node('rosie_face', '/')
        assert all(topic in ('/rosout', '/parameter_events') for topic, _ in publishers), publishers
        print('PASS: latched selection, selected over nearest, loss without bystander switch, '
              'nearest fallback after stop, stale/frozen/disconnected stream with remote clock offset, '
              'Pygame draw and /rosie/interaction/say + speaking mouth animation.')
    finally:
        executor.shutdown()
        node.destroy_node()
        peer.destroy_node()
        pygame.quit()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
