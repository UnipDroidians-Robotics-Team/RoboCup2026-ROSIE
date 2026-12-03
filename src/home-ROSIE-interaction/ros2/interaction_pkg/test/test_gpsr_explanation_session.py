import time
from threading import Event
from unittest.mock import Mock

from rosie_interaction.gpsr_explanation_session import (
    GPSRExplanationSession, START, COMPLETE, CANCELED,
)
from test_gpsr_explanation import plan


def make_session(explain=None):
    return GPSRExplanationSession(Mock(), Mock(), record=Mock(),
                                  explain=explain or Mock(return_value=plan()))


def finish_speech(session):
    assert session.pending_speech is not None
    session.speech_finished(session.pending_speech)


def finish_http(session):
    limit = time.monotonic() + 2
    while session.worker.pending and not session.worker.pending[1].done() and time.monotonic() < limit:
        time.sleep(.001)
    assert session.worker.pending is None or session.worker.pending[1].done()
    session.update()


def test_exactly_three_commands_then_complete_without_continuation():
    session = make_session()
    assert session.start()
    assert not session.answer('Count cups in kitchen')
    finish_speech(session)
    for index in range(3):
        assert session.answer('Count cups in kitchen')
        assert session.worker.pending[1].deadline is None
        finish_http(session)
        assert not session.answer('Go to bedroom')
        assert (COMPLETE in session.pending_speech) == (index == 2)
        assert 'Would you like to continue' not in session.pending_speech
        finish_speech(session)
        if index < 2:
            session.worker.clock = lambda: time.monotonic() + 10**6
            session.update()
            assert session.state == 'command'
    assert session.answered == 3
    assert session.explain.call_count == 3
    assert session.explain.call_args.kwargs == {'timeout': None}
    assert not session.active
    session.on_finished.assert_called_once_with('completed')
    assert not session.answer('yes')
    assert not session.answer('Go to bedroom')
    assert session.explain.call_count == 3


def test_clarification_does_not_consume_a_command():
    session = make_session(Mock(return_value={
        'status': 'clarify', 'category': 'navigation', 'steps': []}))
    session.start()
    finish_speech(session)
    session.answer('Go there')
    finish_http(session)
    finish_speech(session)
    assert session.answered == 0
    assert session.state == 'command'


def test_network_failure_keeps_session_and_does_not_count_as_answer():
    session = make_session(Mock(side_effect=ConnectionRefusedError('server offline')))
    session.start()
    finish_speech(session)
    session.answer('Go to kitchen')
    finish_http(session)
    assert "couldn't prepare" in session.pending_speech
    finish_speech(session)
    assert session.state == 'command'
    assert session.answered == 0
    session.on_finished.assert_not_called()


def test_stop_during_speech_sequences_cancellation_and_holds_selection():
    session = make_session()
    session.start()
    session.cancel()
    assert session.pending_speech == START
    assert session.active
    finish_speech(session)
    assert session.pending_speech == CANCELED
    session.on_finished.assert_not_called()
    finish_speech(session)
    session.on_finished.assert_called_once_with('canceled')


def test_cancel_pending_http_never_applies_late_result_or_creates_second_call():
    released = Event()
    def slow(text, **kwargs):
        assert released.wait(2)
        return plan()
    session = make_session(slow)
    try:
        session.start()
        finish_speech(session)
        session.answer('Count cups in kitchen')
        assert not session.answer('Go to bedroom')
        session.cancel()
        finish_speech(session)
        assert not session.active
        assert not session.start()  # Same HTTP request still occupies the one GPSR slot.
    finally:
        released.set()
    finish_http(session)
    session.say.assert_any_call(CANCELED)
    assert session.say.call_count == 2  # start + cancel, no obsolete plan
    assert session.start()


def test_stale_or_repeated_speech_completion_does_not_increment_count():
    session = make_session()
    session.start()
    session.speech_finished('unrelated speech')
    assert session.state == 'speaking'
    finish_speech(session)
    session.speech_finished(START)
    assert session.state == 'command'
    assert session.answered == 0
