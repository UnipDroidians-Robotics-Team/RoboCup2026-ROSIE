"""Check Restaurant against Navigation source and generated ROS messages.

No DDS, map writes or robot motion. Load only the actual server's pose and
registration methods, replacing persistence and transport with test doubles.
"""

import ast
from concurrent.futures import Future
import importlib.util
from pathlib import Path
from types import SimpleNamespace as Box
import unicodedata
from unittest.mock import Mock

import pytest

from rosie_interaction.restaurant_bar_location import RestaurantBarLocation


PACKAGE = Path(__file__).resolve().parents[1]
REPO = PACKAGE.parents[1]
SERVER = (REPO.parent / 'home-ROSIE-navigation/rosie_map_manager'
          '/rosie_map_manager/map_manager_node.py')


@pytest.fixture
def server_tree():
    if not SERVER.is_file():
        pytest.skip('Sibling Navigation checkout required for contract check')
    return ast.parse(SERVER.read_text())


def test_restaurant_endpoint_matches_navigation_and_preflight(server_tree):
    endpoints = [call.args[1].value for call in ast.walk(server_tree)
                 if isinstance(call, ast.Call)
                 and isinstance(call.func, ast.Attribute)
                 and call.func.attr == 'create_service'
                 and len(call.args) >= 2
                 and isinstance(call.args[0], ast.Name)
                 and call.args[0].id == 'AddLocation']
    assert len(endpoints) == 1
    endpoint = endpoints[0]
    node_tree = ast.parse((PACKAGE / 'rosie_interaction/interaction_node.py').read_text())
    defaults = [call.args[1].value for call in ast.walk(node_tree)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == 'declare_parameter'
                and len(call.args) >= 2
                and isinstance(call.args[0], ast.Constant)
                and call.args[0].value == 'restaurant.add_location_service']
    assert defaults == [endpoint]
    yaml = pytest.importorskip('yaml')
    for filename in ('restaurant_params.example.yaml', 'competition_params.example.yaml'):
        parameters = yaml.safe_load((PACKAGE / 'config' / filename).read_text())
        assert parameters['rosie_interaction']['ros__parameters'][
            'restaurant.add_location_service'] == endpoint
    spec = importlib.util.spec_from_file_location('restaurant_preflight',
                                                 REPO / 'tools/rosie_preflight.py')
    preflight = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preflight)
    assert [row[1] for row in preflight.COMPETITION
            if row[2] == 'rosie_map_interfaces/srv/AddLocation'] == [endpoint]


@pytest.mark.parametrize('name', ['bar', 'restaurant_table_1'])
@pytest.mark.parametrize('active_map', [True, False])
def test_measured_pose_accepted_by_real_server_logic(server_tree, name, active_map):
    srv = pytest.importorskip('rosie_map_interfaces.srv').AddLocation
    serialization = pytest.importorskip('rclpy.serialization')
    selected = [node for node in ast.walk(server_tree)
                if isinstance(node, ast.FunctionDef)
                and node.name in ('normalize', '_pose_from_source', 'add_location_callback')]
    assert len(selected) == 3
    namespace = {'unicodedata': unicodedata}
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(SERVER), 'exec'), namespace)
    server = Box(semantic={'locations': {}}, _ensure_active=lambda: active_map,
                 _region_for_point=lambda x, y: 'dining_room',
                 _write_semantic=Mock(), _publish_all=Mock(), get_logger=Mock())
    server._pose_from_source = lambda *args: namespace['_pose_from_source'](server, *args)

    def roundtrip(message):
        return serialization.deserialize_message(
            serialization.serialize_message(message), type(message))

    def send(request):
        response = namespace['add_location_callback'](server, roundtrip(request), srv.Response())
        future = Future()
        future.set_result(roundtrip(response))
        return future

    client = Mock()
    client.service_is_ready.return_value = True
    client.call_async.side_effect = send
    tf = Mock()
    tf.lookup_transform.return_value = Box(
        header=Box(stamp=Box(sec=100, nanosec=0)),
        transform=Box(translation=Box(x=1.2, y=-0.6),
                      rotation=Box(x=0., y=0., z=0., w=1.)))
    registrar = RestaurantBarLocation(client, tf, srv.Request, lambda: None,
                                      clock=lambda: 101.)
    finished = Mock()
    assert registrar.register(name, finished)
    finished.assert_called_once_with(active_map)
    if active_map:
        assert server.semantic['locations'][name] == {
            'x': 1.2, 'y': -0.6, 'yaw': 0., 'region': 'dining_room', 'aliases': []}
        server._write_semantic.assert_called_once()
    else:
        assert not server.semantic['locations']
        server._write_semantic.assert_not_called()
