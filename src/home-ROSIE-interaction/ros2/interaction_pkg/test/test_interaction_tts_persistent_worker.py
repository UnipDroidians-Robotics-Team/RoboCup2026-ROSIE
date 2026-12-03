"""Protocol regression: Piper model should load once and handle many utterances."""
import json
import subprocess
import sys
from pathlib import Path


def test_persistent_worker_reuses_voice_and_reports_results(tmp_path):
    source = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'tts_worker.py'
    (tmp_path / 'tts_worker.py').write_bytes(source.read_bytes())
    (tmp_path / 'text_to_speech.py').write_text(
        'from pathlib import Path\n'
        'counter = Path(__file__).with_name("imports.txt")\n'
        'counter.write_text(counter.read_text() + "L" if counter.exists() else "L")\n'
        'def speak(text, *, quiet=False):\n'
        '    if text == "bad": raise RuntimeError("playback failed")\n'
        '    return bool(text and quiet)\n'
    )
    result = subprocess.run(
        [sys.executable, str(tmp_path / 'tts_worker.py')],
        input='{"text": "Hello"}\n{"text": "bad"}\n{"text": "World"}\n',
        capture_output=True, text=True, check=True, timeout=5,
    )
    messages = [json.loads(line) for line in result.stdout.splitlines()]
    assert messages[0] == {'ready': True}
    assert [item['ok'] for item in messages[1:]] == [True, False, True]
    assert (tmp_path / 'imports.txt').read_text() == 'L'


def test_worker_returns_onset_not_finish_for_timed_requests(tmp_path):
    source = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'tts_worker.py'
    (tmp_path / 'tts_worker.py').write_bytes(source.read_bytes())
    (tmp_path / 'text_to_speech.py').write_text(
        'def speak(text, *, quiet=False, on_playback_started=None):\n'
        '    on_playback_started(123.25)\n'
        '    if text == "failed": raise RuntimeError("player failed")\n'
        '    return True\n'
    )
    result = subprocess.run(
        [sys.executable, str(tmp_path / 'tts_worker.py')],
        input='{"text":"Answer", "measure_playback":true}\n'
              '{"text":"failed", "measure_playback":true}\n',
        capture_output=True, text=True, check=True, timeout=5)
    messages = [json.loads(line) for line in result.stdout.splitlines()]
    assert messages[1]['playback_started_at'] == 123.25
    assert messages[1]['ok'] is True
    assert messages[2]['ok'] is False
    assert 'playback_started_at' not in messages[2]
