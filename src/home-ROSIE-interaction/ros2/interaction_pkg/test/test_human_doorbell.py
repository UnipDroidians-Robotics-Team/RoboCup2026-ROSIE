from rosie_interaction.doorbell import DoorbellListener


def test_windows_ignore_outside_audio_tts_and_repeats():
    events = []
    audio = b'\x00' * 31200
    listener = DoorbellListener(events.append, lambda error: None, lambda: lambda raw: True)
    listener.feed(audio, False)
    listener.window = 'guest1'
    listener.feed(audio, True)
    listener.feed(audio[:1000], False)
    assert events == []
    listener.window = 'guest2'
    listener.feed(audio[1000:], False)
    assert events == []
    listener.feed(audio[:1000], False)
    listener.feed(audio, False)
    assert events == ['guest2']


def test_only_bell_classes_can_open_reception(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock
    from zipfile import ZipFile

    import numpy as np

    from rosie_interaction.doorbell import BellClassifier

    model_path = tmp_path / 'model'
    with ZipFile(model_path, 'w') as model:
        model.writestr('yamnet_label_list.txt', 'Knock\nDoorbell\nDing-dong\n')
    interpreter = Mock()
    interpreter.get_input_details.return_value = [{'index': 0}]
    interpreter.get_output_details.return_value = [{'index': 1}]
    monkeypatch.setenv('ROSIE_YAMNET_MODEL', str(model_path))
    monkeypatch.setitem(sys.modules, 'tflite_runtime.interpreter',
                        SimpleNamespace(Interpreter=lambda **kwargs: interpreter))
    classifier = BellClassifier()
    for scores, expected in [([1., 0., 0.], False), ([.8, .4, 0.], False),
                             ([.5, .5, 0.], False), ([0., .8, 0.], True),
                             ([0., 0., .8], True), ([0., .1, .1], False)]:
        interpreter.get_tensor.return_value = np.array([scores])
        assert bool(classifier(bytes(31200))) is expected
