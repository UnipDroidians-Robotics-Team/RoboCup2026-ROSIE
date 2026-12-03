"""Closed command grammar for the first GPSR toolbox.

Whole-command matching is intentional: an unrecognized clause never disappears
from an otherwise executable command. Expand this grammar with the toolbox,
instead of treating structurally valid LLM output as execution authorization.
"""
import re

from .gpsr_interpreter import compile_goals, normalized, requests_person_features
from .gpsr_execution import PlanError


def parse_command(text, toolbox, instruction_point='InstructionPoint'):
    if not isinstance(text, str) or not text.strip() or len(text) > 2048:
        return {'status': 'clarify', 'steps': []}
    if requests_person_features(text):
        return {'status': 'unsupported', 'steps': [], 'reason': 'appearance'}
    body = text.casefold().strip().strip('.!?')
    body = re.sub(r"^(?:(?:can|could|would) you\s+)?(?:please\s+)?", '', body)
    body = re.sub(r'\s+please$', '', body)
    # These skills are deliberately outside the INITIAL registered toolbox.
    if re.search(r'\b(bring|fetch|pick|deliver|follow|guide|find|grab|place|take|put)\b', body):
        return {'status': 'unsupported', 'steps': [], 'reason': 'tool'}
    # Negative commands must not be turned into affirmative movements.
    if re.search(r"\b(don't|do not|never|not)\b", body):
        return {'status': 'clarify', 'steps': []}
    body = re.sub(r'\s+and (?:tell|report to) me (?:how many you found|how many there are|the number)', '', body)
    # Preserve explicitly stated temporal relationships.
    prefix = re.fullmatch(r'(before|after) (.+?),\s*(.+)', body)
    if prefix:
        first, second = prefix.group(2), prefix.group(3)
        clauses = [second, first] if prefix.group(1) == 'before' else [first, second]
    else:
        body = re.sub(r'^first\s+', '', body)
        clauses = re.split(r'\s*(?:,?\s+and then\s+|,?\s+then\s+|[.;]\s*after that,?\s*|\s+and\s+)\s*', body)
    if not 1 <= len(clauses) <= 4:
        return {'status': 'clarify', 'steps': []}
    locations = {normalized(v): v for v in toolbox.locations}
    objects = {normalized(v): v for v in toolbox.objects}
    objects.update({normalized(v) + 's': v for v in toolbox.objects})
    goals = []
    for clause in clauses:
        clause = clause.strip().strip('.,!?')
        clause = re.sub(r'^(going|navigating|moving|counting)\b',
                        lambda m: {'going': 'go', 'navigating': 'navigate',
                                   'moving': 'move', 'counting': 'count'}[m.group(1)], clause)
        go = re.fullmatch(r'(?:go|navigate|move|head)(?: over)? to (?:the )?(.+)', clause)
        count = re.fullmatch(r'(?:count|tell me how many|how many) (?:the )?(.+?) '
                             r'(?:(?:are|are there) )?(?:in|at) (?:the )?(.+)', clause)
        if go:
            location, kind, obj = go.group(1), 'go', ''
        elif count:
            noun, location = normalized(count.group(1)), count.group(2)
            kind = 'count_people' if noun in ('people', 'persons') else 'count_objects'
            obj = '' if kind == 'count_people' else objects.get(noun)
            if obj is None:
                return {'status': 'unsupported', 'steps': [], 'reason': 'object'}
        else:
            return {'status': 'clarify', 'steps': []}
        key = normalized(location)
        if key in ('there', 'here', 'somewhere'):
            return {'status': 'clarify', 'steps': []}
        if key not in locations:
            return {'status': 'unsupported', 'steps': [], 'reason': 'location'}
        goals.append(dict(kind=kind, location=locations[key], object=obj))
    try:
        return compile_goals(text, {'status': 'ready', 'goals': goals}, toolbox, instruction_point)
    except PlanError:
        return {'status': 'clarify', 'steps': []}
