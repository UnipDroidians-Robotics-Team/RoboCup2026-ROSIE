"""Static harness must preserve production requests and never dispatch ROS."""
import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('official_static', ROOT / 'tools/rosie_gpsr_official_static.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_real_profile_and_unmodified_command():
    command = 'Bring me a Cloth from the pantry'
    proposal = {'status': 'proposed', 'category': 'object_handling', 'steps': [
        {'operation': 'navigate', 'target': 'pantry'}]}
    raw = {'model': 'test-model', 'choices': [{'finish_reason': 'stop',
           'message': {'content': json.dumps(proposal)}}]}
    http = Mock(return_value=raw)
    result = probe.evaluate(command, 'http://test/v1/chat/completions', transport=http)
    kwargs = http.call_args.kwargs
    assert kwargs['timeout'] is None
    assert 'max_tokens' not in kwargs['payload']
    assert kwargs['payload']['chat_template_kwargs'] == {'enable_thinking': False}
    assert kwargs['payload']['messages'][1]['content'] == command
    assert result['raw_response'] == raw
    # Valid JSON with an incomplete plan is NOT claimed to be semantically correct.
    assert result['semantic_review'] == 'not_evaluated'


def test_policy_refusal_is_not_counted_as_qwen():
    http = Mock()
    result = probe.evaluate('Weigh the bottle.', 'http://test', transport=http)
    http.assert_not_called()
    assert result['origin'] == 'local_policy'
    assert result['status'] == 'unsupported'


def test_malformed_answer_preserved_for_diagnosis():
    raw = {'choices': [{'finish_reason': 'stop', 'message': {'content': 'not JSON'}}]}
    result = probe.evaluate('Go to kitchen.', 'http://test', transport=Mock(return_value=raw))
    assert result['status'] == 'error'
    assert result['raw_response'] == raw


def test_interrupt_retains_previous_result_and_stops_batch(monkeypatch, tmp_path):
    commands = ['Go to kitchen.', 'Go to bedroom.', 'Go to office.']
    monkeypatch.setattr(probe, 'official_batch', lambda seed: commands)
    fake = Mock(side_effect=[
        {'command': commands[0], 'status': 'error', 'origin': 'qwen', 'seconds': 1, 'error': 'offline'},
        {'command': commands[1], 'status': 'interrupted', 'origin': 'qwen', 'seconds': 2, 'error': 'Ctrl+C'},
    ])
    monkeypatch.setattr(probe, 'evaluate', fake)
    path = tmp_path / 'report.json'
    assert probe.main(['--output', str(path)]) == 130
    report = json.loads(path.read_text())
    assert len(report['results']) == 2
    assert report['finished'] is False
    assert fake.call_count == 2


def test_corrupt_generator_never_executes(tmp_path):
    path = tmp_path / 'generator.zip'
    path.write_bytes(b'invalid archive')
    import pytest
    with pytest.raises(ValueError, match='Checksum'):
        probe.official_batch(26, cache=path)


def test_evaluate_interrupt_returns_partial_diagnostic():
    result = probe.evaluate('Go to kitchen.', 'http://test', transport=Mock(side_effect=KeyboardInterrupt))
    assert result['status'] == 'interrupted'
    assert result['request']['messages'][1]['content'] == 'Go to kitchen.'



def test_ten_commands_use_four_official_batches_and_keep_first_ten(monkeypatch):
    batch = Mock(side_effect=lambda seed: [f'{seed}:people', f'{seed}:objects', f'{seed}:mixed'])
    monkeypatch.setattr(probe, 'official_batch', batch)
    commands = probe.commands_for_test(100, 10)
    assert len(commands) == 10
    assert commands[-1] == '103:people'
    assert [call.args[0] for call in batch.call_args_list] == [100, 101, 102, 103]


def test_generate_ten_saves_all_commands_without_qwen(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(probe, 'official_batch', lambda seed: [f'Go to room {seed}-{i}.' for i in range(3)])
    http = Mock()
    monkeypatch.setattr(probe, 'evaluate', http)
    output = tmp_path / 'ten.json'
    assert probe.main(['--count', '10', '--seed', '100', '--generate-only', '--output', str(output)]) == 0
    report = json.loads(output.read_text())
    assert len(report['commands']) == 10
    assert report['batch_seeds'] == [100, 101, 102, 103]
    assert report['results'] == []
    http.assert_not_called()
    assert 'FRASE 10/10:' in capsys.readouterr().out
