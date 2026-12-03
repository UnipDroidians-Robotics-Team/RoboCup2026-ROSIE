"""Real procedure ordering with TTS acknowledgements; no ROS graph or movement."""
from types import SimpleNamespace as NS
from unittest.mock import Mock


from rosie_interaction.navigation_follow_executor import NavigationFollowExecutor
from test_interaction_navigation_follow_stage2 import FakeNavigation, FakeVision


class Run:
    def __init__(self):
        self.now = 0.0
        self.nav, self.vision = FakeNavigation(), FakeVision()
        self.say, self.done = Mock(), Mock()
        self.flow = NavigationFollowExecutor(self.nav, self.say, self.done,
            clock=lambda: self.now, vision=self.vision, wait_for_speech=True)

    def finish_speech(self):
        line = self.flow.pending_speech
        assert line
        assert self.flow.speech_finished(line)
        assert not self.flow.speech_finished(line)
        return line


def test_full_route_announces_real_arrivals_and_returns_after_operator_stop():
    r = Run()
    assert r.flow.start('waypoint_1', 'waypoint_2', 'exit', 'entrance')
    assert r.nav.requests == []
    assert "I'm entering" in r.finish_speech()
    assert r.nav.requests == ['entrance']
    assert not r.flow.procedure.entrance_reached
    r.nav.finish(True)
    assert r.flow.procedure.entrance_reached
    assert r.nav.requests == ['entrance']
    assert "I've entered the arena" in r.finish_speech()
    assert r.nav.requests[-1] == 'waypoint_1'
    r.nav.finish(True)
    assert "I've reached waypoint one" in r.finish_speech()
    assert r.nav.requests[-1] == 'waypoint_2'
    r.nav.finish(True)
    assert not r.flow.operator_arrived('Alex')  # Arrival announcement still speaking.
    assert "I've reached waypoint two" in r.finish_speech()
    assert r.flow.operator_arrived('Alex')
    assert r.vision.register_calls == []
    r.finish_speech()
    assert r.vision.register_calls == ['Alex']
    r.vision.finish_register(True, 7)
    r.vision.accept_follow()
    assert "I'm ready to follow you" in r.say.call_args.args[0]
    assert r.flow.operator_requested_stop()
    assert r.nav.requests == ['entrance', 'waypoint_1', 'waypoint_2']
    r.vision.finish_stop(True)
    assert r.nav.requests == ['entrance', 'waypoint_1', 'waypoint_2']
    assert "I've stopped following you" in r.finish_speech()
    assert r.nav.requests[-1] == 'waypoint_2'
    r.nav.finish(True)
    assert "waypoint two again" in r.finish_speech()
    assert r.nav.requests[-1] == 'exit'
    r.done.assert_not_called()
    r.nav.finish(True)
    assert "I've reached the exit and left the arena" in r.say.call_args.args[0]
    assert 'complete.' in r.say.call_args.args[0]
    r.done.assert_called_once_with('completed')
    assert r.nav.requests == ['entrance', 'waypoint_1', 'waypoint_2', 'waypoint_2', 'exit']
    assert r.flow.procedure.stop_location_source == 'operator_command'


def test_cancel_during_arrival_speech_discards_next_leg_and_late_ack():
    r = Run(); r.flow.start('wp1', 'wp2', 'exit'); r.finish_speech()
    r.nav.finish(True)
    old_line = r.flow.pending_speech
    assert r.flow.request_cancel()
    assert not r.flow.speech_finished(old_line)
    assert r.nav.requests == ['entrance']
    r.done.assert_called_once_with('cancelled')


def test_missing_speech_completion_never_starts_navigation():
    r = Run(); r.flow.start('wp1', 'wp2', 'exit')
    r.now = 51; r.flow.update()
    assert r.nav.requests == []
    r.done.assert_called_once_with('failed')


def test_entrance_failure_does_not_announce_entry_or_start_waypoint_one():
    r = Run(); r.flow.start('wp1', 'wp2', 'exit'); r.finish_speech()
    r.nav.finish(False)
    assert r.nav.requests == ['entrance']
    assert not any("I've entered" in call.args[0] for call in r.say.call_args_list)
    r.done.assert_called_once_with('failed')


def test_missing_entrance_rejected_before_any_speech_or_movement():
    r = Run()
    assert not r.flow.start('wp1', 'wp2', 'exit', '')
    assert not r.nav.requests
    r.say.assert_not_called()


def test_node_routes_speech_completion_to_navigation_without_duplicate_start():
    from test_interaction_procedure_activation import TestProcedureNode
    h = TestProcedureNode(); h.setUp()
    try:
        h.configure_navigation_follow()
        h.node.navigation_follow_executor.wait_for_speech = True
        h.node.speech_publisher = Mock()
        accepted, _ = h.node.start_procedure('navigation_follow')
        assert accepted
        h.nav.send_request.assert_not_called()
        assert h.node.speech_publisher.publish.call_count == 1
        h.node._speech_finished(NS(data=h.node.navigation_follow_executor.pending_speech))
        assert h.nav.send_request.call_args.args == ('entrance',)
        assert h.nav.send_request.call_args.kwargs['announce'] is False
    finally:
        h.doCleanups()
