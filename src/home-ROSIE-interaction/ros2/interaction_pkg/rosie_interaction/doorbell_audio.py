"""Bounded YAMNet audio branch, independent of speech/VAD/Whisper decisions.

The fixed-window MediaPipe YAMNet model takes 15600 mono samples at 16 kHz.
AudioSet indices: tensorflow/models/research/audioset/yamnet/yamnet_class_map.csv.
No microphone, ROS Action, network request or file recording happens here.
"""
import math
import threading
import time
import uuid

SAMPLES = 15600
WINDOW_BYTES = SAMPLES * 2
HOP_BYTES = 7680 * 2  # 480 ms
CLASSES = {349: 'Doorbell', 350: 'Ding-dong'}


class Yamnet:
    def __init__(self, model_path):
        import numpy as np
        from tflite_runtime.interpreter import Interpreter
        self.np = np
        self.interpreter = Interpreter(model_path=str(model_path), num_threads=1)
        self.interpreter.allocate_tensors()
        [self.input] = self.interpreter.get_input_details()
        [self.output] = self.interpreter.get_output_details()
        if (tuple(self.input['shape']) not in ((SAMPLES,), (1, SAMPLES))
                or self.input['dtype'] != np.float32
                or tuple(self.output['shape']) not in ((521,), (1, 521))
                or self.output['dtype'] != np.float32):
            raise ValueError('Expected fixed-window YAMNet: float32, 15600 samples -> 521 scores')

    def __call__(self, pcm):
        samples = self.np.frombuffer(pcm, dtype='<i2').astype(self.np.float32) / 32768.0
        self.interpreter.set_tensor(self.input['index'], samples.reshape(self.input['shape']))
        self.interpreter.invoke()
        scores = self.interpreter.get_tensor(self.output['index']).reshape(-1)
        return {label: float(scores[index]) for index, label in CLASSES.items()}


class DoorbellWindow:
    """Fresh one-shot permission for the current Human guest-wait operation."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.key = None
        self.token = ''
        self.accepted = False
        self.since = 0.0

    def update(self, key):
        if key != self.key:
            self.key = key
            self.token = uuid.uuid4().hex if key is not None else ''
            self.accepted = False
            self.since = self.clock()
        return self.token if not self.accepted else ''

    def accept(self, event):
        if not isinstance(event, dict) or not self.token or self.accepted or self.key is None:
            return False
        captured = event.get('captured_at')
        score = event.get('score')
        if (event.get('token') != self.token or event.get('label') not in CLASSES.values()
                or type(captured) not in (int, float) or not math.isfinite(captured)
                or not self.since <= captured <= self.clock()
                or self.clock() - captured > 2.0
                or type(score) not in (int, float) or not math.isfinite(score)
                or not 0 <= score <= 1):
            return False
        self.accepted = True
        return True


class DoorbellDetector:
    """One worker, one replaceable window; capture never waits for inference.

    feed() receives PCM *before* VAD. Empty token disarms and invalidates audio.
    Consecutive hits are reset across speech, state changes and stale work.
    """
    def __init__(self, classify, emit, warn, *, threshold=0.5, hits=2,
                 clock=time.monotonic):
        if not math.isfinite(threshold) or not 0 < threshold <= 1 or not 1 <= hits <= 5:
            raise ValueError('Invalid doorbell threshold/hit count')
        self.classify, self.emit, self.warn = classify, emit, warn
        self.threshold, self.required_hits, self.clock = threshold, hits, clock
        self.condition = threading.Condition()
        self.token = ''
        self.generation = 0
        self.audio = bytearray()
        self.hop = 0
        self.pending = None
        self.stopped = False
        self.failed = False
        self.fired = False
        self.worker = threading.Thread(target=self._run, name='rosie-yamnet', daemon=True)
        self.worker.start()

    def feed(self, pcm, token):
        with self.condition:
            if self.stopped or self.failed:
                return
            if token != self.token:
                self.token = token
                self.generation += 1
                self.audio.clear()
                self.hop = 0
                self.pending = None
                self.fired = False
            if not token or self.fired:
                return
            was_full = len(self.audio) == WINDOW_BYTES
            self.audio.extend(pcm)
            del self.audio[:-WINDOW_BYTES]
            self.hop += len(pcm)
            if len(self.audio) == WINDOW_BYTES and (not was_full or self.hop >= HOP_BYTES):
                self.pending = (bytes(self.audio), token, self.generation, self.clock())
                self.hop = 0
                self.condition.notify()

    def _run(self):
        previous_generation, previous_time, hits = -1, 0.0, 0
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.stopped or self.pending is not None)
                if self.stopped:
                    return
                pcm, token, generation, captured = self.pending
                self.pending = None
            try:
                scores = self.classify(pcm)
                label, score = max(scores.items(), key=lambda item: item[1])
                if label not in CLASSES.values() or not math.isfinite(score) or not 0 <= score <= 1:
                    raise ValueError('Invalid YAMNet scores')
                with self.condition:
                    if self.stopped:
                        return
                    if generation != self.generation or self.clock() - captured > 2.0:
                        hits = 0
                        continue
                    if generation != previous_generation or captured - previous_time > 1.0:
                        hits = 0
                    previous_generation, previous_time = generation, captured
                    hits = hits + 1 if score >= self.threshold else 0
                    if hits < self.required_hits or self.fired:
                        continue
                    self.fired = True
                    self.pending = None
                    event = {'token': token, 'label': label, 'score': score,
                             'captured_at': captured}
                # ROS publishing must not hold the capture buffer lock.
                # The receiver independently rejects late/disarmed tokens.
                self.emit(event)
            except Exception as exc:
                with self.condition:
                    self.failed = True
                    self.pending = None
                    self.audio.clear()
                self.warn(f'YAMNet disabled after error; speech remains active: {exc}')
                return

    def close(self):
        with self.condition:
            self.stopped = True
            self.pending = None
            self.audio.clear()
            self.condition.notify_all()
        self.worker.join(timeout=2)


if __name__ == '__main__':
    import argparse
    import json
    import wave
    parser = argparse.ArgumentParser(description='Offline YAMNet check; never opens a microphone or ROS')
    parser.add_argument('model')
    parser.add_argument('--wav', help='Optional mono 16 kHz PCM16 recording')
    args = parser.parse_args()
    model = Yamnet(args.model)
    if args.wav:
        with wave.open(args.wav) as wav:
            if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) != (1, 16000, 2):
                parser.error('WAV must be mono 16 kHz PCM16')
            pcm = wav.readframes(SAMPLES)
            while len(pcm) == WINDOW_BYTES:
                print(json.dumps(model(pcm)))
                pcm = pcm[HOP_BYTES:] + wav.readframes(HOP_BYTES // 2)
    else:
        print('YAMNet inference OK on silence: ' + json.dumps(model(bytes(WINDOW_BYTES))))
