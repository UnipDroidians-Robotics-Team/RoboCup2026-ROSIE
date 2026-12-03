from copy import deepcopy
import json

import pytest

from rosie_interaction.gpsr_execution import GPSRExecution, PlanError, Toolbox, validate_plan


BOX = Toolbox({'kitchen', 'InstructionPoint'}, {'cup', 'bottle'})


def step(tool, **args):
    return dict(tool=tool, args=args)


def plan(*steps, status='ready'):
    return dict(status=status, steps=list(steps))


PLAN = plan(step('navigate', location='kitchen'), step('count_objects', query='cup'),
            step('navigate', location='InstructionPoint'), step('report_count', from_step=1))


@pytest.mark.parametrize('bad', [
    plan(step('navigate', location='garage')),
    plan(step('count_objects', query='unknown')),
    plan(step('count_people', clothing='blue shirt')),
    plan(step('count_people', gender='woman')),
    plan(step('count_people', pose='standing')),
    plan(step('find_person_by_appearance', clothing='blue shirt')),
    plan(step('report_count', count=42)),
    plan(step('report_count', from_step=0)),
    plan(step('navigate', location='kitchen'), step('report_count', from_step=0)),
    plan(step('count_people'), step('report_count', from_step=True)),
    plan(step('count_people'), step('report_count', from_step=-1)),
    plan(step('navigate', location='kitchen'), status='clarify'),
    plan(), {'status': 'ready', 'steps': [], 'python': 'exec(...)'},
    plan(*[step('count_people') for _ in range(17)]),
    'not json', ' ' * 32769,
])
def test_invalid_plan_never_becomes_executable(bad):
    runner = GPSRExecution(BOX)
    with pytest.raises(PlanError):
        runner.start(bad)
    assert runner.next_request() is None
    assert runner.pending is None


def test_later_invalid_step_prevents_first_movement():
    runner = GPSRExecution(BOX)
    bad = plan(step('navigate', location='kitchen'), step('navigate', location='garage'))
    with pytest.raises(PlanError):
        runner.start(bad)
    assert runner.state == 'idle'


def test_disabled_tool_is_rejected_before_execution():
    box = Toolbox(BOX.locations, BOX.objects, {'navigate'})
    with pytest.raises(PlanError):
        validate_plan(PLAN, box)


def test_confirmed_count_propagates_to_report_and_all_steps_are_serial():
    runner = GPSRExecution(BOX)
    assert runner.start(PLAN)
    for tool, output in [('navigate', {}), ('count_objects', {'count': 3}),
                         ('navigate', {}), ('report_count', {})]:
        req = runner.next_request()
        assert req.tool == tool
        assert runner.next_request() is None  # Accepted is not completed.
        assert not runner.start(PLAN)  # No command queue or replacement.
        if tool == 'report_count':
            assert req.args == dict(count=3, subject='cup', from_step=1)
        assert runner.complete(req.ticket, True, output)
        assert not runner.complete(req.ticket, True, output)  # Duplicate.
    assert runner.state == 'completed'
    assert runner.next_request() is None


def test_failure_never_runs_the_remaining_steps_or_speaks_success():
    runner = GPSRExecution(BOX)
    runner.start(PLAN)
    req = runner.next_request()
    runner.complete(req.ticket, False)
    assert runner.state == 'failed'
    assert runner.next_request() is None
    assert not any(e['event'] == 'plan_completed' for e in runner.events)


@pytest.mark.parametrize('output', [{'count': -1}, {'count': True}, {'count': '3'},
                                   {'count': 1.5}, {}, {'count': 2, 'untrusted': 'text'}])
def test_invalid_counts_are_not_reported(output):
    runner = GPSRExecution(BOX)
    runner.start(plan(step('count_people'), step('report_count', from_step=0)))
    req = runner.next_request()
    runner.complete(req.ticket, True, output)
    assert runner.state == 'failed'
    assert runner.next_request() is None


def test_zero_people_is_a_valid_observation():
    runner = GPSRExecution(BOX)
    runner.start(plan(step('count_people'), step('report_count', from_step=0)))
    runner.complete(runner.next_request().ticket, True, {'count': 0})
    assert runner.next_request().args['count'] == 0


def test_cancel_waits_for_terminal_confirmation_and_discards_late_success():
    runner = GPSRExecution(BOX)
    runner.start(PLAN)
    req = runner.next_request()
    assert runner.stop() == req.ticket
    assert runner.state == 'stopping'
    assert not runner.start(PLAN)
    assert runner.next_request() is None
    assert not runner.confirm_stopped('different-ticket')
    assert runner.complete(req.ticket, True)
    assert runner.state == 'canceled'
    assert runner.next_request() is None
    runner.start(PLAN)
    new = runner.next_request()
    assert new.ticket != req.ticket
    assert not runner.complete(req.ticket, True)
    assert runner.pending.ticket == new.ticket


def test_timeout_does_not_claim_physical_stop_or_start_another_goal():
    now = [0.0]
    runner = GPSRExecution(BOX, clock=lambda: now[0], step_timeout=5)
    runner.start(PLAN)
    req = runner.next_request()
    now[0] = 6
    assert runner.tick() == req.ticket
    assert runner.state == 'stopping'
    assert runner.next_request() is None
    assert not runner.start(PLAN)
    assert runner.confirm_stopped(req.ticket)
    assert runner.state == 'timed_out'


def test_late_completion_without_tick_still_obeys_deadline():
    now = [0.0]
    runner = GPSRExecution(BOX, clock=lambda: now[0], step_timeout=5)
    runner.start(PLAN)
    req = runner.next_request()
    now[0] = 6
    runner.complete(req.ticket, True)
    assert runner.state == 'timed_out'
    assert runner.next_request() is None


@pytest.mark.parametrize('status', ['clarify', 'unsupported'])
def test_rejected_requests_have_no_execution(status):
    runner = GPSRExecution(BOX)
    assert runner.start(plan(status=status))
    assert runner.state == status
    assert runner.next_request() is None


def test_stop_between_steps_does_not_dispatch_next_step():
    runner = GPSRExecution(BOX)
    runner.start(PLAN)
    runner.complete(runner.next_request().ticket, True)
    assert runner.stop() is None
    assert runner.state == 'canceled'
    assert runner.next_request() is None


def test_tool_disappearance_stops_execution():
    runner = GPSRExecution(BOX)
    runner.start(PLAN)
    assert runner.next_request(available_tools=set()) is None
    assert runner.state == 'failed'


def test_caller_cannot_mutate_validated_plan_or_pending_request():
    proposal = deepcopy(PLAN)
    runner = GPSRExecution(BOX)
    runner.start(proposal)
    proposal['steps'][0]['args']['location'] = 'garage'
    req = runner.next_request()
    req.args['location'] = 'garage'
    assert runner.pending.args['location'] == 'kitchen'


def test_json_plan_and_unknown_toolbox_definition():
    assert validate_plan(json.dumps(PLAN), BOX) == PLAN
    with pytest.raises(ValueError):
        Toolbox(BOX.locations, BOX.objects, {'invented_tool'})


def test_untyped_result_is_not_confirmation_of_cancellation():
    runner = GPSRExecution(BOX)
    runner.start(PLAN)
    req = runner.next_request()
    runner.stop()
    assert not runner.complete(req.ticket, 'success')
    assert runner.state == 'stopping'
    assert not runner.start(PLAN)
    assert runner.complete(req.ticket, False)
    assert runner.state == 'canceled'
