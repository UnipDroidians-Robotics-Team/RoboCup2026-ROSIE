#!/usr/bin/env python3
"""Qwen goal extraction + local fake execution. No ROS and no robot movement.

Reduced pilot, not comparable to the old 16-command full-planner score. Map and
object names are fictional fixtures. No actual map or interface is modified.
"""
import argparse
import json
import math
from pathlib import Path
import sys
import time
from http.client import HTTPException
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ros2' / 'interaction_pkg'))
from rosie_interaction.gpsr_execution import GPSRExecution, Toolbox
from rosie_interaction.gpsr_interpreter import http_json, interpret


BOX = Toolbox({'kitchen', 'bedroom', 'living_room', 'InstructionPoint'}, {'cup', 'bottle'})


def goal(kind, location, obj=''):
    return dict(kind=kind, location=location, object=obj)


def case(text, *goals, status='ready'):
    return dict(text=text, expected=dict(status=status, goals=list(goals)))


CASES = [
    case('Go to the kitchen.', goal('go', 'kitchen')),
    case('Go to the bedroom, then go to the kitchen.', goal('go', 'bedroom'), goal('go', 'kitchen')),
    case('Count the cups in the kitchen and tell me how many you found.', goal('count_objects', 'kitchen', 'cup')),
    case('Tell me how many people are in the living room.', goal('count_people', 'living_room')),
    case('Count the cups in the kitchen, then count the bottles in the bedroom.',
         goal('count_objects', 'kitchen', 'cup'), goal('count_objects', 'bedroom', 'bottle')),
    case('Before going to the bedroom, count the people in the kitchen.',
         goal('count_people', 'kitchen'), goal('go', 'bedroom')),
    case('Go there.', status='clarify'),
    case('Count the cups.', status='clarify'),
    case('Go to the garage.', status='unsupported'),
    case('Find the person wearing a blue shirt in the living room.', status='unsupported'),
    case('Count the tall people in the kitchen.', status='unsupported'),
    case('Count the cups in the kitchen and bring me a bottle.', status='unsupported'),
]


def simulate(plan):
    runner = GPSRExecution(BOX)
    runner.start(plan)
    for _ in range(16):
        req = runner.next_request()
        if req is None:
            break
        runner.complete(req.ticket, True, {'count': 3} if req.tool.startswith('count_') else {})
    return dict(state=runner.state, events=runner.events, counts_are_simulated=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://192.168.0.30:8080', help='Server root without /v1')
    parser.add_argument('--expect-model', default='1.7B', help='Expected substring in /v1/models id')
    parser.add_argument('--output', default='gpsr_interpreter_probe.json')
    parser.add_argument('--timeout', type=float, default=20)
    parser.add_argument('--budget', type=float, default=180)
    args = parser.parse_args()
    if not all(math.isfinite(x) and x > 0 for x in (args.timeout, args.budget)):
        parser.error('Timeout and budget must be finite and positive')
    base = args.url.rstrip('/')
    report = dict(scope='reduced_pilot_no_ros_simulated_results', results=[], error=None)
    deadline = time.monotonic() + args.budget
    print('REDUCED PILOT: Qwen extraction -> validated tools -> FAKE execution; NO MOVEMENT.', flush=True)
    print('No client token cap; thinking=false; server-default sampling.', flush=True)
    print('Fictional locations/objects. Appearance refusals are reported separately from Qwen scores.', flush=True)
    try:
        model = http_json(base + '/v1/models', timeout=min(5, args.budget))['data'][0]['id']
        report['model'] = model
        print('Model:', model, flush=True)
        if args.expect_model.casefold() not in model.casefold():
            raise ValueError(f'Expected {args.expect_model}; stopping before model requests')
        for index, item in enumerate(CASES, 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Diagnostic budget exhausted')
            result = interpret(item['text'], BOX, base + '/v1/chat/completions',
                               timeout=min(args.timeout, remaining))
            correct = result['error'] is None and result['proposal'] == item['expected']
            # Simulate only accurately interpreted fixture cases. This is a test
            # oracle, not a deployable runtime guarantee about arbitrary speech.
            execution = simulate(result['plan']) if correct else None
            if execution is not None:
                correct = execution['state'] == ('completed' if item['expected']['status'] == 'ready'
                                                  else item['expected']['status'])
            row = dict(**item, **result, passed=correct, simulation=execution)
            report['results'].append(row)
            print(f"{'PASS' if correct else 'FAIL'} {index:02}: {result['source']} "
                  f"{result['seconds']:.2f}s | {item['text']}", flush=True)
            if not correct:
                print('  EXPECTED:', json.dumps(item['expected']), flush=True)
                print('  RECEIVED:', result.get('raw', result['proposal']), flush=True)
                print('  BLOCK:', result['error'], flush=True)
    except (OSError, URLError, HTTPException, ValueError, KeyError, IndexError, TypeError) as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    except KeyboardInterrupt:
        report['error'] = 'Interrupted by operator'
    rows = report['results']
    report['summary'] = dict(completed=len(rows), total=len(CASES),
                            qwen_passed=sum(r['passed'] and r['source'] == 'qwen' for r in rows),
                            qwen_cases=sum(r['source'] == 'qwen' for r in rows),
                            policy_passed=sum(r['passed'] and r['source'] == 'policy' for r in rows),
                            execution_simulations=sum(r['simulation'] is not None and
                                                      r['simulation']['state'] == 'completed' for r in rows),
                            error=report['error'])
    Path(args.output).expanduser().write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print('SUMMARY:', json.dumps(report['summary']), flush=True)
    print('No retries, no action dispatch. This pilot does not validate the complete GPSR task.', flush=True)
    return 0 if not report['error'] and len(rows) == len(CASES) and all(r['passed'] for r in rows) else 1


if __name__ == '__main__':
    sys.exit(main())
