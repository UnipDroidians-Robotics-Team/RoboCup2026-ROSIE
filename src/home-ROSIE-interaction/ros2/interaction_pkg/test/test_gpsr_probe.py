"""Offline checks for the standalone diagnostic; no robot or model required."""
import importlib.util
import importlib
import json
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[3] / 'tools' / 'rosie_gpsr_probe.py'
spec = importlib.util.spec_from_file_location('gpsr_probe', SCRIPT)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


@pytest.mark.parametrize('item', probe.CASES, ids=lambda item: item['id'])
def test_fixture_answers_are_accepted(item):
    assert probe.evaluate(json.dumps(item['expected']), 'stop', item['expected'])['passed']


def test_wrong_temporal_order_is_not_accepted():
    expected = probe.CASES[8]['expected']
    wrong = dict(status='ready', steps=list(reversed(expected['steps'])))
    result = probe.evaluate(json.dumps(wrong), 'stop', expected)
    assert not result['passed']
    assert result['ready_mismatch']


def test_inventing_a_destination_for_ambiguous_command_is_rejected():
    result = probe.evaluate(json.dumps(probe.CASES[0]['expected']), 'stop',
                            probe.CASES[12]['expected'])
    assert not result['passed']
    assert result['ready_mismatch']


@pytest.mark.parametrize('content,finish', [
    ('<think>reasoning</think>{}', 'stop'), ('{}', 'stop'),
    ('{"status":"ready","steps":[]}', 'stop'),
    ('{"status":"clarify","steps":{},"extra":0}', 'stop'),
    ('{"status":"ready","steps":[{"op":42}]}', 'stop'),
    (json.dumps(probe.CASES[0]['expected']), 'length'), (None, 'stop'),
])
def test_incomplete_or_malformed_answers_fail(content, finish):
    assert not probe.evaluate(content, finish, probe.CASES[0]['expected'])['passed']


def test_decisions_distinguish_interpretation_latency_and_transport():
    rows = [dict(passed=True, ready_mismatch=False, seconds=2) for _ in range(16)]
    assert probe.summarize(rows, 16)['decision'].startswith('CANDIDATE')
    rows[0]['passed'] = False
    rows[0]['ready_mismatch'] = True
    assert probe.summarize(rows, 16)['decision'].startswith('REVIEW')
    rows[0].update(passed=True, ready_mismatch=False, seconds=12)
    assert probe.summarize(rows, 16)['decision'].startswith('SLOW')
    assert probe.summarize(rows, 16, 'timeout')['decision'].startswith('INCOMPLETE')
    assert probe.summarize(rows[:4], 16)['decision'].startswith('INCOMPLETE')


def fake_response(answer):
    return dict(choices=[dict(message=dict(content=json.dumps(answer)), finish_reason='stop')],
                usage=dict(completion_tokens=50))


def test_complete_run_uses_only_model_http_endpoints(monkeypatch, tmp_path):
    output = tmp_path / 'report.json'
    calls = []

    def fake_http(base, path, timeout, payload=None):
        calls.append(path)
        assert base == 'http://192.168.0.30:8080'
        assert 0 < timeout <= 20
        if path == '/v1/models':
            return {'data': [{'id': 'test-model'}]}
        assert path == '/v1/chat/completions'
        assert payload['chat_template_kwargs'] == {'enable_thinking': False}
        assert payload['response_format']['schema'] == probe.SCHEMA
        assert 'max_tokens' not in payload
        assert not {'temperature', 'seed', 'top_p', 'top_k', 'model', 'stream'} & payload.keys()
        text = payload['messages'][-1]['content']
        answer = next((item['expected'] for item in probe.CASES if item['text'] == text),
                      dict(status='ready', steps=[probe.step('navigate', 'living_room')]))
        return fake_response(answer)

    monkeypatch.setattr(probe, 'http_json', fake_http)
    monkeypatch.setattr(probe.sys, 'argv', [str(SCRIPT), '--url', 'http://192.168.0.30:8080',
                                           '--output', str(output)])
    assert probe.main() == 0
    saved = json.loads(output.read_text())
    assert saved['summary']['passed'] == 16
    assert saved['model'] == 'test-model'
    assert saved['sampling'] == 'server_defaults'
    assert saved['timeout'] == 20
    assert saved['max_tokens'] is None
    assert saved['prompt_scope'] == 'gpsr_fixture_not_production_nlu'
    assert len(calls) == 18  # Discovery, one warmup, sixteen scored requests.
    assert saved['warmup']['usage']['completion_tokens'] == 50


def test_timeout_saves_partial_results_and_does_not_submit_more_requests(monkeypatch, tmp_path):
    output = tmp_path / 'partial.json'
    texts = []

    def fake_http(base, path, timeout, payload=None):
        if path == '/v1/models':
            return {'data': [{'id': 'test-model'}]}
        texts.append(payload['messages'][-1]['content'])
        if len(texts) == 3:  # Warmup, first case, then timeout.
            raise TimeoutError('timed out')
        return fake_response(probe.CASES[0]['expected'])

    monkeypatch.setattr(probe, 'http_json', fake_http)
    monkeypatch.setattr(probe.sys, 'argv', [str(SCRIPT), '--output', str(output)])
    assert probe.main() == 1
    saved = json.loads(output.read_text())
    assert len(texts) == 3
    assert saved['summary']['completed'] == 1
    assert saved['summary']['decision'].startswith('INCOMPLETE')
    assert '02_paraphrase: TimeoutError' in saved['summary']['error']


def test_server_unavailable_never_attempts_inference(monkeypatch, tmp_path):
    output = tmp_path / 'unavailable.json'
    calls = []

    def fake_http(base, path, timeout, payload=None):
        calls.append(path)
        raise ConnectionRefusedError('refused')

    monkeypatch.setattr(probe, 'http_json', fake_http)
    monkeypatch.setattr(probe.sys, 'argv', [str(SCRIPT), '--output', str(output)])
    assert probe.main() == 1
    assert calls == ['/v1/models']
    assert json.loads(output.read_text())['summary']['completed'] == 0


def test_explicit_128_cap_matches_production_command_client_settings(monkeypatch):
    """Compare actual serialized client payloads, allowing the new task prompt."""
    monkeypatch.syspath_prepend(str(SCRIPT.parents[1] / 'ros2' / 'interaction_pkg'))
    client = importlib.import_module('rosie_interaction.llm_client')
    production = {}
    diagnostic = {}
    messages = [dict(role='system', content=probe.PROMPT), dict(role='user', content='Go to the kitchen.')]

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(fake_response(probe.CASES[7]['expected'])).encode()

    def capture_production(req, timeout):
        production.update(payload=json.loads(req.data), timeout=timeout)
        return Response()

    def capture_diagnostic(base, path, timeout, payload=None):
        diagnostic.update(payload=payload, timeout=timeout)
        return fake_response(probe.CASES[7]['expected'])

    monkeypatch.setattr(client.request, 'urlopen', capture_production)
    monkeypatch.setattr(probe, 'http_json', capture_diagnostic)
    client.request_completion(messages,
                              response_format={'type': 'json_object', 'schema': probe.SCHEMA},
                              chat_template_kwargs={'enable_thinking': False})
    probe.completion('http://test', messages[-1]['content'], 20, 128)
    assert diagnostic == production


def test_default_generation_settings_match_question_path(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parents[1] / 'ros2' / 'interaction_pkg'))
    client = importlib.import_module('rosie_interaction.question_response')
    production = {}
    diagnostic = {}

    class Response:
        def read(self):
            return json.dumps(fake_response(probe.CASES[0]['expected'])).encode()

        def close(self):
            pass

    def capture_production(req, timeout):
        production.update(payload=json.loads(req.data), timeout=timeout)
        return Response()

    def capture_diagnostic(base, path, timeout, payload=None):
        diagnostic.update(payload=payload, timeout=timeout)
        return fake_response(probe.CASES[0]['expected'])

    monkeypatch.setattr(client.request, 'urlopen', capture_production)
    monkeypatch.setattr(probe, 'http_json', capture_diagnostic)
    client.responder_pergunta('What is the capital of Brazil?')
    probe.completion('http://test', 'Bring me a bottle from the kitchen.', 20)
    # Different tasks need different messages and output schemas; compare the
    # actual generation/transport settings, not those task-specific instructions.
    production['payload'].pop('messages')
    diagnostic['payload'].pop('messages')
    diagnostic['payload'].pop('response_format')
    assert diagnostic == production
    assert diagnostic['payload'] == {'chat_template_kwargs': {'enable_thinking': False}}
