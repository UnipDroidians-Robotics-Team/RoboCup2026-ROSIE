"""ROS event adapter for the shared microphone, with a short arming lease."""
import json
import os
import threading
import time
from pathlib import Path

from .doorbell_audio import DoorbellDetector, Yamnet


class DoorbellBranch:
    def __init__(self, node, model):
        from std_msgs.msg import String
        self.node = node
        self.lock = threading.Lock()
        self.token, self.expires = '', 0.0
        self.publisher = node.create_publisher(String, '/rosie/interaction/doorbell', 1)
        self.detector = DoorbellDetector(
            model, lambda event: self.publisher.publish(String(data=json.dumps(event))),
            node.get_logger().warning,
            threshold=float(os.environ.get('ROSIE_DOORBELL_THRESHOLD', '0.5')),
            hits=int(os.environ.get('ROSIE_DOORBELL_HITS', '2')))
        self.subscription = node.create_subscription(
            String, '/rosie/interaction/doorbell_window', self.arm, 1)

    def arm(self, msg):
        with self.lock:
            self.token = str(msg.data)
            self.expires = time.monotonic() + 2.0

    def feed(self, pcm):
        now = time.monotonic()
        with self.lock:
            token = self.token if now < self.expires else ''
        # Suppress self-produced sounds independently of speech classification.
        with self.node.speaking_lock:
            if self.node.speaking_event.is_set() or now < self.node.block_until:
                token = ''
        self.detector.feed(pcm, token)

    def close(self):
        self.detector.close()


def create_doorbell_branch(node):
    if os.environ.get('ROSIE_DOORBELL_ENABLED', '0').lower() not in ('1', 'true', 'yes'):
        return None
    model = Path(os.environ.get('ROSIE_YAMNET_MODEL', str(
        Path.home() / 'ROSIE/src/home-ROSIE-interaction/external/rosie-yamnet/yamnet.tflite'))).expanduser()
    try:
        if not model.is_file():
            raise FileNotFoundError(model)
        branch = DoorbellBranch(node, Yamnet(model))
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        node.get_logger().warning(
            f'YAMNet unavailable; speech remains active: {exc}. '
            'Run tools/install_yamnet.sh in home-ROSIE-interaction.')
        return None
    node.get_logger().info(
        'YAMNet ready on NUC; independent audio branch, armed only while Human waits for a guest')
    return branch
