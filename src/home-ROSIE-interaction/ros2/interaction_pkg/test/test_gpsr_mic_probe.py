import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock, Mock

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'tools'))
spec = importlib.util.spec_from_file_location('gpsr_mic_probe', ROOT / 'tools/rosie_gpsr_mic_probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


@pytest.mark.parametrize('transcript,command', [
    ('Rose, count the cups in the kitchen.', 'count the cups in the kitchen.'),
    ('Bruce. Go to the pantry!', 'Go to the pantry!'),
    ('Rosie', ''), ('[BLANK_AUDIO]', ''), ('Go to kitchen.', ''),
    ('Rosemary, go to kitchen.', ''),
])
def test_wake_gate(transcript, command, monkeypatch):
    monkeypatch.delenv('ROSIE_STT_WAKE_ANYWHERE', raising=False)
    assert probe.addressed_command(transcript) == command


def test_wake_anywhere_matches_configuration(monkeypatch):
    monkeypatch.setenv('ROSIE_STT_WAKE_ANYWHERE', '1')
    assert probe.addressed_command('background. Rosie, go to kitchen.') == 'go to kitchen.'


def test_qwen_receives_only_actual_transcription(monkeypatch):
    evaluate = Mock(return_value={'status': 'proposed'})
    monkeypatch.setattr(probe.static, 'evaluate', evaluate)
    probe.interpret_transcript('Rosie, find a fork.', 'http://test')
    evaluate.assert_called_once_with('find a fork.', 'http://test')
    evaluate.reset_mock()
    assert probe.interpret_transcript('find a fork.', 'http://test')['status'] == 'ignored'
    evaluate.assert_not_called()


def test_whisper_gets_global_context_not_reference():
    http = MagicMock()
    http.post.return_value.__enter__.return_value.text = 'Rosie, go to kitchen.'
    assert probe.transcribe(b'wav', http, 'http://whisper') == 'Rosie, go to kitchen.'
    kwargs = http.post.call_args.kwargs
    assert kwargs['data'] == probe.stt.whisper_request_data()
    assert kwargs['files']['file'][1] == b'wav'
    assert kwargs['timeout'] == (3, 45)


def test_three_microphone_turns_no_reference_leak(monkeypatch, tmp_path):
    references = ['Go to bedroom.', 'Go to pantry.', 'Go to office.']
    heard = ['Rose, go to kitchen.', 'Rosie, count forks.', 'Bruce, count cups.']
    monkeypatch.setattr(probe.static, 'official_batch', lambda seed: references)
    monkeypatch.setattr(probe, 'record', Mock(return_value=b'audio'))
    monkeypatch.setattr(probe, 'transcribe', Mock(side_effect=heard))
    evaluate = Mock(return_value={'status': 'error', 'origin': 'qwen', 'seconds': 0.1, 'error': 'fake'})
    monkeypatch.setattr(probe.static, 'evaluate', evaluate)
    monkeypatch.setattr('builtins.input', lambda _: '')
    path = tmp_path / 'report.json'
    probe.main(['--output', str(path), '--url', 'http://test'])
    report = json.loads(path.read_text())
    assert report['finished']
    assert [a['transcript'] for a in report['attempts']] == heard
    assert [c.args[0] for c in evaluate.call_args_list] == ['go to kitchen.', 'count forks.', 'count cups.']


def test_capture_interrupt_saves_partial_report(monkeypatch, tmp_path):
    monkeypatch.setattr(probe.static, 'official_batch', lambda seed: ['Go to kitchen.'] * 3)
    monkeypatch.setattr('builtins.input', lambda _: '')
    monkeypatch.setattr(probe, 'record', Mock(side_effect=KeyboardInterrupt))
    path = tmp_path / 'report.json'
    assert probe.main(['--output', str(path)]) == 130
    report = json.loads(path.read_text())
    assert not report['finished']
    assert report['attempts'][0]['result']['status'] == 'interrupted'
