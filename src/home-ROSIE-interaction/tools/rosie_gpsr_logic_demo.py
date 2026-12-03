#!/usr/bin/env python3
"""Offline executor demo: authored plans and fake results, no LLM/ROS/network."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ros2' / 'interaction_pkg'))
from rosie_interaction.gpsr_execution import GPSRExecution, PlanError, Toolbox


def sample_plan():
    # Fictional map labels. No actual map or service is read or modified.
    return {'status': 'ready', 'steps': [
        {'tool': 'navigate', 'args': {'location': 'kitchen'}},
        {'tool': 'count_objects', 'args': {'query': 'cup'}},
        {'tool': 'navigate', 'args': {'location': 'InstructionPoint'}},
        {'tool': 'report_count', 'args': {'from_step': 1}},
    ]}


def main():
    print('SIMULATION ONLY: authored plans, fake tool results, no Qwen, no ROS, no movement.')
    box = Toolbox({'kitchen', 'InstructionPoint'}, {'cup'})
    outcomes = []
    for scenario in ('success', 'navigation_failure', 'cancel', 'unsupported_tool'):
        runner = GPSRExecution(box)
        proposal = sample_plan()
        if scenario == 'unsupported_tool':
            proposal['steps'] = [{'tool': 'find_person_by_appearance',
                                  'args': {'clothing': 'blue shirt'}}]
        print(f'\nSCENARIO: {scenario}')
        try:
            runner.start(proposal)
        except PlanError as exc:
            print(f'REJECTED before execution: {exc}')
            print('Example refusal: I cannot identify people by physical appearance.')
            outcomes.append(scenario == 'unsupported_tool' and runner.pending is None)
            continue
        while True:
            req = runner.next_request()
            if req is None:
                break
            print(f'SIMULATED request {req.index}: {req.tool} {json.dumps(req.args)}')
            if scenario == 'cancel':
                runner.stop()
                print(f'Waiting for simulated terminal stop: {runner.state}')
                runner.confirm_stopped(req.ticket)
                break
            if scenario == 'navigation_failure':
                runner.complete(req.ticket, False)
                break
            result = {'count': 3} if req.tool == 'count_objects' else {}
            if req.tool == 'report_count':
                print(f"Simulated speech: I counted {req.args['count']} cups in the camera view.")
            runner.complete(req.ticket, True, result)
        expected = {'success': 'completed', 'navigation_failure': 'failed', 'cancel': 'canceled'}[scenario]
        print(f'FINAL: {runner.state}; expected: {expected}')
        outcomes.append(runner.state == expected)
    print(f'\nRESULT: {sum(outcomes)}/{len(outcomes)} simulated scenarios passed')
    return 0 if all(outcomes) else 1


if __name__ == '__main__':
    sys.exit(main())
