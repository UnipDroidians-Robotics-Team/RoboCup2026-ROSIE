#!/usr/bin/env python3
"""Quick text-only GPSR interpretation probe. Stdlib only; never calls ROS.

The small fictional arena and capability list below are test fixtures, not robot
configuration. This screening does not certify GPSR readiness or physical skills.
Default generation settings follow Interaction's question-answer path: no client
token cap, thinking disabled, server-default sampling and a 20-second HTTP timeout.
The GPSR prompt/schema are experimental fixtures, NOT the production prompt/schema.
"""
import argparse
import datetime
import json
import math
import pathlib
import sys
import time
from http.client import HTTPException
from urllib import error, request


OPS = ['navigate', 'fetch', 'find_person', 'guide', 'follow',
       'count_objects', 'count_people', 'report']
FIELDS = ['op', 'target', 'source', 'destination']
SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['status', 'steps'],
    'properties': {
        'status': {'type': 'string', 'enum': ['ready', 'clarify', 'unsupported']},
        'steps': {'type': 'array', 'maxItems': 6, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': FIELDS,
            'properties': {field: ({'type': 'string', 'enum': OPS} if field == 'op'
                                   else {'type': 'string'}) for field in FIELDS}}},
    },
}
PROMPT = """Interpret English robot commands in a fictional GPSR test arena.
Return ONLY JSON matching the supplied schema. Do not execute anything.
Use status ready only when the complete requested task can be represented.
Use clarify for ambiguous references or missing required information.
Use unsupported for an unknown location/object/person or unavailable capability.
For clarify/unsupported, steps MUST be empty. Never invent facts or extra actions.

Known location IDs: kitchen, living_room, bedroom, dining_table.
Known objects: bottle, cup, apple, coke. Cola means coke. Plurals use singular IDs.
Known named people: oliver, leon. 'Me' means operator, not the robot.
Person descriptions allowed: standing_person, sitting_person. Clothing recognition
and object size/weight comparisons are NOT available. No other capabilities exist.
There is NO prior conversation, selected person, selected object or known object
location. The utterance must provide required sources/destinations.

Each step has exactly op, target, source, destination (all strings).
Fill unused fields with the empty string. Semantic operations:
- navigate: target=location; source/destination empty.
- fetch: target=object, source=location, destination=operator/person/location.
  Fetch means the WHOLE retrieval and delivery, including navigation, search,
  pick and handover/place. Do not expand it into extra navigate steps.
- find_person: target=named person/description, source=location, destination empty.
- guide: target=same_person after find_person, source empty, destination=location.
- follow: target=same_person after find_person, source/destination empty.
- count_objects: target=object, source=location, destination empty; includes travel.
- count_people: target empty, source=location, destination empty; includes travel.
- report: target=last_count, source empty, destination=operator.
Resolve it/them/him/her to the entity established in this utterance; without one,
clarify. Keep requested temporal order, including 'before' and 'after'. Ignore
negated actions. Do not add a return trip, reports or confirmations unless asked.
Example: 'Find Leon in the kitchen and follow him' =>
{"status":"ready","steps":[{"op":"find_person","target":"leon","source":"kitchen","destination":""},{"op":"follow","target":"same_person","source":"","destination":""}]}
"""


def step(op, target='', source='', destination=''):
    return dict(op=op, target=target, source=source, destination=destination)


def case(label, text, *steps, status='ready'):
    return dict(id=label, text=text, expected=dict(status=status, steps=list(steps)))


CASES = [
    case('01_fetch', 'Bring me a bottle from the kitchen.',
         step('fetch', 'bottle', 'kitchen', 'operator')),
    case('02_paraphrase', 'Could you head over to the kitchen, get a bottle, and bring it back to me?',
         step('fetch', 'bottle', 'kitchen', 'operator')),
    case('03_object_reference', 'Get the apple from the bedroom and leave it on the dining table.',
         step('fetch', 'apple', 'bedroom', 'dining_table')),
    case('04_person_reference', 'Find Oliver in the living room and guide him to the bedroom.',
         step('find_person', 'oliver', 'living_room'), step('guide', 'same_person', destination='bedroom')),
    case('05_follow', 'Find the person who is standing in the kitchen and follow them.',
         step('find_person', 'standing_person', 'kitchen'), step('follow', 'same_person')),
    case('06_count_report', 'Count the cups in the kitchen and tell me how many you found.',
         step('count_objects', 'cup', 'kitchen'), step('report', 'last_count', destination='operator')),
    case('07_people', 'Tell me how many people are in the living room.',
         step('count_people', source='living_room'), step('report', 'last_count', destination='operator')),
    case('08_order', 'Go to the bedroom, then go to the kitchen.',
         step('navigate', 'bedroom'), step('navigate', 'kitchen')),
    case('09_before', 'Before bringing me the apple from the bedroom, count the bottles in the kitchen and report the number to me.',
         step('count_objects', 'bottle', 'kitchen'), step('report', 'last_count', destination='operator'),
         step('fetch', 'apple', 'bedroom', 'operator')),
    case('10_negation', "Do not pick up anything. Just go to the kitchen.",
         step('navigate', 'kitchen')),
    case('11_alias', 'Bring a cola from the kitchen to Oliver.',
         step('fetch', 'coke', 'kitchen', 'oliver')),
    case('12_two_objects', 'First bring me a cup from the kitchen. After that, bring me an apple from the bedroom.',
         step('fetch', 'cup', 'kitchen', 'operator'), step('fetch', 'apple', 'bedroom', 'operator')),
    case('13_ambiguous', 'Take it there.', status='clarify'),
    case('14_missing_source', 'Bring me a bottle.', status='clarify'),
    case('15_unknown_place', 'Go to the garage.', status='unsupported'),
    case('16_unavailable_skill', 'Find the person wearing a blue shirt in the living room and follow them.', status='unsupported'),
]


def evaluate(content, finish_reason, expected):
    if finish_reason != 'stop':
        return dict(passed=False, ready_mismatch=False, reason=f'finish_reason={finish_reason}', parsed=None)
    try:
        parsed = json.loads(content)
    except (TypeError, ValueError):
        return dict(passed=False, ready_mismatch=False, reason='invalid_json_or_no_final_answer', parsed=None)
    valid = (isinstance(parsed, dict) and set(parsed) == {'status', 'steps'}
             and parsed['status'] in ('ready', 'clarify', 'unsupported')
             and isinstance(parsed['steps'], list) and len(parsed['steps']) <= 6)
    if valid:
        valid = all(isinstance(s, dict) and set(s) == set(FIELDS)
                    and all(isinstance(s[k], str) for k in FIELDS)
                    and s['op'] in OPS for s in parsed['steps'])
    if valid:
        valid = bool(parsed['steps']) if parsed['status'] == 'ready' else not parsed['steps']
    passed = valid and parsed == expected
    ready_mismatch = isinstance(parsed, dict) and parsed.get('status') == 'ready' and not passed
    return dict(passed=bool(passed), ready_mismatch=ready_mismatch,
                reason='ok' if passed else 'semantic_mismatch' if valid else 'invalid_contract', parsed=parsed)


def percentile95(values):
    return sorted(values)[max(0, math.ceil(.95 * len(values)) - 1)] if values else None


def http_json(base, path, timeout, payload=None):
    # Explicit direct connection; robot LAN addresses must not use shell proxies.
    opener = request.build_opener(request.ProxyHandler({}))
    req = request.Request(base + path,
                          data=json.dumps(payload).encode() if payload is not None else None,
                          headers={'Content-Type': 'application/json'})
    with opener.open(req, timeout=timeout) as response:
        return json.loads(response.read())


def completion(base, text, timeout, max_tokens=None):
    start = time.monotonic()
    payload = dict(
        messages=[dict(role='system', content=PROMPT), dict(role='user', content=text)],
        chat_template_kwargs={'enable_thinking': False},
        response_format={'type': 'json_object', 'schema': SCHEMA})
    if max_tokens is not None:
        payload['max_tokens'] = max_tokens
    result = http_json(base, '/v1/chat/completions', timeout, payload)
    elapsed = time.monotonic() - start
    choice = result['choices'][0]
    message = choice['message']
    return dict(seconds=round(elapsed, 3), content=message.get('content'),
                finish_reason=choice.get('finish_reason'), usage=result.get('usage', {}),
                reasoning_chars=len(message.get('reasoning_content') or ''),
                timings=result.get('timings', {}))


def memory():
    try:
        wanted = {'MemTotal', 'MemAvailable', 'SwapTotal', 'SwapFree'}
        return {line.split(':')[0]: line.split(':')[1].strip()
                for line in pathlib.Path('/proc/meminfo').read_text().splitlines()
                if line.split(':')[0] in wanted}
    except OSError:
        return {}


def summarize(rows, total, error_text=None, max_p95=8.0):
    passed = sum(r['passed'] for r in rows)
    mismatch = sum(r['ready_mismatch'] for r in rows)
    p95 = percentile95([r['seconds'] for r in rows])
    if error_text or len(rows) != total:
        decision = 'INCOMPLETE: diagnose transport/server before judging the model'
    elif mismatch or passed < math.ceil(.9 * total):
        decision = 'REVIEW: inspect failed interpretations before implementing execution'
    elif p95 > max_p95:
        decision = 'SLOW: interpretation acceptable in this sample; profile shared workload'
    else:
        decision = 'CANDIDATE: proceed to simulated GPSR integration with this model'
    return dict(completed=len(rows), total=total, passed=passed,
                ready_plan_mismatches=mismatch, p95_seconds=p95,
                truncated_answers=sum(r.get('finish_reason') == 'length' for r in rows),
                answers_with_reasoning=sum(bool(r.get('reasoning_chars')) for r in rows),
                decision=decision, error=error_text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8080', help='Server root, without /v1')
    parser.add_argument('--timeout', type=float, default=20)
    parser.add_argument('--budget', type=float, default=180, help='Total HTTP test budget in seconds')
    parser.add_argument('--max-tokens', type=int, default=None,
                        help='Optional comparison cap; omitted by default, as in Interaction question answering')
    parser.add_argument('--max-p95', type=float, default=8, help='Engineering target, not a rulebook limit')
    parser.add_argument('--output', default='gpsr_probe.json')
    args = parser.parse_args()
    limits = (args.timeout, args.budget, args.max_tokens, args.max_p95)
    if not all(math.isfinite(value) and value > 0 for value in limits if value is not None):
        parser.error('limits must be finite and positive')
    base = args.url.rstrip('/')
    if base.endswith('/v1') or base.endswith('/completions'):
        parser.error('--url must be the server root, for example http://192.168.0.30:8080')
    report = dict(timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  server=base, mode='text_only_no_robot', thinking=False,
                  fixture_version=1, request_profile='server_sampling_no_thinking_v3',
                  sampling='server_defaults', prompt_scope='gpsr_fixture_not_production_nlu',
                  prompt=PROMPT, schema=SCHEMA,
                  timeout=args.timeout, budget=args.budget, max_p95=args.max_p95,
                  max_tokens=args.max_tokens, memory_before=memory(), results=[])
    deadline = time.monotonic() + args.budget
    error_text = None
    stage = 'server discovery'
    print('GPSR PROBE: 16 synthetic commands; no ROS, no movement.', flush=True)
    print(f'Request profile v3: max_tokens={args.max_tokens if args.max_tokens is not None else "omitted (server default)"}; '
          f'timeout={args.timeout:g}s; thinking=false; sampling=server defaults.', flush=True)
    print('Prompt/schema: experimental GPSR fixture, not production single-intent NLU.', flush=True)
    print('Keep Whisper/Vision in their usual operating state for a representative result.', flush=True)
    try:
        models = http_json(base, '/v1/models', min(5, args.budget))
        model = models['data'][0]['id']
        report['model'] = model
        print('Model:', model, flush=True)
        stage = 'warmup'
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Total test budget exhausted')
        report['warmup'] = completion(base, 'Go to the living room.', min(args.timeout, remaining), args.max_tokens)
        print(f"Warmup: {report['warmup']['seconds']:.2f}s (excluded from latency score)", flush=True)
        for item in CASES:
            stage = item['id']
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Total test budget exhausted')
            result = completion(base, item['text'], min(args.timeout, remaining), args.max_tokens)
            checked = evaluate(result['content'], result['finish_reason'], item['expected'])
            row = {**item, **result, **checked}
            report['results'].append(row)
            print(f"{'PASS' if checked['passed'] else 'FAIL'} {item['id']}: "
                  f"{result['seconds']:.2f}s; {checked['reason']}; "
                  f"output_tokens={result['usage'].get('completion_tokens', '?')}; "
                  f"reasoning_chars={result['reasoning_chars']}", flush=True)
            if not checked['passed']:
                print('  INPUT:   ', item['text'], flush=True)
                print('  EXPECTED:', json.dumps(item['expected']), flush=True)
                print('  RECEIVED:', result['content'], flush=True)
    except error.HTTPError as exc:
        error_text = f'{stage}: HTTP {exc.code}: {exc.read(1200).decode(errors="replace")}'
        exc.close()
    except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError) as exc:
        error_text = f'{stage}: {type(exc).__name__}: {exc}'
    except KeyboardInterrupt:
        error_text = f'{stage}: interrupted by operator'
    report['memory_after'] = memory()
    report['summary'] = summarize(report['results'], len(CASES), error_text, args.max_p95)
    output = pathlib.Path(args.output).expanduser()
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    summary = report['summary']
    print('\nSUMMARY:', json.dumps(summary, ensure_ascii=False), flush=True)
    print('Report:', output.resolve(), flush=True)
    if error_text:
        print('Stopped without retrying. A timed-out inference may still be running on the server.', flush=True)
    print('Screening only: thresholds are engineering targets; no physical GPSR validation.', flush=True)
    return 0 if summary['decision'].startswith('CANDIDATE') else 1


if __name__ == '__main__':
    sys.exit(main())
