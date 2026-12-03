"""Windowed YAMNet classification on the existing 16 kHz mono microphone stream."""
import os
from pathlib import Path
from zipfile import ZipFile


class BellClassifier:
    def __init__(self):
        from tflite_runtime.interpreter import Interpreter

        default = Path.home() / 'ROSIE/src/home-ROSIE-interaction/external/rosie-vad/models/yamnet.tflite'
        path = Path(os.environ.get('ROSIE_YAMNET_MODEL', default)).expanduser()
        with ZipFile(path) as model:
            labels = model.read('yamnet_label_list.txt').decode().splitlines()
        self.classes = [labels.index(label) for label in ('Doorbell', 'Ding-dong')]
        self.knock = labels.index('Knock')
        self.model = Interpreter(model_path=str(path), num_threads=2)
        self.model.allocate_tensors()
        self.input = self.model.get_input_details()[0]['index']
        self.output = self.model.get_output_details()[0]['index']

    def __call__(self, raw):
        import numpy as np

        samples = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768
        self.model.set_tensor(self.input, samples)
        self.model.invoke()
        scores = self.model.get_tensor(self.output)[0]
        bell_score = max(scores[i] for i in self.classes)
        return bell_score >= 0.35 and bell_score > scores[self.knock]


class DoorbellListener:
    def __init__(self, notify, error, factory=BellClassifier):
        self.notify, self.error, self.factory = notify, error, factory
        self.classifier = None
        self.window = self.buffer_window = ''
        self.reported = ''
        self.buffer = bytearray()

    def feed(self, raw, speaking):
        # Only the microphone thread owns the buffer and interpreter.
        token = self.window
        if self.buffer_window != token or speaking:
            self.buffer.clear()
            self.buffer_window = token
        if speaking or not token or self.reported == token:
            return
        self.buffer.extend(raw)
        size = 15600 * 2
        if len(self.buffer) < size:
            return
        try:
            if self.classifier is None:
                self.classifier = self.factory()
            detected = self.classifier(bytes(self.buffer[:size]))
        except Exception as exc:
            self.error(f'HRI doorbell detector unavailable: {exc}')
            self.reported = token
            self.notify('error:' + token)
            return
        del self.buffer[:size // 2]
        if detected and self.window == token:
            self.reported = token
            self.notify(token)
