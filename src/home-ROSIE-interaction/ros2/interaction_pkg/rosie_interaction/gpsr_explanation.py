"""Qwen proposes spoken steps only. Nothing in this module dispatches tools."""
import json
import re

from .gpsr_interpreter import http_json
from .inference_limits import transport_timeout
from .llm_client import completion_url
from .rosie_identity import ROSIE_FACTS
from .gpsr_plan_grounding import command_plan


OPERATIONS = {
    'navigate': 'Go to {target}',
    'find_object': 'Look for {target} in the camera view',
    'find_person': 'Look for {target}',
    'count_objects': 'Count the visible {target}',
    'count_people': 'Count the visible {target}',
    'report': 'Report the result to {target}',
    'tell': 'Tell {target} about {information}',
    'greet': 'Say hello to {target}',
    'introduce_self': 'Introduce myself to {target} as {robot_name}, a {role} from the {team} team',
    'tell_day': 'Check the local clock and tell {target} the current day and date',
    'listen_question': 'Ask {target} for their question and listen to it',
    'answer_question': 'Answer the question asked by {target}',
    'guide_person': 'Ask {target} to follow me and guide them to {destination}',
    'estimate_lightest': 'Compare estimated weights and identify the probably lightest among {target}',
    'estimate_heaviest': 'Compare estimated weights and identify the probably heaviest among {target}',
    'estimate_largest': 'Compare estimated sizes and identify the largest among {target}',
    'estimate_smallest': 'Compare estimated sizes and identify the smallest among {target}',
    'estimate_thinnest': 'Compare estimated thicknesses and identify the thinnest among {target}',
    'estimate_thickest': 'Compare estimated thicknesses and identify the thickest among {target}',
    'pick': 'Pick up {target}',
    'place': 'Place the object at {target}',
    'handover': 'Hand the object to {target}',
    'register_person': 'Register {target}',
    'follow_person': 'Follow {target}',
    'follow_person_to': 'Follow {target} to {destination}',
}
CATEGORIES = ('navigation', 'counting', 'object_handling', 'person_interaction', 'mixed')
# Each operation has its own required fields; unrelated optional fields used to
# pass the generation schema but fail validation (e.g. information on find_person).
STEP_EXTRA_FIELDS = {'tell': 'information', 'guide_person': 'destination',
                     'follow_person_to': 'destination'}
PERSON_OPERATIONS = frozenset(('handover', 'tell', 'greet', 'introduce_self', 'tell_day',
                               'listen_question', 'answer_question', 'guide_person',
                               'follow_person_to'))
# Text is free-form, not a map catalog. Exclude control tags, placeholders and
# embedded JSON at generation time as well as at validation time.
TEXT_PATTERN = r'^[^\r\n<>\[\]{}]+$'


def _step_schema(operations, extra=None):
    properties = {
        'operation': {'type': 'string', 'enum': list(operations)},
        'target': {'type': 'string', 'minLength': 1, 'maxLength': 80, 'pattern': TEXT_PATTERN},
    }
    if extra:
        properties[extra] = {'type': 'string', 'minLength': 1, 'pattern': TEXT_PATTERN,
                             'maxLength': 160 if extra == 'information' else 80}
    return {'type': 'object', 'additionalProperties': False,
            'required': list(properties), 'properties': properties}


SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['status', 'category', 'steps'],
    'properties': {
        'status': {'type': 'string', 'enum': ['proposed', 'clarify', 'unsupported']},
        'category': {'type': 'string', 'enum': list(CATEGORIES)},
        'steps': {'type': 'array', 'maxItems': 8, 'items': {'oneOf': [
            _step_schema([op for op in OPERATIONS if op not in STEP_EXTRA_FIELDS]),
            _step_schema(['tell'], 'information'),
            _step_schema(['guide_person', 'follow_person_to'], 'destination'),
        ]}},
    },
}
PROMPT = """Plan for ROSIE in English, JSON only. This is a theoretical spoken plan,
not execution. Preserve ALL goals, recipients, topics, gestures, postures, negations
and before/after order. Never invent observations, counts, locations, names or success.
Do not copy entities from examples. Use names and places from THIS command.
Locations are FREE TEXT from the command, NOT a list of registered map waypoints.
This planner never queries the map. Accept any explicitly given location (rooms,
furniture, landmarks), even if unregistered. Do not reject or replace a place
because it is unknown to the robot. Preserve source and destination separately.
Obvious spelling corrections such as oficce -> office are allowed without changing
the referenced place. An absent/ambiguous destination is different from an
explicitly named but unregistered destination.
Status: proposed with 1-8 steps; clarify with [] for missing essential references;
unsupported with [] for operations outside this theoretical vocabulary.
Categories: navigation, counting, object_handling, person_interaction, mixed.
Counting remains counting even with navigation/reporting.
Weight comparison is object_handling, not navigation, even with travel/reporting.

Every step has operation and target. ONLY tell adds required information (topic).
ONLY guide_person and follow_person_to add required destination. All other steps have exactly operation
and target. Use only these operations:
- navigate: travel to target location.
- find_object: search objects at current location, NOT people.
- find_person: search people at current location; preserve name/gesture/posture.
- count_objects/count_people: count specified objects/people, keeping filters.
- report: report a future observed result to target recipient, no invented number.
- tell: tell target recipient about information topic. Not a quote or generated answer.
- greet: say hello to target person.
- introduce_self: introduce ROSIE using stored identity; target is the listener.
- tell_day: check local clock and tell target person current day/date. No fixed date.
- listen_question: ask target person for their question and listen.
- answer_question: answer that person's question AFTER listen_question. Never invent
  the question or answer. "Introduce yourself and answer a question" needs BOTH
  introduce_self and listen_question followed by answer_question, not tell.
- guide_person: lead target person TO destination. Escort/guide means THEY follow ROSIE.
- follow_person: ROSIE follows target person. NEVER substitute this for escort/guide.
- follow_person_to: ROSIE follows target person TO the given destination. This is
  NOT guide_person: the person leads. Meet P and follow them uses follow_person.
- pick: pick up target object; place: put object on target surface.
- handover: give object to target person, not a surface.
- register_person: register target only if explicitly requested.
- estimate_lightest/estimate_heaviest: compare relative estimated weights of target
  candidates, NOT weighing. Never invent a winning object, weight or sensor.
- estimate_largest/estimate_smallest: compare estimated SIZES, never weights.
- estimate_thinnest/estimate_thickest: compare estimated THICKNESSES, not overall size.
Drinks, fruits and food are objects: find_object and count_objects. The operator
receives the report; the operator is NOT the object being counted.
Exact weighing is unsupported. Person descriptions including clothes, appearance,
posture and gestures ARE allowed in these THEORETICAL plans. Preserve the complete
description in find_person and subsequent steps, even if Vision cannot execute it.
Never replace a person wearing a black jacket or raising their left arm with generic people.
Do not claim the person was actually identified or that this skill is implemented.

Navigate to the stated search location BEFORE searching. Searches do not travel.
Find a named/gesture-selected recipient before speaking, handing over or guiding.
Resolve him/her/them to the named/selected person, NOT to the operator.
Use 'the operator' for me. Keep the full gesture/posture in subsequent step targets.
Do not invent a room for a recipient. Do not navigate twice to the same place
without leaving. Escort from A to B: navigate A, find_person P, guide_person P to B.
guide_person INCLUDES travel together to B: never navigate to B alone first and
search for the person there. Follow is the opposite: follow_person, never guide.
Delivering an object to a person does NOT request guiding that person.
Say hello and say something about yourself: greet listener, introduce_self listener;
NEVER use tell with greetings, [Your Name], a made-up identity or a canned quote.
To inform someone of team affiliation: tell with that person and that topic.
To say what day it is after finding someone: tell_day to that SAME person.
Fetching: find_object, pick, travel back if needed, find_person, handover.
Bring me X from L: navigate L, find_object X, pick X, navigate the operator's
starting position, find_person the operator, handover the operator. Pick targets
the OBJECT, never the source furniture. Delivering does not move the recipient.
Reporting or speaking does not move the robot. place never delivers to a person.

Example: Escort Alex from kitchen to office ->
{"status":"proposed","category":"person_interaction","steps":[
{"operation":"navigate","target":"kitchen"},
{"operation":"find_person","target":"Alex"},
{"operation":"guide_person","target":"Alex","destination":"office"}]}
Example: Meet Emma in bedroom to inform her of your team's affiliation ->
{"status":"proposed","category":"person_interaction","steps":[
{"operation":"navigate","target":"bedroom"},
{"operation":"find_person","target":"Emma"},
{"operation":"tell","target":"Emma","information":"my team's affiliation"}]}
Example: What is the heaviest object on the oficce cabinet ->
{"status":"proposed","category":"object_handling","steps":[
{"operation":"navigate","target":"office cabinet"},
{"operation":"find_object","target":"objects on office cabinet"},
{"operation":"estimate_heaviest","target":"objects on office cabinet"},
{"operation":"report","target":"the operator"}]}
Example: Count sitting persons in kitchen -> navigate kitchen,
count_people sitting persons, report the operator.
No extra actions. Every requested clause must be represented in the ordered plan.
Targets contain only the entity, never JSON fragments, tags or explanations.
After the last step, close the array and object. Do not continue writing inside target.
"""


def validate_proposal(value, *, check_dependencies=True):
    if not isinstance(value, dict) or set(value) != {'status', 'category', 'steps'}:
        raise ValueError('Expected status, category and steps')
    status, category, steps = value['status'], value['category'], value['steps']
    if status not in ('proposed', 'clarify', 'unsupported') or category not in CATEGORIES:
        raise ValueError('Invalid classification')
    if not isinstance(steps, list) or len(steps) > 8:
        raise ValueError('Invalid steps')
    if (status == 'proposed') != bool(steps):
        raise ValueError('Inconsistent status and steps')
    found_people = set()
    last_location = None
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise ValueError('Invalid step')
        operation = step.get('operation')
        if not isinstance(operation, str) or operation not in OPERATIONS:
            raise ValueError('Unknown operation')
        extra = STEP_EXTRA_FIELDS.get(operation)
        expected = {'operation', 'target'} | ({extra} if extra else set())
        if set(step) != expected:
            raise ValueError(f'Invalid fields for {operation}: expected {sorted(expected)}, got {sorted(step)}')
        target = step['target']
        if (not isinstance(target, str) or not target.strip() or len(target) > 80
                or any(char in target for char in '\n\r<>[]{}')):
            raise ValueError(f'Invalid target text in step {index} ({operation}); '
                             'expected a short entity name, not tags, placeholders or embedded JSON. '
                             'No map-location lookup was performed')
        if extra:
            info = step[extra]
            if (not isinstance(info, str) or not info.strip()
                    or len(info) > (160 if extra == 'information' else 80)
                    or any(char in info for char in '\n\r<>[]{}')):
                raise ValueError(f'{operation} requires a concrete {extra}, without placeholders')
        if step['operation'] == 'find_object' and re.search(
                r'\b(?:persons?|people|guests?|man|men|woman|women|operator)\b', target, re.I):
            raise ValueError('Person search requires find_person, not find_object')
        if not check_dependencies:
            continue
        entity = target.strip().rstrip('.').casefold()
        if (operation in ('find_person', 'follow_person', 'follow_person_to', 'guide_person')
                and re.fullmatch(r'(?:the |a |an )?(?:sofa|couch|bed|table|sink|shelf|'
                                 r'refrigerator|fridge|coatrack|trashbin|armchair|tv stand)', entity)):
            raise ValueError('A furniture target cannot be treated as a person; repeat the command')
        if step['operation'] == 'navigate':
            if entity == last_location:
                raise ValueError('Repeated navigation to the current location')
            last_location = entity
            found_people.clear()
        elif step['operation'] == 'find_person':
            found_people.add(entity)
        elif step['operation'] in PERSON_OPERATIONS and entity not in found_people and not (
                step['operation'] in ('tell', 'greet', 'introduce_self', 'tell_day', 'listen_question', 'answer_question') and entity == 'the operator'):
            raise ValueError('Delivery requires locating the same recipient first')
        elif step['operation'] == 'place' and (entity in found_people or entity in ('me', 'the operator')):
            raise ValueError('Delivery to a person requires handover, not place')
        elif step['operation'] == 'guide_person':
            last_location = step['destination'].strip().rstrip('.').casefold()
            found_people = {entity}
        elif step['operation'] in ('follow_person', 'follow_person_to'):
            last_location = None
            found_people.clear()
    return value


def prepare_theoretical_steps(value):
    """Expand person-location prerequisites; never dispatch or claim execution.

    The raw model answer stays in diagnostic reports. No recipient, room, object
    or requested goal is invented: the person operation supplies its own target.
    Unknown operations, person-as-object search and other invalid plans still fail.
    """
    validate_proposal(value, check_dependencies=False)
    steps, located = [], set()
    location = None
    for original in value['steps']:
        step = dict(original)
        operation = step['operation']
        entity = step['target'].strip().rstrip('.').casefold()
        if operation == 'navigate':
            if entity == location:
                continue
            location = entity
            located.clear()
        elif operation == 'find_person':
            located.add(entity)
        elif operation in PERSON_OPERATIONS and entity not in located and not (
                operation in ('tell', 'greet', 'introduce_self', 'tell_day', 'listen_question', 'answer_question') and entity == 'the operator'):
            steps.append({'operation': 'find_person', 'target': step['target']})
            located.add(entity)
        if operation == 'guide_person':
            location = step['destination'].strip().rstrip('.').casefold()
            located = {entity}
        elif operation in ('follow_person', 'follow_person_to'):
            location = None
            located.clear()
        steps.append(step)
    return validate_proposal({**value, 'steps': steps})


def explain_command(text, *, url=None, transport=http_json, timeout=20):
    if not isinstance(text, str) or not text.strip() or len(text) > 2048:
        raise ValueError('Command must contain 1..2048 characters')
    # TODO(GPSR-person-filters): implement/validate Vision filters before physical
    # execution. Theoretical plans preserve appearance, gesture and posture;
    # capability refusal remains in the separate physical-planning policy.
    # Relative estimates are permitted by p.15; actual weighing remains unavailable.
    if re.search(r'\b(?:weigh|weighs|weighing)\b', text, re.I):
        return {'status': 'unsupported', 'category': 'object_handling', 'steps': []}
    # Match production intent: no thinking, no client token ceiling, server sampling.
    # Bounded JSON is for readable announcements, not a generation token limit.
    response = transport(url or completion_url(), timeout=transport_timeout(timeout), payload={
        'messages': [{'role': 'system', 'content': PROMPT}, {'role': 'user', 'content': text}],
        'chat_template_kwargs': {'enable_thinking': False},
        'response_format': {'type': 'json_object', 'schema': SCHEMA},
    })
    try:
        choice = response['choices'][0]
        if choice['finish_reason'] != 'stop':
            raise ValueError('Incomplete answer')
        content = choice['message']['content']
        if not isinstance(content, str) or len(content) > 8192:
            raise ValueError('Invalid answer size')
        value = json.loads(content)
        # A complete recognized command supplies its own entities and ordered
        # goals. Correct model substitutions before speech; keep raw response in
        # diagnostics. Unmatched compound requests are NOT partially rewritten.
        grounded = command_plan(text)
        # A complete source-derived plan does not depend on the model's step
        # count or fields. Validate the actual plan that will be announced.
        return prepare_theoretical_steps(grounded if grounded is not None else value)
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError('Invalid Qwen response') from exc


def spoken_proposal(proposal):
    validate_proposal(proposal)
    if proposal['status'] == 'clarify':
        return 'Please repeat the complete command, including the object and destination when needed.'
    if proposal['status'] == 'unsupported':
        return 'I cannot propose the whole request with the supported planning operations.'
    parts = ['This is a proposed plan only. I would do the following.']
    for index, step in enumerate(proposal['steps'], 1):
        parts.append(f"Step {index}. " + OPERATIONS[step['operation']].format(
            target=step['target'].strip().rstrip('.'),
            information=step.get('information', '').strip().rstrip('.'),
            destination=step.get('destination', '').strip().rstrip('.'),
            robot_name=ROSIE_FACTS['name'], role=ROSIE_FACTS['role'], team=ROSIE_FACTS['team']) + '.')
    return ' '.join(parts)
