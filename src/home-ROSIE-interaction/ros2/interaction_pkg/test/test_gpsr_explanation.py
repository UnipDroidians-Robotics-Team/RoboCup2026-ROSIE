import json
from unittest.mock import Mock

import pytest

from rosie_interaction.gpsr_explanation import (
    explain_command, spoken_proposal, validate_proposal, prepare_theoretical_steps,
)


def plan():
    return {'status': 'proposed', 'category': 'counting', 'steps': [
        {'operation': 'navigate', 'target': 'kitchen'},
        {'operation': 'find_object', 'target': 'forks'},
        {'operation': 'count_objects', 'target': 'forks'},
        {'operation': 'report', 'target': 'the operator'},
    ]}


def response(proposal=None, finish='stop'):
    return {'choices': [{'finish_reason': finish, 'message': {
        'content': json.dumps(plan() if proposal is None else proposal)}}]}


def test_qwen_profile_and_spoken_order(monkeypatch):
    monkeypatch.setenv('ROSIE_QWEN_SERVER_URL', 'http://pandora:8080/v1/chat/completions')
    http = Mock(return_value=response())
    result = explain_command('Go to the kitchen and count forks.', transport=http)
    payload = http.call_args.kwargs['payload']
    assert http.call_args.args == ('http://pandora:8080/v1/chat/completions',)
    assert http.call_args.kwargs['timeout'] == 20
    assert 'max_tokens' not in payload
    assert payload['chat_template_kwargs'] == {'enable_thinking': False}
    assert payload['messages'][1]['content'] == 'Go to the kitchen and count forks.'
    speech = spoken_proposal(result)
    assert 'proposed plan only' in speech
    assert speech.index('Go to kitchen') < speech.index('Look for forks')
    assert speech.index('Look for forks') < speech.index('Count the visible forks')
    assert 'Step 4. Report the result to the operator.' in speech


@pytest.mark.parametrize('finish', ['length', 'tool_calls', None])
def test_truncated_or_nonfinal_response_not_spoken(finish):
    with pytest.raises(ValueError):
        explain_command('Count forks in kitchen', transport=Mock(return_value=response(finish=finish)))


@pytest.mark.parametrize('proposal', [
    {'status': 'proposed', 'category': 'counting', 'steps': []},
    {'status': 'unsupported', 'category': 'counting', 'steps': plan()['steps']},
    {'status': 'proposed', 'category': 'mixed', 'steps': [{'operation': 'shell', 'target': 'x'}]},
    {'status': 'proposed', 'category': 'mixed', 'steps': plan()['steps'] * 3},
])
def test_invalid_contract_not_spoken(proposal):
    with pytest.raises(ValueError):
        explain_command('test', transport=Mock(return_value=response(proposal)))


def test_appearance_preserved_in_theory_without_enabling_physical_filter():
    proposal = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'find_person', 'target': 'the person wearing a blue shirt'},
        {'operation': 'follow_person', 'target': 'the person wearing a blue shirt'}]}
    http = Mock(return_value=response(proposal))
    result = explain_command('Find the person wearing a blue shirt and follow them.', transport=http)
    assert result == proposal
    assert 'wearing a blue shirt' in spoken_proposal(result)
    http.assert_called_once()
    from rosie_interaction.gpsr_interpreter import requests_person_features
    assert requests_person_features('Find the person wearing a blue shirt and follow them.')


def test_procedure_can_disable_http_timeout_without_changing_other_clients():
    http = Mock(return_value=response())
    explain_command('Go to kitchen', transport=http, timeout=None)
    assert http.call_args.kwargs['timeout'] is None


@pytest.mark.parametrize('original', [
    'Tell me how many sitting persons are in the kitchen.',
    'Count standing people in the kitchen.',
    'Count people who are seated in the kitchen.',
    'Count the persons lying down in the bedroom.',
    'Do not follow the standing person.',
    'Count people who are not sitting in the kitchen.',
    'Count the not seated people in the kitchen.',
])
def test_posture_is_preserved_in_theoretical_request(original):
    http = Mock(return_value=response())
    explain_command(original, transport=http)
    assert http.call_args.kwargs['payload']['messages'][1]['content'] == original


@pytest.mark.parametrize('text', [
    'Count the sitting persons wearing blue shirts.',
    'Count the tall standing people in the kitchen.',
    'Find the seated person with brown hair.',
])
def test_theoretical_appearance_request_reaches_qwen_unchanged(text):
    http = Mock(return_value=response())
    explain_command(text, transport=http)
    assert http.call_args.kwargs['payload']['messages'][1]['content'] == text


@pytest.mark.parametrize('target', ['people', 'sitting people', 'standing people',
                                    'people who are not sitting', 'lying people'])
def test_spoken_count_preserves_proposed_posture(target):
    proposal = {'status': 'proposed', 'category': 'counting', 'steps': [
        {'operation': 'count_people', 'target': target}]}
    http = Mock(return_value=response(proposal))
    result = explain_command('Count ' + target + ' in the kitchen.', transport=http)
    assert 'Count the visible ' + target + '.' in spoken_proposal(result)


def test_execution_policy_still_blocks_posture():
    from rosie_interaction.gpsr_interpreter import requests_person_features
    assert requests_person_features('Count sitting persons in the kitchen.')
    assert not requests_person_features('Count sitting persons in the kitchen.', include_posture=False)


def test_person_search_preserves_gesture_in_theoretical_steps():
    target = 'a person pointing to the left'
    proposal = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'navigate', 'target': 'bedroom'},
        {'operation': 'find_person', 'target': target},
        {'operation': 'follow_person', 'target': target},
    ]}
    http = Mock(return_value=response(proposal))
    result = explain_command('Look for a person pointing to the left in the bedroom and follow them',
                             transport=http)
    assert result == proposal
    speech = spoken_proposal(result)
    assert 'Look for a person pointing to the left.' in speech
    assert 'Follow a person pointing to the left.' in speech
    branches = http.call_args.kwargs['payload']['response_format']['schema'][
        'properties']['steps']['items']['oneOf']
    operations = {op for branch in branches for op in branch['properties']['operation']['enum']}
    assert 'find_person' in operations


def test_handover_is_not_announced_as_placing_at_a_person():
    proposal = {'status': 'proposed', 'category': 'object_handling', 'steps': [
        {'operation': 'navigate', 'target': 'bedroom'},
        {'operation': 'find_object', 'target': 'Sponge'},
        {'operation': 'pick', 'target': 'Sponge'},
        {'operation': 'find_person', 'target': 'Arthur'},
        {'operation': 'handover', 'target': 'Arthur'},
    ]}
    result = explain_command('Find a Sponge in the bedroom then fetch it and bring it to Arthur in the bedroom',
                             transport=Mock(return_value=response(proposal)))
    speech = spoken_proposal(result)
    assert 'Look for Arthur.' in speech
    assert 'Hand the object to Arthur.' in speech
    assert 'Place the object at Arthur' not in speech


def test_person_search_disguised_as_object_search_is_rejected():
    proposal = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'find_object', 'target': 'a person'}]}
    with pytest.raises(ValueError, match='requires find_person'):
        explain_command('Find a person.', transport=Mock(return_value=response(proposal)))


@pytest.mark.parametrize('text', [
    'Weigh the bottle.', 'Please weigh the cup in the kitchen.',
])
def test_weight_requests_are_refused_without_fabricating_camera_capabilities(text):
    http = Mock()
    assert explain_command(text, transport=http) == {
        'status': 'unsupported', 'category': 'object_handling', 'steps': []}
    http.assert_not_called()


@pytest.mark.parametrize('steps', [
    [{'operation': 'navigate', 'target': 'bedroom'},
     {'operation': 'pick', 'target': 'Sponge'},
     {'operation': 'navigate', 'target': 'bedroom'}],
    [{'operation': 'pick', 'target': 'Sponge'}, {'operation': 'handover', 'target': 'Arthur'}],
    [{'operation': 'find_person', 'target': 'Alex'}, {'operation': 'handover', 'target': 'Arthur'}],
    [{'operation': 'find_person', 'target': 'Arthur'}, {'operation': 'place', 'target': 'Arthur'}],
])
def test_inconsistent_delivery_is_not_announced(steps):
    proposal = {'status': 'proposed', 'category': 'object_handling', 'steps': steps}
    with pytest.raises(ValueError):
        validate_proposal(proposal)


def test_delivery_prerequisites_are_expanded_without_inventing_entities():
    raw = {'status': 'proposed', 'category': 'object_handling', 'steps': [
        {'operation': 'navigate', 'target': 'bedroom'},
        {'operation': 'find_object', 'target': 'Sponge'},
        {'operation': 'pick', 'target': 'Sponge'},
        {'operation': 'navigate', 'target': 'bedroom'},
        {'operation': 'handover', 'target': 'Arthur'},
    ]}
    snapshot = json.dumps(raw)
    result = explain_command('Find a Sponge in the bedroom then fetch it and bring it to Arthur in the bedroom',
                             transport=Mock(return_value=response(raw)))
    assert result['steps'] == raw['steps'][:3] + [
        {'operation': 'find_person', 'target': 'Arthur'}, raw['steps'][-1]]
    assert json.dumps(raw) == snapshot
    assert prepare_theoretical_steps(result) == result


def test_delivery_preparation_keeps_return_trips_and_follow_displacement():
    for middle in ({'operation': 'navigate', 'target': 'kitchen'},
                   {'operation': 'follow_person', 'target': 'Arthur'}):
        raw = {'status': 'proposed', 'category': 'mixed', 'steps': [
            {'operation': 'navigate', 'target': 'bedroom'}, middle,
            {'operation': 'navigate', 'target': 'bedroom'}]}
        assert prepare_theoretical_steps(raw) == raw


def test_delivery_preparation_preserves_existing_search_posture_and_name():
    raw = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'find_person', 'target': 'the seated person'},
        {'operation': 'handover', 'target': 'the seated person'}]}
    assert prepare_theoretical_steps(raw) == raw



@pytest.mark.parametrize('word,operation', [('lightest', 'estimate_lightest'),
                                          ('heaviest', 'estimate_heaviest')])
def test_relative_weight_reaches_qwen_and_is_announced_as_estimate(word, operation):
    command = f'Please determine which object on the armchair is the {word}.'
    proposal = {'status': 'proposed', 'category': 'object_handling', 'steps': [
        {'operation': 'navigate', 'target': 'armchair'},
        {'operation': 'find_object', 'target': 'objects on the armchair'},
        {'operation': operation, 'target': 'objects on the armchair'},
        {'operation': 'report', 'target': 'the operator'}]}
    transport = Mock(return_value=response(proposal))
    result = explain_command(command, transport=transport)
    transport.assert_called_once()
    assert transport.call_args.kwargs['payload']['messages'][1]['content'] == command
    speech = spoken_proposal(result)
    assert f'Compare estimated weights and identify the probably {word}' in speech
    assert 'I cannot' not in speech
    assert speech.index('Look for objects') < speech.index('Compare estimated weights')


def test_inform_emma_preserves_recipient_and_topic_in_plan_and_speech():
    proposal = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'navigate', 'target': 'bedroom'},
        {'operation': 'find_person', 'target': 'Emma'},
        {'operation': 'tell', 'target': 'Emma', 'information': "my team's affiliation"}]}
    result = explain_command("Proceed to the bedroom and meet Emma to inform her of your team's affiliation.",
                             transport=Mock(return_value=response(proposal)))
    assert result == proposal
    assert "Tell Emma about my team's affiliation." in spoken_proposal(result)
    assert 'operator' not in spoken_proposal(result)
    assert 'Hand the object' not in spoken_proposal(result)


@pytest.mark.parametrize('step', [
    {'operation': 'tell', 'target': 'Emma'},
    {'operation': 'tell', 'target': 'Emma', 'information': ''},
    {'operation': 'tell', 'target': 'Emma', 'information': 'a\nb'},
    {'operation': 'report', 'target': 'Emma', 'information': 'team affiliation'},
])
def test_information_cannot_be_silently_dropped(step):
    with pytest.raises(ValueError):
        spoken_proposal({'status': 'proposed', 'category': 'person_interaction', 'steps': [step]})


def test_tell_adds_only_same_recipient_search_and_keeps_information():
    raw = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'navigate', 'target': 'bedroom'},
        {'operation': 'tell', 'target': 'Emma', 'information': "my team's affiliation"}]}
    normalized = prepare_theoretical_steps(raw)
    assert normalized['steps'] == [raw['steps'][0],
        {'operation': 'find_person', 'target': 'Emma'}, raw['steps'][1]]
    assert prepare_theoretical_steps(normalized) == normalized


def test_theoretical_weight_and_tell_are_not_executable_tools():
    from rosie_interaction.gpsr_execution import validate_plan, PlanError, Toolbox
    for tool in ('estimate_lightest', 'estimate_heaviest', 'tell', 'guide_person', 'greet', 'introduce_self', 'tell_day'):
        with pytest.raises(PlanError):
            validate_plan({'status': 'ready', 'steps': [{'tool': tool, 'args': {}}]},
                          Toolbox({'armchair'}, {'cup'}))


@pytest.mark.parametrize('name,room', [('Liam', 'office'), ('Charlotte', 'bedroom'),
                                      ('Theodore', 'living room')])
def test_greeting_and_self_introduction_use_registered_robot_identity(name, room):
    proposal = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'navigate', 'target': room},
        {'operation': 'find_person', 'target': name},
        {'operation': 'greet', 'target': name},
        {'operation': 'introduce_self', 'target': name}]}
    result = explain_command(f'Say hello to {name} in the {room} and say something about yourself',
                             transport=Mock(return_value=response(proposal)))
    from rosie_interaction.rosie_identity import ROSIE_FACTS
    speech = spoken_proposal(result)
    assert f'Say hello to {name}.' in speech
    assert f'Introduce myself to {name} as {ROSIE_FACTS["name"]}' in speech
    assert ROSIE_FACTS['team'] in speech
    assert '[' not in speech
    assert speech.index('Say hello') < speech.index('Introduce myself')


@pytest.mark.parametrize('name,source,destination', [
    ('Parker', 'armchair', 'shelf'), ('Oliver', 'desk', 'dining table')])
def test_escort_preserves_person_source_and_destination(name, source, destination):
    proposal = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'navigate', 'target': source},
        {'operation': 'find_person', 'target': name},
        {'operation': 'guide_person', 'target': name, 'destination': destination}]}
    result = explain_command(f'Escort {name} from the {source} to the {destination}',
                             transport=Mock(return_value=response(proposal)))
    speech = spoken_proposal(result)
    assert f'Go to {source}.' in speech
    assert f'Ask {name} to follow me and guide them to {destination}.' in speech
    assert f'Follow {name}.' not in speech
    assert result == proposal


@pytest.mark.parametrize('gesture', ['the person raising their left arm',
                                    'the person raising their right arm'])
def test_tell_day_preserves_selected_gesture_without_fabricated_date(gesture):
    proposal = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'navigate', 'target': 'kitchen'},
        {'operation': 'find_person', 'target': gesture},
        {'operation': 'tell_day', 'target': gesture}]}
    result = explain_command(f'Find {gesture} in the kitchen and say what day is today',
                             transport=Mock(return_value=response(proposal)))
    speech = spoken_proposal(result)
    assert f'Check the local clock and tell {gesture} the current day and date.' in speech
    assert 'operator' not in speech and '2026' not in speech


@pytest.mark.parametrize('step', [
    {'operation': 'tell', 'target': 'Liam', 'information': "Hello, I'm [Your Name]"},
    {'operation': 'find_person', 'target': 'a person', 'information': ''},
    {'operation': 'guide_person', 'target': 'Parker'},
    {'operation': 'guide_person', 'target': 'Parker', 'destination': ''},
    {'operation': 'guide_person', 'target': 'Parker', 'destination': '[destination]'},
    {'operation': 'follow_person', 'target': 'Parker', 'destination': 'shelf'},
    {'operation': 'tell_day', 'target': 'a person', 'information': 'Friday'},
])
def test_missing_destinations_placeholders_and_wrong_fields_are_rejected(step):
    with pytest.raises(ValueError):
        prepare_theoretical_steps({'status': 'proposed', 'category': 'person_interaction', 'steps': [step]})


def test_guide_updates_location_even_when_recipient_search_is_inserted():
    proposal = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'navigate', 'target': 'armchair'},
        {'operation': 'guide_person', 'target': 'Parker', 'destination': 'shelf'},
        {'operation': 'navigate', 'target': 'shelf'},
        {'operation': 'greet', 'target': 'Parker'}]}
    result = prepare_theoretical_steps(proposal)
    assert result['steps'] == [proposal['steps'][0],
        {'operation': 'find_person', 'target': 'Parker'}, proposal['steps'][1], proposal['steps'][3]]
    assert prepare_theoretical_steps(result) == result


def test_generation_schema_requires_exact_fields_for_every_operation():
    from rosie_interaction.gpsr_explanation import SCHEMA, OPERATIONS, STEP_EXTRA_FIELDS
    branches = SCHEMA['properties']['steps']['items']['oneOf']
    for operation in OPERATIONS:
        matching = [b for b in branches if operation in b['properties']['operation']['enum']]
        assert len(matching) == 1
        expected = {'operation', 'target'}
        if operation in STEP_EXTRA_FIELDS:
            expected.add(STEP_EXTRA_FIELDS[operation])
        assert set(matching[0]['required']) == expected
        assert set(matching[0]['properties']) == expected
        assert matching[0]['additionalProperties'] is False


@pytest.mark.parametrize('location', ['oficce cabinet', 'unregistered east balcony',
                                     'purple reading nook', 'trashbin'])
def test_theoretical_locations_are_free_text_and_never_use_registered_catalog(location):
    proposal = {'status': 'proposed', 'category': 'object_handling', 'steps': [
        {'operation': 'navigate', 'target': location},
        {'operation': 'find_object', 'target': 'objects on ' + location},
        {'operation': 'estimate_heaviest', 'target': 'objects on ' + location},
        {'operation': 'report', 'target': 'the operator'}]}
    http = Mock(return_value=response(proposal))
    result = explain_command(f'Tell me what is the heaviest object on the {location}', transport=http)
    assert result == json.loads(json.dumps(proposal).replace('oficce', 'office'))
    assert f"Go to {location.replace('oficce', 'office')}." in spoken_proposal(result)
    prompt = http.call_args.kwargs['payload']['messages'][0]['content']
    assert 'Locations are FREE TEXT' in prompt
    for branch in http.call_args.kwargs['payload']['response_format']['schema']['properties']['steps']['items']['oneOf']:
        assert 'enum' not in branch['properties']['target']
        if 'destination' in branch['properties']:
            assert 'enum' not in branch['properties']['destination']


def test_heitor_can_be_guided_between_unregistered_locations():
    proposal = {'status': 'proposed', 'category': 'person_interaction', 'steps': [
        {'operation': 'navigate', 'target': 'oficce cabinet'},
        {'operation': 'find_person', 'target': 'Heitor'},
        {'operation': 'guide_person', 'target': 'Heitor', 'destination': 'trashbin'}]}
    result = explain_command('Take Heitor from the oficce cabinet to the trashbin',
                             transport=Mock(return_value=response(proposal)))
    assert result == json.loads(json.dumps(proposal).replace('oficce', 'office'))
    assert 'guide them to trashbin.' in spoken_proposal(result)


def test_corrupted_report_target_is_never_spoken_or_misdiagnosed_as_unknown_place():
    corrupted = "operator','information':'the heaviest object'}]}</think>"
    proposal = {'status': 'proposed', 'category': 'object_handling', 'steps': [
        {'operation': 'navigate', 'target': 'office cabinet'},
        {'operation': 'report', 'target': corrupted}]}
    with pytest.raises(ValueError, match='No map-location lookup was performed'):
        explain_command('Tell me the heaviest object on the oficce cabinet',
                        transport=Mock(return_value=response(proposal)))
    from rosie_interaction.gpsr_explanation import SCHEMA
    import re
    for branch in SCHEMA['properties']['steps']['items']['oneOf']:
        pattern = branch['properties']['target']['pattern']
        assert re.fullmatch(pattern, 'unregistered office cabinet')
        assert re.fullmatch(pattern, corrupted) is None
