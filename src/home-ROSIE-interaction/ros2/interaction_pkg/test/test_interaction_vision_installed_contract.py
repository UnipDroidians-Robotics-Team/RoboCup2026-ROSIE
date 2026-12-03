"""Use generated Vision messages and CDR serialization, with no DDS or robot goals.

Source install/setup.bash before running. Only the transport is mocked; wrong
imports, addresses or message fields must fail against installed interfaces.
"""
import importlib.util
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import xml.etree.ElementTree as ET

import pytest


PACKAGE = Path(__file__).resolve().parents[1]
REPO = PACKAGE.parents[1]
ACTION_ENDPOINTS = {
    'FollowPerson': '/rosie/vision/follow_person',
    'RegisterPerson': '/rosie/person/register',
    'FindObject': '/rosie/vision/find_object',
    'ApproachRaisedHand': '/rosie/vision/approach_raised_hand',
}
SERVICE_ENDPOINTS = {
    'StopFollowing': '/rosie/vision/stop_following',
    'CountPeople': '/rosie/vision/count_people',
    'CountObject': '/rosie/vision/count_object',
}


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def contract(monkeypatch):
    actions = pytest.importorskip('rosie_vision_interfaces.action')
    services = pytest.importorskip('rosie_vision_interfaces.srv')
    serialization = pytest.importorskip('rclpy.serialization')
    module = load_module(PACKAGE / 'rosie_interaction/vision_request.py', 'vision_contract')
    connections = {}
    def client(node, cls, endpoint):
        # Assert the production code really imported the generated class.
        expected = actions if cls.__name__ in ACTION_ENDPOINTS else services
        assert cls is getattr(expected, cls.__name__)
        cls.__class__.__import_type_support__()
        transport = Mock()
        transport.wait_for_server.return_value = True
        transport.wait_for_service.return_value = True
        transport.send_goal_async.return_value = Future()
        transport.call_async.return_value = Future()
        connections[cls.__name__] = (endpoint, transport)
        return transport
    monkeypatch.setattr(module, 'ActionClient', client)
    node = Mock()
    node.create_client.side_effect = lambda cls, endpoint: client(node, cls, endpoint)
    requester = module.VisionRequester(node, Mock())
    assert {name: endpoint for name, (endpoint, _) in connections.items()} == {
        **ACTION_ENDPOINTS, **SERVICE_ENDPOINTS}
    node.get_logger().warning.assert_not_called()
    def roundtrip(message):
        return serialization.deserialize_message(
            serialization.serialize_message(message), type(message))
    return SimpleNamespace(requester=requester, actions=actions, services=services,
                           connections=connections, roundtrip=roundtrip)


@pytest.mark.parametrize('name,method,args,expected', [
    ('FollowPerson', 'send_follow_request', ('Alice',), {'name': 'Alice', 'id': -1}),
    ('RegisterPerson', 'send_register_request', ('Alice',), {'name': 'Alice', 'track_id': -1}),
    ('FindObject', 'send_find_object_request', ('bottle',), {'query': 'bottle', 'min_confidence': .5}),
    ('ApproachRaisedHand', 'send_approach_request', (), {'distance': 1.0, 'tolerance': .2}),
])
def test_generated_action_goal_feedback_result(contract, name, method, args, expected):
    requester = contract.requester
    assert getattr(requester, method)(*args)
    _, transport = contract.connections[name]
    goal = transport.send_goal_async.call_args.args[0]
    cls = getattr(contract.actions, name)
    assert type(goal) is cls.Goal
    goal = contract.roundtrip(goal)
    for field, value in expected.items():
        assert getattr(goal, field) == value
    assert goal.timeout_seconds > 0
    handle = Mock(accepted=True)
    result_future = Future()
    handle.get_result_async.return_value = result_future
    transport.send_goal_async.return_value.set_result(handle)
    feedback = cls.Feedback(state='FOLLOWING' if name == 'FollowPerson' else 'STARTING')
    transport.send_goal_async.call_args.kwargs['feedback_callback'](
        SimpleNamespace(feedback=contract.roundtrip(feedback)))
    result = cls.Result(success=True, code='SUCCEEDED', message='Contract test')
    for field, value in (('person_id', 7), ('selected_id', 7), ('found', True)):
        if hasattr(result, field):
            setattr(result, field, value)
    result_future.set_result(SimpleNamespace(status=4, result=contract.roundtrip(result)))
    assert not requester.is_active()
    requester.node.get_logger().error.assert_not_called()


@pytest.mark.parametrize('name,method,args', [
    ('CountPeople', 'send_count_people_request', ()),
    ('CountObject', 'send_count_object_request', ('bottle',)),
    ('StopFollowing', '_request_stop', ()),
])
def test_generated_service_request_response(contract, name, method, args):
    requester = contract.requester
    getattr(requester, method)(*args)
    _, transport = contract.connections[name]
    cls = getattr(contract.services, name)
    request = transport.call_async.call_args.args[0]
    assert type(contract.roundtrip(request)) is cls.Request
    response = cls.Response(success=True, message='Contract test')
    if hasattr(response, 'count'):
        response.count = 2
    transport.call_async.return_value.set_result(contract.roundtrip(response))
    assert not requester.count_pending
    requester.node.get_logger().error.assert_not_called()


def test_manifest_and_preflight_match_vision_endpoints():
    dependencies = [element.text for element in ET.parse(PACKAGE / 'package.xml').getroot()
                    if element.tag.endswith('depend')]
    assert 'rosie_vision_interfaces' in dependencies
    assert 'rosie_interfaces' not in dependencies
    preflight = load_module(REPO / 'tools/rosie_preflight.py', 'vision_preflight_contract')
    for kind, endpoints in (('action', ACTION_ENDPOINTS), ('service', SERVICE_ENDPOINTS)):
        for name, endpoint in endpoints.items():
            suffix = 'action' if kind == 'action' else 'srv'
            assert any(row[:3] == (kind, endpoint, f'rosie_vision_interfaces/{suffix}/{name}')
                       for row in preflight.COMPETITION)
