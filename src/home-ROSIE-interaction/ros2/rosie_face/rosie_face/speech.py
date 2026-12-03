"""Approximate mouth poses from text; only the TTS Bool controls speaking."""
from collections import deque
import unicodedata


FALLBACK_POSES = ('A', 'M', 'E', 'M', 'O', 'M')
POSE_SECONDS = .12


def text_poses(text):
    poses = []
    for char in unicodedata.normalize('NFD', text.lower()):
        if char == 'a':
            poses.extend(('A', 'M'))
        elif char in 'ei':
            poses.extend(('E', 'M'))
        elif char in 'ou':
            poses.extend(('O', 'M'))
        elif char in 'bmp':
            poses.append('M')
        elif char in 'fv':
            poses.append('F')
        elif char.isspace() or char in ',.!?;:':
            poses.append('REST')
    return tuple(poses) if any(p in ('A', 'E', 'O', 'F') for p in poses) else FALLBACK_POSES


class SpeechAnimation:
    def __init__(self):
        self.speaking = False
        self.started = 0.
        self.pending = deque(maxlen=10)
        self.poses = None

    def request(self, text):
        if not isinstance(text, str) or not text.strip():
            return
        poses = text_poses(text)
        # Callbacks from different topics can arrive in either order.
        if self.speaking and self.poses is None:
            self.poses = poses
        else:
            self.pending.append(poses)

    def set_speaking(self, speaking, now):
        if speaking and not self.speaking:
            self.started = now
            self.poses = self.pending.popleft() if self.pending else None
        elif not speaking:
            self.poses = None
        self.speaking = bool(speaking)

    def mouth_shape(self, now):
        if not self.speaking:
            return 'REST'
        poses = self.poses or FALLBACK_POSES
        return poses[int(max(0., now-self.started) / POSE_SECONDS) % len(poses)]
