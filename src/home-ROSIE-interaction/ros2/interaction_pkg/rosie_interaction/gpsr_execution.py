"""GPSR execution core, isolated from ROS, HTTP, microphones and actuators.

Only an external adapter can execute Requests. This module never imports or
starts those adapters. Current tool names mirror existing requester operations;
report_count is an Interaction operation over a confirmed service result.

This validates tool contracts, NOT whether a proposed plan faithfully represents
the utterance. Language understanding, room-wide search, the referee-controlled
three-command session and real ROS adapters remain separate integration work.
All public transitions are serialized. No queue of new user commands exists.
"""
from collections import deque
from copy import deepcopy
from dataclasses import dataclass
import json
import math
from threading import RLock
import time
import uuid


# References only: their presence here does not prove a server is running.
TOOL_REFERENCES = {
    'navigate': '/rosie/navigation/navigate_to_location',
    'count_people': '/rosie/vision/count_people',
    'count_objects': '/rosie/vision/count_object',
    'report_count': 'Interaction TTS using a confirmed count',
}
MAX_STEPS = 16
MAX_PLAN_BYTES = 32768
MAX_EVENTS = 128
COUNTERS = frozenset(('count_people', 'count_objects'))
ACTIVE = frozenset(('ready', 'waiting', 'stopping'))


class PlanError(ValueError):
    """Invalid/unsupported plan; no tool may be dispatched."""


@dataclass(frozen=True)
class Toolbox:
    locations: frozenset
    objects: frozenset
    enabled: frozenset = frozenset(TOOL_REFERENCES)

    def __post_init__(self):
        for name in ('locations', 'objects', 'enabled'):
            values = getattr(self, name)
            if isinstance(values, str) or not all(isinstance(v, str) and v.strip() for v in values):
                raise ValueError(f'{name} must contain nonempty strings')
            object.__setattr__(self, name, frozenset(values))
        if not self.enabled <= TOOL_REFERENCES.keys():
            raise ValueError('Unknown enabled tool')


def validate_plan(proposal, toolbox):
    """Reject the entire plan before dispatch, including invalid later steps."""
    try:
        encoded = proposal if isinstance(proposal, str) else json.dumps(proposal, allow_nan=False)
        if len(encoded.encode('utf-8')) > MAX_PLAN_BYTES:
            raise PlanError('Plan exceeds size limit')
        plan = json.loads(encoded)
    except (TypeError, ValueError, RecursionError) as exc:
        raise PlanError(f'Invalid JSON plan: {exc}') from exc
    if not isinstance(plan, dict) or set(plan) != {'status', 'steps'}:
        raise PlanError('Expected only status and steps')
    if plan['status'] not in ('ready', 'clarify', 'unsupported'):
        raise PlanError('Unknown plan status')
    steps = plan['steps']
    if not isinstance(steps, list) or len(steps) > MAX_STEPS:
        raise PlanError('Invalid step list')
    if plan['status'] != 'ready':
        if steps:
            raise PlanError('Non-executable requests must have no steps')
        return plan
    if not steps:
        raise PlanError('Ready requires at least one step')
    for index, item in enumerate(steps):
        if not isinstance(item, dict) or set(item) != {'tool', 'args'}:
            raise PlanError(f'Step {index}: expected tool and args')
        tool, args = item['tool'], item['args']
        if not isinstance(tool, str) or tool not in toolbox.enabled:
            raise PlanError(f'Step {index}: tool unavailable')
        if not isinstance(args, dict):
            raise PlanError(f'Step {index}: args must be an object')
        if tool == 'navigate':
            valid = (set(args) == {'location'} and isinstance(args['location'], str)
                     and args['location'] in toolbox.locations)
        elif tool == 'count_objects':
            valid = (set(args) == {'query'} and isinstance(args['query'], str)
                     and args['query'] in toolbox.objects)
        elif tool == 'count_people':
            valid = not args  # No appearance, clothing, age, gender or pose filters.
        else:  # report_count: the LLM cannot supply a fabricated count.
            source = args.get('from_step')
            valid = (set(args) == {'from_step'} and type(source) is int
                     and 0 <= source < index and steps[source]['tool'] in COUNTERS)
        if not valid:
            raise PlanError(f'Step {index}: unsupported arguments or result reference')
    return plan


@dataclass(frozen=True)
class Request:
    ticket: str
    index: int
    tool: str
    args: dict


class GPSRExecution:
    """Pull one request, submit terminal result, then pull the next request.

    A ROS adapter must call complete only on terminal action/service/TTS results,
    never on goal acceptance. stop/tick retain the pending ticket until actual
    termination is confirmed. A cancellation acknowledgement alone is not that
    confirmation. Existing requesters will need adapters to enforce this contract.
    """

    def __init__(self, toolbox, *, clock=time.monotonic, step_timeout=90):
        if not math.isfinite(step_timeout) or step_timeout <= 0:
            raise ValueError('step_timeout must be finite and positive')
        self.toolbox, self.clock, self.step_timeout = toolbox, clock, step_timeout
        self._lock = RLock()
        self.state = 'idle'
        self._steps = []
        self._results = {}
        self._pending = None
        self._events = deque(maxlen=MAX_EVENTS)
        self._index = 0
        self._run = ''
        self._deadline = None
        self._stop_outcome = None

    @property
    def pending(self):
        with self._lock:
            return deepcopy(self._pending)

    @property
    def events(self):
        with self._lock:
            return deepcopy(list(self._events))

    def _record(self, event, **data):
        self._events.append(dict(event=event, **data))

    def start(self, proposal):
        with self._lock:
            if self.state in ACTIVE:
                return False  # Never enqueue or replace an ongoing command.
            plan = validate_plan(proposal, self.toolbox)
            self._steps, self._results = plan['steps'], {}
            self._index, self._pending, self._deadline = 0, None, None
            self._stop_outcome = None
            self._run = uuid.uuid4().hex
            self._events.clear()
            self.state = plan['status']
            self._record('plan_validated', status=self.state)
            return True

    def next_request(self, available_tools=None):
        """Readiness may be supplied by a future adapter immediately before send."""
        with self._lock:
            if self.state != 'ready':
                return None
            item = self._steps[self._index]
            if available_tools is not None and item['tool'] not in available_tools:
                self.state = 'failed'
                self._record('tool_unavailable', index=self._index, tool=item['tool'])
                return None
            args = deepcopy(item['args'])
            if item['tool'] == 'report_count':
                source = args['from_step']
                observation = self._results[source]
                original = self._steps[source]
                args = dict(count=observation['count'],
                            subject=('people' if original['tool'] == 'count_people'
                                     else original['args']['query']),
                            from_step=source)
            self._pending = Request(f'{self._run}:{self._index}', self._index, item['tool'], args)
            self._deadline = self.clock() + self.step_timeout
            self.state = 'waiting'
            self._record('requested', index=self._index, tool=item['tool'], args=deepcopy(args))
            return deepcopy(self._pending)

    def complete(self, ticket, success, output=None):
        with self._lock:
            if self._pending is None or ticket != self._pending.ticket:
                return False  # Late, duplicate or previous-run result.
            if type(success) is not bool:
                # Not terminal evidence: require explicit termination confirmation.
                self._request_stop('failed')
                return False
            if self.state == 'stopping':
                # A terminal result establishes that this request has ended;
                # it cannot advance a plan the operator already canceled.
                return self.confirm_stopped(ticket)
            if self.state != 'waiting':
                return False
            if self.clock() >= self._deadline:
                self._request_stop('timed_out')
                return self.confirm_stopped(ticket)
            output = {} if output is None else output
            valid = isinstance(output, dict) and not output
            if self._pending.tool in COUNTERS:
                valid = (isinstance(output, dict) and set(output) == {'count'}
                         and type(output['count']) is int and 0 <= output['count'] <= 2147483647)
            if not success or not valid:
                self.state = 'failed'
                self._record('step_failed', index=self._index, invalid_result=success and not valid)
                self._pending = None
                return True
            self._results[self._index] = deepcopy(output)
            self._record('confirmed', index=self._index, output=deepcopy(output))
            self._pending = None
            self._index += 1
            self.state = 'completed' if self._index == len(self._steps) else 'ready'
            if self.state == 'completed':
                self._record('plan_completed')
            return True

    def _request_stop(self, outcome):
        if self.state == 'stopping':
            return self._pending.ticket
        self._stop_outcome = outcome
        if self._pending is None:
            self.state = outcome
            self._record(outcome)
            return None
        self.state = 'stopping'
        self._record('stop_requested', outcome=outcome, ticket=self._pending.ticket)
        return self._pending.ticket

    def stop(self):
        """Return the pending ticket to cancel, not an assertion of physical stop."""
        with self._lock:
            if self.state not in ACTIVE:
                return None
            return self._request_stop('canceled')

    def tick(self):
        with self._lock:
            if self.state == 'waiting' and self.clock() >= self._deadline:
                return self._request_stop('timed_out')
            return None

    def confirm_stopped(self, ticket):
        with self._lock:
            if self.state != 'stopping' or self._pending is None or ticket != self._pending.ticket:
                return False
            self._pending = None
            self.state = self._stop_outcome
            self._record(self.state)
            return True
