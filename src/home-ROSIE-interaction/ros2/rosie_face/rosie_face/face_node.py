#!/usr/bin/env python3
import json
import math
import random
import threading
import time

import pygame
from pygame import gfxdraw
import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
from std_msgs.msg import Bool, String, Int32
from rosie_face.gaze import GazeSelector
from rosie_face.speech import SpeechAnimation

BG = (30, 39, 52)
CYAN = (46, 235, 215)
DARK = (13, 22, 32)

VW, VH = 800.0, 600.0


def aa_circle(surface, x, y, r, color):
    gfxdraw.filled_circle(surface, int(x), int(y), int(r), color)
    gfxdraw.aacircle(surface, int(x), int(y), int(r), color)


def bezier(surface, p0, p1, p2, width, color, steps=90):
    radius = max(1, int(width / 2))
    for i in range(steps + 1):
        t = i / steps
        x = (1-t)**2*p0[0] + 2*(1-t)*t*p1[0] + t*t*p2[0]
        y = (1-t)**2*p0[1] + 2*(1-t)*t*p1[1] + t*t*p2[1]
        aa_circle(surface, x, y, radius, color)


class FaceNode(Node):
    def __init__(self, **kwargs):
        super().__init__('rosie_face', **kwargs)
        self.declare_parameter('fullscreen', True)
        self.declare_parameter('width', 800)
        self.declare_parameter('height', 600)
        self.declare_parameter('fps', 30)
        self.declare_parameter('face_scale', 2.0)
        self.declare_parameter('gaze_timeout_seconds', 1.2)
        self.declare_parameter('gaze_smoothing', 0.12)
        self.declare_parameter('idle_enabled', False)
        self.declare_parameter('observation_timeout_seconds', .8)
        self.declare_parameter('require_synchronized_clock', False)
        self.declare_parameter('invert_gaze_x', True)
        self.declare_parameter('invert_gaze_y', True)
        self.declare_parameter('eyes_topic', '/rosie/vision/eyes_target')
        self.declare_parameter('persons_topic', '/rosie/vision/persons')
        self.declare_parameter('selected_id_topic', '/rosie/vision/selected_person_id')
        self.declare_parameter('say_topic', '/rosie/interaction/say')
        self.declare_parameter('say_timed_topic', '/rosie/interaction/say_timed')
        self.declare_parameter('speaking_topic', '/rosie/interaction/speaking')
        self.declare_parameter('blink_min_seconds', 2.8)
        self.declare_parameter('blink_max_seconds', 6.0)

        self.fullscreen = bool(self.get_parameter('fullscreen').value)
        self.width = int(self.get_parameter('width').value)
        self.height = int(self.get_parameter('height').value)
        self.fps = int(self.get_parameter('fps').value)
        self.face_scale = float(self.get_parameter('face_scale').value)
        self.gaze_timeout = float(self.get_parameter('gaze_timeout_seconds').value)
        self.smoothing = float(self.get_parameter('gaze_smoothing').value)
        self.idle_enabled = bool(self.get_parameter('idle_enabled').value)
        self.blink_min = float(self.get_parameter('blink_min_seconds').value)
        self.blink_max = float(self.get_parameter('blink_max_seconds').value)
        if (self.width < 100 or self.height < 100 or not 1 <= self.fps <= 120 or
                not math.isfinite(self.face_scale) or not 0 < self.face_scale <= 2.0 or
                not all(math.isfinite(v) for v in (self.gaze_timeout, self.smoothing, self.blink_min, self.blink_max)) or
                self.gaze_timeout <= 0 or not 0 < self.smoothing <= 1 or not 0 < self.blink_min <= self.blink_max):
            raise ValueError('Invalid display, smoothing or timing settings')
        self.selector = GazeSelector(
            timeout=float(self.get_parameter('observation_timeout_seconds').value),
            invert_x=bool(self.get_parameter('invert_gaze_x').value),
            invert_y=bool(self.get_parameter('invert_gaze_y').value),
            require_synchronized_clock=bool(self.get_parameter('require_synchronized_clock').value))

        self.lock = threading.Lock()
        self.gaze_target = [0.0, 0.0]
        self.gaze = [0.0, 0.0]
        self.last_gaze_msg = 0.0
        self.speech = SpeechAnimation()

        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
        self.sub_eyes = self.create_subscription(String, self.get_parameter('eyes_topic').value, self.on_eyes, qos)
        self.sub_persons = self.create_subscription(String, self.get_parameter('persons_topic').value, self.on_persons, qos)
        self.sub_selected = self.create_subscription(
            Int32, self.get_parameter('selected_id_topic').value, self.on_selected,
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.sub_say = self.create_subscription(
            String, self.get_parameter('say_topic').value, self.on_say, 10)
        self.sub_say_timed = self.create_subscription(
            String, self.get_parameter('say_timed_topic').value, self.on_say_timed, 10)
        self.sub_speaking = self.create_subscription(
            Bool, self.get_parameter('speaking_topic').value, self.on_speaking, 10)

        self.next_idle_change = time.monotonic() + random.uniform(2.0, 4.0)
        self.idle_target = [0.0, 0.0]
        self.next_blink = time.monotonic() + random.uniform(self.blink_min, self.blink_max)
        self.blink_started = None
        self.running = True

    @staticmethod
    def _json(msg):
        try:
            return json.loads(msg.data)
        except (ValueError, TypeError):
            return None

    def on_eyes(self, msg):
        with self.lock:
            self.selector.set_eyes(self._json(msg), time.monotonic())

    def on_persons(self, msg):
        with self.lock:
            self.selector.set_frame(self._json(msg), time.monotonic())

    def on_selected(self, msg):
        with self.lock:
            if msg.data != self.selector.selected_id:
                self.last_gaze_msg = 0.
            self.selector.set_selected(msg.data)

    def on_speaking(self, msg: Bool):
        with self.lock:
            self.speech.set_speaking(msg.data, time.monotonic())

    def on_say(self, msg: String):
        with self.lock:
            self.speech.request(msg.data)

    def on_say_timed(self, msg: String):
        payload = self._json(msg)
        if (not isinstance(payload, dict) or
                not isinstance(payload.get('text'), str) or
                not isinstance(payload.get('request_id'), str)):
            return
        with self.lock:
            self.speech.request(payload['text'])

    def _blink_scale(self, now):
        if self.blink_started is None and now >= self.next_blink:
            self.blink_started = now

        if self.blink_started is None:
            return 1.0

        elapsed = now - self.blink_started
        duration = 0.16
        if elapsed >= duration:
            self.blink_started = None
            self.next_blink = now + random.uniform(self.blink_min, self.blink_max)
            return 1.0

        # fecha ate o meio e abre depois
        phase = elapsed / duration
        openness = abs(phase * 2.0 - 1.0)
        return max(0.08, openness)

    def _update_gaze(self, now):
        with self.lock:
            observation = self.selector.target(self.get_clock().now().nanoseconds/1e9, now)
            if observation is not None:
                self.gaze_target = [observation.x, observation.y]
                self.last_gaze_msg = now
            fresh = (now - self.last_gaze_msg) <= self.gaze_timeout
            target = list(self.gaze_target)

        if not fresh and self.idle_enabled:
            if now >= self.next_idle_change:
                self.idle_target = [random.uniform(-0.35, 0.35), random.uniform(-0.18, 0.18)]
                self.next_idle_change = now + random.uniform(1.8, 4.0)
            target = self.idle_target
        elif not fresh:
            target = [0.0, 0.0]

        self.gaze[0] += (target[0] - self.gaze[0]) * self.smoothing
        self.gaze[1] += (target[1] - self.gaze[1]) * self.smoothing

    @staticmethod
    def _scale(surface):
        w, h = surface.get_size()
        return min(w / VW, h / VH), w * 0.5, h * 0.5

    def _p(self, surface, x, y):
        s, cx, cy = self._scale(surface)
        return cx + (x - VW/2) * s, cy + (y - VH/2) * s

    def _draw_eye(self, surface, center_x, center_y, gaze_x, gaze_y, blink, s):
        cx, cy = self._p(surface, center_x, center_y)
        eye_w = 112 * s
        eye_h = max(7 * s, 122 * s * blink)
        rect = pygame.Rect(cx - eye_w/2, cy - eye_h/2, eye_w, eye_h)
        pygame.draw.ellipse(surface, CYAN, rect)

        if blink > 0.28:
            pupil_dx = gaze_x * 25 * s
            pupil_dy = -gaze_y * 20 * s
            pupil_r = 23 * s
            aa_circle(surface, cx + pupil_dx, cy + pupil_dy, pupil_r, DARK)
            # pequeno brilho para dar mais vida
            aa_circle(surface, cx + pupil_dx - 7*s, cy + pupil_dy - 7*s, 5*s, CYAN)

    def _draw_mouth(self, surface, shape, speaking, s):
        feature_scale = s / self._scale(surface)[0]
        # Keep open vowels clear of the enlarged eyes, with room below the mouth.
        cx, cy = self._p(surface, 400, 420 + 25 * (feature_scale - 1))

        if not speaking or shape == 'REST':
            p0 = (cx-75*s, cy-10*s)
            p1 = (cx, cy+32*s)
            p2 = (cx+75*s, cy-10*s)
            bezier(surface, p0, p1, p2, 22*s, CYAN)
            return

        if shape == 'M':
            pygame.draw.line(surface, CYAN, (cx-62*s, cy), (cx+62*s, cy), max(4, int(18*s)))
            return

        if shape == 'F':
            rect = pygame.Rect(cx-58*s, cy-13*s, 116*s, 26*s)
            pygame.draw.ellipse(surface, CYAN, rect)
            inner = pygame.Rect(cx-47*s, cy-6*s, 94*s, 12*s)
            pygame.draw.ellipse(surface, DARK, inner)
            return

        if shape == 'O':
            outer = pygame.Rect(cx-45*s, cy-52*s, 90*s, 104*s)
            pygame.draw.ellipse(surface, CYAN, outer)
            inner = pygame.Rect(cx-25*s, cy-34*s, 50*s, 68*s)
            pygame.draw.ellipse(surface, DARK, inner)
            return

        if shape == 'A':
            outer = pygame.Rect(cx-69*s, cy-50*s, 138*s, 100*s)
            pygame.draw.ellipse(surface, CYAN, outer)
            inner = pygame.Rect(cx-51*s, cy-32*s, 102*s, 64*s)
            pygame.draw.ellipse(surface, DARK, inner)
            return

        # E / demais fonemas: boca mais larga que alta
        outer = pygame.Rect(cx-78*s, cy-35*s, 156*s, 70*s)
        pygame.draw.ellipse(surface, CYAN, outer)
        inner = pygame.Rect(cx-61*s, cy-20*s, 122*s, 40*s)
        pygame.draw.ellipse(surface, DARK, inner)

    def draw(self, surface):
        now = time.monotonic()
        self._update_gaze(now)
        blink = self._blink_scale(now)
        with self.lock:
            speaking = self.speech.speaking
            mouth_shape = self.speech.mouth_shape(now)

        surface.fill(BG)
        s, _, _ = self._scale(surface)
        s *= self.face_scale
        self._draw_eye(surface, 245, 245, self.gaze[0], self.gaze[1], blink, s)
        self._draw_eye(surface, 555, 245, self.gaze[0], self.gaze[1], blink, s)
        self._draw_mouth(surface, mouth_shape, speaking, s)

    def run_ui(self):
        pygame.display.init()
        pygame.display.set_caption('Rosie Face')
        flags = pygame.FULLSCREEN if self.fullscreen else pygame.RESIZABLE
        size = (0, 0) if self.fullscreen else (self.width, self.height)
        screen = pygame.display.set_mode(size, flags)
        pygame.mouse.set_visible(False)
        clock = pygame.time.Clock()

        while rclpy.ok() and self.running:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.running = False
                elif event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_q):
                    self.running = False

            self.draw(screen)
            pygame.display.flip()
            clock.tick(self.fps)

        pygame.quit()


def main(args=None):
    rclpy.init(args=args)
    node = FaceNode()
    def spin():
        try:
            rclpy.spin(node)
        except ExternalShutdownException:
            pass

    spin_thread = threading.Thread(target=spin, daemon=True)
    spin_thread.start()
    try:
        node.run_ui()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.running = False
        rclpy.try_shutdown()
        spin_thread.join(timeout=2.0)
        pygame.quit()
        node.destroy_node()


if __name__ == '__main__':
    main()
