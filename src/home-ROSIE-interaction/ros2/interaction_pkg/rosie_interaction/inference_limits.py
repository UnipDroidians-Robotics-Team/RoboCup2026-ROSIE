"""Per-inference transport budget, without changing the public client API."""
from contextlib import contextmanager
from threading import local
import time


_current = local()


class RequestExpired(TimeoutError):
    """The input is too old to issue or apply another model request."""


@contextmanager
def inference_scope(deadline=None, clock=None, cancel_event=None):
    previous = getattr(_current, 'attempt', None)
    attempt = {'deadline': deadline, 'clock': clock or time.monotonic,
               'transport_failed': False, 'cancel_event': cancel_event}
    _current.attempt = attempt
    try:
        yield attempt
    finally:
        _current.attempt = previous


def transport_timeout(configured):
    attempt = getattr(_current, 'attempt', None)
    if (attempt is not None and attempt['cancel_event'] is not None
            and attempt['cancel_event'].is_set()):
        raise RequestExpired('Request canceled before the HTTP call')
    if attempt is None or attempt['deadline'] is None:
        return configured
    remaining = attempt['deadline'] - attempt['clock']()
    if remaining <= 0:
        raise RequestExpired('Request validity elapsed before the HTTP call')
    return min(configured, remaining)


def note_transport_failure(exc):
    attempt = getattr(_current, 'attempt', None)
    if attempt is not None and not isinstance(exc, RequestExpired):
        attempt['transport_failed'] = True
