"""Regressions for plausible JSON that changed the meaning of official commands."""
import json
from unittest.mock import Mock

import pytest

from rosie_interaction.gpsr_explanation import explain_command, spoken_proposal
from rosie_interaction.gpsr_plan_grounding import command_plan


def explain(text, steps):
    http = Mock(return_value={'choices': [{'finish_reason': 'stop', 'message': {
        'content': json.dumps({'status': 'proposed', 'category': 'mixed', 'steps': steps})}}]})
    result = explain_command(text, transport=http)
    http.assert_called_once()  # No extra inference or retry loop.
    return result


def s(op, target, **extra):
    return dict(operation=op, target=target, **extra)


@pytest.mark.parametrize('location', ['shelf', 'sink', 'unregistered display table'])
def test_drinks_remain_objects_even_when_model_counts_operator(location):
    result = explain(f'Tell me how many drinks there are on the {location}', [
        s('navigate', location), s('find_person', 'the operator'),
        s('count_people', 'the operator'), s('report', 'the operator')])
    assert result['steps'] == [s('navigate', location), s('find_object', 'drinks'),
                               s('count_objects', 'drinks'), s('report', 'the operator')]


@pytest.mark.parametrize('name', ['Heloisa', 'Charlotte'])
def test_unknown_question_is_listened_to_then_answered_without_invention(name):
    result = explain(f'Introduce yourself to {name} in the office and answer a question', [
        s('navigate', 'office'), s('find_person', name), s('introduce_self', name),
        s('tell', name, information='I am part of the team at the office')])
    assert [x['operation'] for x in result['steps']] == [
        'navigate', 'find_person', 'introduce_self', 'listen_question', 'answer_question']
    assert all(x['target'] == name for x in result['steps'][1:])
    speech = spoken_proposal(result)
    assert 'listen to it' in speech and 'Answer the question' in speech
    assert 'team at the office' not in speech


@pytest.mark.parametrize('arm', ['right', 'left'])
def test_follow_cannot_become_guide_and_gesture_is_preserved(arm):
    person = f'the person raising their {arm} arm'
    result = explain(f'Follow {person} in the kitchen', [
        s('navigate', 'kitchen'), s('find_person', 'person'),
        s('guide_person', 'person', destination='kitchen')])
    assert result['steps'] == [s('navigate', 'kitchen'), s('find_person', person), s('follow_person', person)]


def test_delivering_fruit_does_not_guide_recipient():
    result = explain('Navigate to the office table then locate a fruit and take it and bring it to the sitting person in the office', [
        s('navigate', 'office table'), s('find_object', 'fruit'), s('pick', 'fruit'),
        s('navigate', 'office'), s('find_person', 'sitting person'),
        s('guide_person', 'sitting person', destination='office'), s('handover', 'sitting person')])
    assert result['steps'] == [s('navigate', 'office table'), s('find_object', 'fruit'),
                               s('pick', 'fruit'), s('navigate', 'office'),
                               s('find_person', 'sitting person'), s('handover', 'sitting person')]


@pytest.mark.parametrize('adjective', ['heaviest', 'lightest', 'largest', 'smallest'])
def test_size_and_weight_comparisons_are_distinct(adjective):
    result = explain(f'Tell me what is the {adjective} object on the tv stand', [
        s('navigate', 'tv stand'), s('find_object', 'objects'),
        s('estimate_heaviest', 'objects'), s('report', 'the operator')])
    assert result['steps'][2] == s('estimate_' + adjective, 'objects on tv stand')
    speech = spoken_proposal(result)
    assert ('estimated sizes' in speech) == (adjective in ('largest', 'smallest'))


def test_correct_guiding_and_posture_counting_remain_correct():
    assert command_plan('Take the person raising their left arm from the oficce cabinet to the office')['steps'] == [
        s('navigate', 'office cabinet'), s('find_person', 'the person raising their left arm'),
        s('guide_person', 'the person raising their left arm', destination='office')]
    assert command_plan('Tell me how many standing persons are in the office')['steps'] == [
        s('navigate', 'office'), s('find_person', 'standing persons'),
        s('count_people', 'standing persons'), s('report', 'the operator')]


@pytest.mark.parametrize('name', ['Arthur', 'Theodore'])
def test_introduction_then_guide_travels_together(name):
    result = explain(f'Introduce yourself to {name} in the living room and take them to the office', [
        s('navigate', 'living room'), s('find_person', name), s('introduce_self', name),
        s('navigate', 'office'), s('find_person', name), s('guide_person', name, destination='office')])
    assert result['steps'] == [s('navigate', 'living room'), s('find_person', name),
                               s('introduce_self', name), s('guide_person', name, destination='office')]


@pytest.mark.parametrize('text', [
    'Follow the person in the kitchen and count cups',
    'Do not follow the person in the kitchen',
    'Follow the person in the kitchen until they stop',
    'Tell me how many drinks there are on the sink and bring a cup',
    'Tell me how many drinks there are on the sink before going to the office',
    'Introduce yourself to Arthur in the living room and take them to the office and greet Liam',
    'Take the cup from the kitchen to the office',
    'Follow them in the kitchen',
])
def test_rules_never_rewrite_partial_or_ambiguous_commands(text):
    assert command_plan(text) is None


def test_new_theoretical_operations_are_unavailable_to_physical_executor():
    from rosie_interaction.gpsr_execution import Toolbox, validate_plan
    for op in ('listen_question', 'answer_question', 'estimate_largest', 'estimate_smallest',
               'estimate_thinnest', 'estimate_thickest', 'follow_person_to'):
        with pytest.raises(ValueError):
            validate_plan({'steps': [{'tool': op, 'args': {'target': 'person'}}]},
                          Toolbox({'office'}, {'cup'}))


@pytest.mark.parametrize('name', ['Miguel', 'Alice'])
def test_meet_and_follow_does_not_guide(name):
    result = explain(f'Meet {name} in the kitchen and follow them', [
        s('navigate', 'kitchen'), s('find_person', name),
        s('guide_person', name, destination='kitchen')])
    assert result['steps'] == [s('navigate', 'kitchen'), s('find_person', name), s('follow_person', name)]


def test_follow_from_source_to_destination_preserves_who_leads():
    result = explain('Follow Gael from the trashbin to the kitchen', [
        s('navigate', 'trashbin'), s('find_person', 'Gael'),
        s('guide_person', 'Gael', destination='kitchen')])
    assert result['steps'] == [s('navigate', 'trashbin'), s('find_person', 'Gael'),
                               s('follow_person_to', 'Gael', destination='kitchen')]
    assert 'Follow Gael to kitchen.' in spoken_proposal(result)


@pytest.mark.parametrize('description', ['the person wearing a black jacket',
                                       'the sitting person wearing a red shirt'])
def test_escort_preserves_appearance_even_if_qwen_refuses(description):
    http = Mock(return_value={'choices': [{'finish_reason': 'stop', 'message': {
        'content': json.dumps({'status': 'unsupported', 'category': 'person_interaction', 'steps': []})}}]})
    result = explain_command(f'Escort {description} from the shelf to the office', transport=http)
    http.assert_called_once()
    assert result['steps'] == [s('navigate', 'shelf'), s('find_person', description),
                               s('guide_person', description, destination='office')]


@pytest.mark.parametrize('command,source,obj,recipient,destination', [
    ('Go to the coatrack then look for an Orange and take it and bring it to Bernardo in the living room',
     'coatrack', 'Orange', 'Bernardo', 'living room'),
    ('Go to the shelf then locate a drink and take it and deliver it to Heloisa in the living room',
     'shelf', 'drink', 'Heloisa', 'living room'),
    ('Navigate to the pantry then find an apple and pick up it and deliver it to Alice in the balcony',
     'pantry', 'apple', 'Alice', 'balcony'),
])
def test_named_recipient_delivery_never_adds_guiding(command, source, obj, recipient, destination):
    result = explain(command, [s('navigate', source), s('find_object', obj), s('pick', obj),
                              s('navigate', destination), s('find_person', recipient),
                              s('guide_person', recipient, destination=destination), s('handover', recipient)])
    assert result['steps'] == [s('navigate', source), s('find_object', obj), s('pick', obj),
                               s('navigate', destination), s('find_person', recipient), s('handover', recipient)]


@pytest.mark.parametrize('obj,source', [('Guarana', 'office table'), ('cup', 'pantry')])
def test_bring_me_picks_object_then_returns_and_hands_it_over(obj, source):
    result = explain(f'Bring me a {obj} from the {source}', [
        s('navigate', source), s('find_object', obj), s('pick', source)])
    assert result['steps'] == [s('navigate', source), s('find_object', obj), s('pick', obj),
                               s('navigate', "the operator's starting position"),
                               s('find_person', 'the operator'), s('handover', 'the operator')]


@pytest.mark.parametrize('dimension', ['thinnest', 'thickest'])
def test_thickness_is_not_overall_size(dimension):
    result = explain(f'Tell me what is the {dimension} object on the shelf', [
        s('navigate', 'shelf'), s('find_object', 'objects'), s('estimate_smallest', 'objects'),
        s('report', 'the operator')])
    assert result['steps'][2]['operation'] == 'estimate_' + dimension
    assert 'estimated thicknesses' in spoken_proposal(result)


def test_affiliation_does_not_add_self_introduction():
    result = explain('Say your teams affiliation to the person pointing to the left in the office', [
        s('navigate', 'office'), s('find_person', 'the person'), s('introduce_self', 'the person'),
        s('tell', 'the person', information="my team's affiliation")])
    assert result['steps'] == [s('navigate', 'office'), s('find_person', 'the person pointing to the left'),
                               s('tell', 'the person pointing to the left', information="my team's affiliation")]


@pytest.mark.parametrize('command', [
    'Bring me a cup from there',
    'Bring me a cup from the pantry and then follow me',
    'Do not bring me a cup from the kitchen',
    'Meet Miguel in the kitchen and follow them and count cups',
    'Follow Gael from the trashbin to the kitchen unless he raises his hand',
    'Go to the shelf then locate a drink and take it and deliver it to the table in the kitchen',
])
def test_new_delivery_and_follow_rules_do_not_consume_extra_goals(command):
    assert command_plan(command) is None


@pytest.mark.parametrize('location,clothing', [('bedroom', 'blue coats'), ('office', 'red jackets')])
def test_count_people_preserves_clothing_filter_after_location(location, clothing):
    result = explain(f'Tell me how many people in the {location} are wearing {clothing}', [
        s('navigate', location), s('find_person', 'people'), s('count_people', 'people'),
        s('report', 'the operator')])
    subject = 'people wearing ' + clothing
    assert result['steps'] == [s('navigate', location), s('find_person', subject),
                               s('count_people', subject), s('report', 'the operator')]
    assert subject in spoken_proposal(result)


@pytest.mark.parametrize('recipient,destination', [('Valentina', 'living room'), ('Alice', 'bedroom')])
def test_find_then_deliver_does_not_guide_or_repeat_same_room(recipient, destination):
    result = explain(f'Find a cleaning supply in the living room then take it and deliver it to {recipient} in the {destination}', [
        s('navigate', 'living room'), s('find_object', 'cleaning supply'), s('pick', 'cleaning supply'),
        s('navigate', destination), s('find_person', recipient),
        s('guide_person', recipient, destination=destination), s('handover', recipient)])
    expected = [s('navigate', 'living room'), s('find_object', 'cleaning supply'), s('pick', 'cleaning supply')]
    if destination != 'living room':
        expected.append(s('navigate', destination))
    expected.extend([s('find_person', recipient), s('handover', recipient)])
    assert result['steps'] == expected


@pytest.mark.parametrize('verb', ['Salute', 'Greet', 'Say hello to'])
def test_greeting_then_follow_navigates_first_and_preserves_selection(verb):
    person = 'the person wearing a black jacket'
    result = explain(f'{verb} {person} in the living room and follow them', [
        s('find_person', person), s('greet', person), s('find_person', person),
        s('guide_person', person, destination='living room')])
    assert result['steps'] == [s('navigate', 'living room'), s('find_person', person),
                               s('greet', person), s('follow_person', person)]


@pytest.mark.parametrize('name', ['Heitor', 'Alice'])
def test_greeting_then_escort_navigates_to_person_before_greeting(name):
    result = explain(f'Salute {name} in the living room and escort them to the bedroom', [
        s('find_person', name), s('greet', name), s('guide_person', name, destination='bedroom')])
    assert result['steps'] == [s('navigate', 'living room'), s('find_person', name),
                               s('greet', name), s('guide_person', name, destination='bedroom')]


@pytest.mark.parametrize('command', [
    'Tell me how many people in the bedroom are wearing blue coats and greet them',
    'Tell me how many people in the bedroom are not wearing blue coats',
    'Find a cleaning supply in the living room then take it and deliver it to them in the bedroom',
    'Find a cleaning supply in the living room then take it and deliver it to Valentina in the bedroom and follow her',
    'Salute Heitor in the living room and escort them to the bedroom unless he refuses',
    'Salute Heitor in the living room and do not follow them',
    'Salute the person wearing a black jacket in the living room and follow them until they stop',
])
def test_new_rules_do_not_drop_conditions_negation_or_extra_clauses(command):
    assert command_plan(command) is None


def test_pdf_follow_variant_keeps_person_leading():
    result = explain('navigates to the refrigerator, then locates the standing person and follow them to the sofa.', [
        s('guide_person', 'the standing person', destination='sofa')])
    assert result['steps'] == [s('navigate', 'refrigerator'), s('find_person', 'the standing person'),
                               s('follow_person_to', 'the standing person', destination='sofa')]


@pytest.mark.parametrize('separator', [' and', '. And'])
def test_pdf_grasp_delivery_uses_complete_source_plan_even_if_model_has_excess_steps(separator):
    result = explain('go to the storage rack, then locate a cleaning supply and grasp it' + separator + ' deliver it to me.',
                     [s('navigate', 'wrong place')] * 9)
    assert result['steps'] == [s('navigate', 'storage rack'), s('find_object', 'cleaning supply'),
                               s('pick', 'cleaning supply'), s('navigate', "the operator's starting position"),
                               s('find_person', 'the operator'), s('handover', 'the operator')]


def test_corrupted_pdf_command_cannot_announce_following_sofa():
    with pytest.raises(ValueError, match='furniture'):
        explain('navigate to the refrigerator, then locate the standing parser and follow the sofa.', [
            s('navigate', 'refrigerator'), s('find_person', 'parser'), s('find_person', 'sofa'),
            s('follow_person_to', 'sofa', destination='sofa')])


def test_person_near_furniture_is_still_a_valid_person_target():
    person = 'the person sitting on the sofa'
    result = explain('Find the person sitting on the sofa and follow them', [
        s('find_person', person), s('follow_person', person)])
    assert result['steps'] == [s('find_person', person), s('follow_person', person)]


@pytest.mark.parametrize('start', [
    'Navigate to the bed then look for a Sponge and',
    'Look for a Sponge on the bed then',
])
@pytest.mark.parametrize('pick_verb', ['take', 'pick up', 'grasp'])
@pytest.mark.parametrize('delivery_verb', ['bring', 'deliver', 'give'])
def test_official_sponge_delivery_synonyms_repair_actual_eight_step_model_response(start, pick_verb, delivery_verb):
    # Eight raw steps became ten after recipient prerequisites; the source-bound
    # six-step plan must remove the invented greeting/guiding, not relax the cap.
    raw_steps = [s('navigate', 'bed'), s('find_object', 'Sponge'), s('greet', 'Arthur'),
                 s('handover', 'Arthur'), s('navigate', 'office'), s('find_object', 'Sponge'),
                 s('pick', 'Sponge'), s('guide_person', 'Arthur', destination='office')]
    result = explain(f'{start} {pick_verb} it and {delivery_verb} it to Arthur in the office', raw_steps)
    assert result['steps'] == [s('navigate', 'bed'), s('find_object', 'Sponge'), s('pick', 'Sponge'),
                               s('navigate', 'office'), s('find_person', 'Arthur'), s('handover', 'Arthur')]


@pytest.mark.parametrize('ending', [
    'Arthur in the office and follow him',
    'Arthur in the office unless he refuses',
    'them in the office',
    'the table in the office',
])
def test_grasp_give_rule_does_not_drop_goals_or_guess_recipient(ending):
    assert command_plan('Navigate to the bed then look for a Sponge and grasp it and give it to ' + ending) is None
