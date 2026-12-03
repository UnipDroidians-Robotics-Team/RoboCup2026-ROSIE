import json
import importlib.util
from pathlib import Path

import pytest

from rosie_interaction.gpsr_execution import PlanError, Toolbox, GPSRExecution
from rosie_interaction.gpsr_interpreter import compile_goals, interpret, requests_person_features


BOX = Toolbox({'kitchen', 'bedroom', 'living_room', 'InstructionPoint'}, {'cup', 'bottle'})


def proposal(*goals, status='ready'):
    return {'status': status, 'goals': list(goals)}


def goal(kind, location, obj=''):
    return dict(kind=kind, location=location, object=obj)


def reply(value, finish='stop'):
    return dict(choices=[dict(message=dict(content=json.dumps(value)), finish_reason=finish)])


def test_compiler_owns_travel_return_and_verified_report_references():
    text = 'Count cups in the kitchen, then count people in the bedroom.'
    p = compile_goals(text, proposal(goal('count_objects', 'kitchen', 'cup'),
                                     goal('count_people', 'bedroom')), BOX)
    assert [s['tool'] for s in p['steps']] == [
        'navigate', 'count_objects', 'navigate', 'count_people', 'navigate',
        'report_count', 'report_count']
    assert p['steps'][4]['args'] == {'location': 'InstructionPoint'}
    assert p['steps'][5]['args'] == {'from_step': 1}
    assert p['steps'][6]['args'] == {'from_step': 3}
    runner = GPSRExecution(BOX)
    runner.start(p)
    spoken = []
    while runner.state == 'ready':
        req = runner.next_request()
        if req.tool == 'report_count':
            spoken.append(req.args['count'])
        output = {'count': 5} if req.tool == 'count_objects' else {'count': 2} if req.tool == 'count_people' else {}
        runner.complete(req.ticket, True, output)
    assert spoken == [5, 2]
    assert runner.state == 'completed'


@pytest.mark.parametrize('p', [
    proposal(goal('go', 'garage')),
    proposal(goal('go', 'bedroom')),  # Known, but not mentioned in command.
    proposal(goal('count_objects', 'kitchen', 'bottle')),
    proposal(goal('count_people', 'kitchen', 'cup')),
    proposal(goal('fetch', 'kitchen', 'cup')),
    proposal(status='ready'),
    proposal(goal('go', 'kitchen'), status='unsupported'),
    {'status': 'ready', 'goals': [], 'code': 'print(1)'},
    proposal(*[goal('go', 'kitchen') for _ in range(5)]),
])
def test_invalid_goals_cannot_become_plans(p):
    with pytest.raises(PlanError):
        compile_goals('Count cups in the kitchen.', p, BOX)


def test_missing_return_point_and_disabled_tools_block_entire_plan():
    p = proposal(goal('count_people', 'kitchen'))
    with pytest.raises(PlanError):
        compile_goals('Count people in the kitchen', p, Toolbox({'kitchen'}, {'cup'}))
    with pytest.raises(PlanError):
        compile_goals('Count people in the kitchen', p,
                      Toolbox(BOX.locations, BOX.objects, {'navigate'}))


@pytest.mark.parametrize('text', [
    'Find the person wearing a blue shirt.', 'Count tall people in the kitchen.',
    'Follow the young woman.', 'Find the person with brown hair.',
    'Count women in the living room.', 'Find the standing person.',
])
def test_appearance_is_rejected_before_model_call(text):
    def forbidden(*args, **kwargs):
        pytest.fail('Appearance request should not reach Qwen')
    result = interpret(text, BOX, 'http://test', transport=forbidden)
    assert result['source'] == 'policy'
    assert result['plan'] == {'status': 'unsupported', 'steps': []}
    with pytest.raises(PlanError):
        compile_goals(text, proposal(goal('go', 'kitchen')), BOX)


def test_general_people_count_is_not_a_physical_feature_query():
    assert not requests_person_features('Count people in the kitchen.')


def test_actual_http_payload_and_compilation():
    def transport(url, payload, timeout):
        assert url == 'http://test/v1/chat/completions'
        assert timeout == 20
        assert not {'max_tokens', 'temperature', 'seed'} & payload.keys()
        assert payload['chat_template_kwargs'] == {'enable_thinking': False}
        assert payload['response_format']['schema']['properties']['goals']['maxItems'] == 4
        return reply(proposal(goal('count_objects', 'kitchen', 'cup')))
    result = interpret('Count cups in the kitchen.', BOX, 'http://test/v1/chat/completions', transport=transport)
    assert result['error'] is None
    assert len(result['plan']['steps']) == 4


def test_http_failure_is_not_disguised_as_an_unknown_command():
    def failed(*args, **kwargs):
        raise TimeoutError('timed out')
    with pytest.raises(TimeoutError):
        interpret('Go to the kitchen.', BOX, 'http://test', transport=failed)


def test_truncated_or_untrusted_result_never_compiles():
    result = interpret('Go to the kitchen.', BOX, 'http://test',
                       transport=lambda *a, **kw: reply(proposal(goal('go', 'kitchen')), 'length'))
    assert result['plan'] is None
    assert result['error']


def test_compilation_does_not_pretend_to_verify_all_language_semantics():
    # Both places occur in the utterance; mention checks alone cannot verify
    # temporal order. The probe must still compare against a labelled fixture.
    wrong_order = proposal(goal('go', 'bedroom'), goal('go', 'kitchen'))
    p = compile_goals('Go to the kitchen before the bedroom.', wrong_order, BOX)
    assert p['steps'][0]['args']['location'] == 'bedroom'


def load_probe():
    path = Path(__file__).resolve().parents[3] / 'tools' / 'rosie_gpsr_interpreter_probe.py'
    spec = importlib.util.spec_from_file_location('gpsr_interpreter_probe_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_probe_end_to_end_with_fake_server_keeps_policy_scores_separate(monkeypatch, tmp_path):
    probe = load_probe()
    output = tmp_path / 'pilot.json'
    queries = []
    monkeypatch.setattr(probe, 'http_json', lambda *a, **kw: {'data': [{'id': 'Qwen3-1.7B'}]})

    def transport(url, payload, timeout):
        text = payload['messages'][-1]['content']
        queries.append(text)
        expected = next(c['expected'] for c in probe.CASES if c['text'] == text)
        return reply(expected)

    monkeypatch.setattr(probe, 'interpret', lambda *a, **kw: interpret(*a, **kw, transport=transport))
    monkeypatch.setattr(probe.sys, 'argv', ['probe', '--output', str(output)])
    assert probe.main() == 0
    saved = json.loads(output.read_text())
    assert len(queries) == 10
    assert saved['summary']['qwen_passed'] == 10
    assert saved['summary']['policy_passed'] == 2
    assert saved['summary']['execution_simulations'] == 6
    assert saved['scope'] == 'reduced_pilot_no_ros_simulated_results'


def test_probe_rejects_wrong_model_before_inference(monkeypatch, tmp_path):
    probe = load_probe()
    output = tmp_path / 'pilot.json'
    monkeypatch.setattr(probe, 'http_json', lambda *a, **kw: {'data': [{'id': 'Qwen3-4B'}]})
    monkeypatch.setattr(probe, 'interpret', lambda *a, **kw: pytest.fail('Wrong model'))
    monkeypatch.setattr(probe.sys, 'argv', ['probe', '--output', str(output)])
    assert probe.main() == 1
    saved = json.loads(output.read_text())
    assert saved['summary']['completed'] == 0
    assert 'Expected 1.7B' in saved['error']


def test_probe_stops_after_first_timeout(monkeypatch, tmp_path):
    probe = load_probe()
    output = tmp_path / 'pilot.json'
    queries = []
    monkeypatch.setattr(probe, 'http_json', lambda *a, **kw: {'data': [{'id': 'Qwen3-1.7B'}]})

    def timeout(*args, **kwargs):
        queries.append(args[0])
        raise TimeoutError('test')

    monkeypatch.setattr(probe, 'interpret', timeout)
    monkeypatch.setattr(probe.sys, 'argv', ['probe', '--output', str(output)])
    assert probe.main() == 1
    assert len(queries) == 1
    assert json.loads(output.read_text())['summary']['completed'] == 0


@pytest.mark.parametrize('response', [None, [], {}, {'choices': []}])
def test_malformed_server_response_has_no_plan(response):
    result = interpret('Go to the kitchen.', BOX, 'http://test', transport=lambda *a, **kw: response)
    assert result['plan'] is None
    assert result['error']
