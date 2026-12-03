"""Experimental GPSR goal extraction -> deterministic, unexecuted tool plan.

Restricted pilot: go, count visible people, count visible objects. Counts are
reported on return to InstructionPoint. No ROS imports or physical execution.
The compiler checks contracts and explicit entity mentions; that is NOT proof
that the LLM preserved every clause, temporal relation or requested capability.
"""
import json
import re
import time
from urllib import request

from .gpsr_execution import PlanError, validate_plan


KINDS = ('go', 'count_people', 'count_objects')
APPEARANCE_REFUSAL = 'I cannot identify or select people by physical appearance.'


def normalized(text):
    return ' '.join(re.findall(r'\w+', text.casefold().replace('_', ' ')))


def mentions(text, entity, plural=False):
    body, term = f' {normalized(text)} ', normalized(entity)
    return f' {term} ' in body or (plural and f' {term}s ' in body)


def requests_person_features(text, *, include_posture=True):
    """Conservative guard for common English appearance requests, not full NLU."""
    body = normalized(text)
    person = re.search(r'\b(persons?|people|man|men|woman|women|boys?|girls?|guests?)\b', body)
    feature = re.search(r'\b(wearing|dressed|shirt|jacket|trousers|pants|dress|hair|'
                        r'eyes|beard|height|weight|age|old|young|tall|short|skin|'
                        r'male|female)\b', body)
    if include_posture:
        feature = feature or re.search(r'\b(standing|sitting|seated|lying)\b', body)
    return bool(person and feature) or bool(re.search(r'\b(men|women|boys|girls)\b', body))


def schema(toolbox):
    return {
        'type': 'object', 'additionalProperties': False,
        'required': ['status', 'goals'],
        'properties': {
            'status': {'type': 'string', 'enum': ['ready', 'clarify', 'unsupported']},
            'goals': {'type': 'array', 'maxItems': 4, 'items': {
                'type': 'object', 'additionalProperties': False,
                'required': ['kind', 'location', 'object'],
                'properties': {
                    'kind': {'type': 'string', 'enum': list(KINDS)},
                    'location': {'type': 'string', 'enum': sorted(toolbox.locations)},
                    'object': {'type': 'string', 'enum': ['', *sorted(toolbox.objects)]},
                },
            }},
        },
    }


def prompt(toolbox):
    return (
        'Extract ordered goals from ONE English command. Return JSON only. '
        'This pilot supports ONLY go, count_people, count_objects. '
        'Do not produce robot steps, navigation before counts, or a return trip. '
        'Code handles travel and reporting counts to the operator afterward. '
        'Each count goal already means travel to that location and count in the camera view. '
        'A request to tell how many means a count goal. '
        'Every goal requires an explicitly stated known location. Never assume a location. '
        'Use status clarify and goals [] for missing information or unresolved references. '
        'Use unsupported and goals [] for unknown places/objects or ANY requested skill '
        'outside these three goals (including fetching, following and selecting people). '
        'Reject the whole request if it contains an unsupported goal. '
        'Never replace a clothing, appearance, age, gender or posture condition with another. '
        'For ready, preserve ALL requested goals and their temporal order, including before/after. '
        'Use object="" for go/count_people; for count_objects use the singular known object. '
        'Ignore negated actions; do not invent any positive action. '
        f'Known location IDs: {json.dumps(sorted(toolbox.locations))}. '
        f'Known object IDs: {json.dumps(sorted(toolbox.objects))}. '
        'Underscores in IDs correspond to spaces in speech. '
        'Examples of structure (L is a location supplied by the command, O an object): '
        '"Go to L" -> one go goal; "Count O in L" -> one count_objects goal; '
        '"Tell me how many people are in L" -> one count_people goal. '
        'Never output the placeholders L or O.'
    )


def compile_goals(text, proposal, toolbox, instruction_point='InstructionPoint'):
    """Compile all goals or reject all; no silent partial execution or repair."""
    if requests_person_features(text):
        raise PlanError(APPEARANCE_REFUSAL)
    try:
        encoded = proposal if isinstance(proposal, str) else json.dumps(proposal, allow_nan=False)
        if len(encoded.encode()) > 32768:
            raise PlanError('Goal response too large')
        parsed = json.loads(encoded)
    except (TypeError, ValueError, RecursionError) as exc:
        raise PlanError(f'Invalid goal JSON: {exc}') from exc
    if not isinstance(parsed, dict) or set(parsed) != {'status', 'goals'}:
        raise PlanError('Expected status and goals')
    status, goals = parsed['status'], parsed['goals']
    if status not in ('ready', 'clarify', 'unsupported') or not isinstance(goals, list):
        raise PlanError('Invalid goal status/list')
    if status != 'ready':
        if goals:
            raise PlanError('Rejected request must have no goals')
        return validate_plan({'status': status, 'steps': []}, toolbox)
    if not 1 <= len(goals) <= 4:
        raise PlanError('Ready requires one to four goals')
    if instruction_point not in toolbox.locations:
        raise PlanError('Instruction point is not configured')
    steps, counts = [], []
    current_location = None  # No assumption about real robot localization.
    for goal in goals:
        if not isinstance(goal, dict) or set(goal) != {'kind', 'location', 'object'}:
            raise PlanError('Invalid goal fields')
        kind, location, obj = goal['kind'], goal['location'], goal['object']
        if not all(isinstance(v, str) for v in (kind, location, obj)) or kind not in KINDS:
            raise PlanError('Unknown goal kind')
        if location not in toolbox.locations or not mentions(text, location):
            raise PlanError('Location must be known and explicitly mentioned')
        if kind == 'count_objects':
            if obj not in toolbox.objects or not mentions(text, obj, plural=True):
                raise PlanError('Object must be known and explicitly mentioned')
        elif obj:
            raise PlanError('Unexpected object/filter for this goal')
        if current_location != location:
            steps.append({'tool': 'navigate', 'args': {'location': location}})
            current_location = location
        if kind != 'go':
            counts.append(len(steps))
            steps.append({'tool': kind, 'args': {'query': obj} if kind == 'count_objects' else {}})
    if current_location != instruction_point:
        steps.append({'tool': 'navigate', 'args': {'location': instruction_point}})
    steps.extend({'tool': 'report_count', 'args': {'from_step': index}} for index in counts)
    return validate_plan({'status': 'ready', 'steps': steps}, toolbox)


def http_json(url, *, payload=None, timeout=20):
    opener = request.build_opener(request.ProxyHandler({}))
    req = request.Request(url, data=None if payload is None else json.dumps(payload).encode(),
                          headers={'Content-Type': 'application/json'})
    with opener.open(req, timeout=timeout) as response:
        raw = response.read(131073)
    if len(raw) > 131072:
        raise ValueError('HTTP response exceeds diagnostic size limit')
    return json.loads(raw)


def interpret(text, toolbox, url, *, timeout=20, transport=http_json):
    """Return a proposal for offline inspection only. Never executes the plan."""
    if not isinstance(text, str) or not text.strip() or len(text) > 2048:
        raise ValueError('Command must contain 1..2048 characters')
    if requests_person_features(text):
        return dict(source='policy', seconds=0.0, proposal={'status': 'unsupported', 'goals': []},
                    plan={'status': 'unsupported', 'steps': []}, error=None, refusal=APPEARANCE_REFUSAL)
    payload = dict(messages=[{'role': 'system', 'content': prompt(toolbox)},
                             {'role': 'user', 'content': text}],
                   chat_template_kwargs={'enable_thinking': False},
                   response_format={'type': 'json_object', 'schema': schema(toolbox)})
    started = time.monotonic()
    # Transport failures propagate so the probe stops instead of piling up work.
    response = transport(url, payload=payload, timeout=timeout)
    elapsed = round(time.monotonic() - started, 3)
    content, proposal, plan, problem = None, None, None, None
    try:
        choice = response['choices'][0]
        content = choice['message']['content']
        if choice['finish_reason'] != 'stop':
            raise PlanError('Incomplete model answer')
        if not isinstance(content, str) or len(content.encode()) > 32768:
            raise PlanError('Invalid or oversized model answer')
        proposal = json.loads(content)
        plan = compile_goals(text, proposal, toolbox)
    except (PlanError, ValueError, TypeError, KeyError, IndexError) as exc:
        problem = str(exc)
    return dict(source='qwen', seconds=elapsed, proposal=proposal, plan=plan,
                error=problem, raw=content,
                usage=response.get('usage', {}) if isinstance(response, dict) else {})
