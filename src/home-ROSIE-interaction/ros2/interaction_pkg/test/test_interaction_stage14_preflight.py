"""Stage 14, ROS 2 discovery preflight unit tests (no robot required)."""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

FILE = Path(__file__).resolve().parents[3] / 'tools' / 'rosie_preflight.py'
SPEC = importlib.util.spec_from_file_location('rosie_preflight', FILE)
P = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(P)


class TestParseROS2Lists(unittest.TestCase):
    def test_parses_typed_graph(self):
        self.assertEqual(P.parse_typed_list(' /action_a [a/action/A]\n/b [b/srv/B]\n'),
                         {'/action_a': {'a/action/A'}, '/b': {'b/srv/B'}})

    def test_ignores_noise_and_untagged_names(self):
        self.assertEqual(P.parse_typed_list('/plain\nwarning\n/ok [a/msg/A]\n'),
                         {'/ok': {'a/msg/A'}})

    def test_collects_multiple_types_on_one_name(self):
        self.assertEqual(P.parse_typed_list('/a [a]\n/a [b]'), {'/a': {'a', 'b'}})

    def test_rejects_malformed_brackets(self):
        self.assertEqual(P.parse_typed_list('/a [type'), {})


class TestGraphDiscovery(unittest.TestCase):
    def test_collect_three_read_only_commands(self):
        calls = []
        def run(cmd, **kw):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout='/x [y]\n', stderr='')
        graph, errors = P.collect_graph(run=run)
        self.assertEqual(errors, {})
        self.assertEqual(len(calls), 3)
        self.assertEqual(set(calls), set(P.LIST_COMMANDS.values()))
        self.assertEqual(graph['action']['/x'], {'y'})

    def test_nonzero_exit_is_not_interpreted_as_missing(self):
        def run(cmd, **kw):
            if cmd[1] == 'action':
                return SimpleNamespace(returncode=1, stdout='', stderr='daemon unavailable')
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        graph, errors = P.collect_graph(run=run)
        self.assertIn('action', errors)
        self.assertNotIn('action', graph)

    def test_command_not_installed_is_reported(self):
        def run(cmd, **kw):
            raise FileNotFoundError('ros2 not found')
        graph, errors = P.collect_graph(run=run)
        self.assertEqual(graph, {})
        self.assertEqual(set(errors), set(P.KINDS))

    def test_timeout_is_reported(self):
        import subprocess
        def run(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, kw['timeout'])
        _, errors = P.collect_graph(run=run, timeout=1)
        self.assertEqual(len(errors), 3)


class TestEvaluate(unittest.TestCase):
    def test_present_correct_type(self):
        spec = [('action', '/a', 'iface/action/A', True, 'test')]
        rows = P.evaluate(spec, {'action': {'/a': {'iface/action/A'}}}, {})
        self.assertEqual(rows[0]['status'], 'pass')

    def test_missing_required(self):
        spec = [('action', '/a', 'A', True, 'test')]
        rows = P.evaluate(spec, {'action': {}}, {})
        self.assertEqual(rows[0]['status'], 'missing')

    def test_missing_optional(self):
        spec = [('topic', '/a', 'A', False, 'test')]
        rows = P.evaluate(spec, {'topic': {}}, {})
        self.assertEqual(rows[0]['status'], 'optional_missing')

    def test_wrong_type_is_not_success(self):
        spec = [('service', '/a', 'A', True, 'test')]
        rows = P.evaluate(spec, {'service': {'/a': {'B'}}}, {})
        self.assertEqual(rows[0]['status'], 'wrong_type')
        self.assertEqual(rows[0]['discovered_types'], ['B'])

    def test_graph_failure_is_not_missing(self):
        spec = [('service', '/a', 'A', True, 'test')]
        rows = P.evaluate(spec, {}, {'service': 'failed'})
        self.assertEqual(rows[0]['status'], 'error')

    def test_nonempty_right_and_wrong_type_pass(self):
        spec = [('topic', '/a', 'A', True, 'test')]
        rows = P.evaluate(spec, {'topic': {'/a': {'A', 'B'}}}, {})
        self.assertEqual(rows[0]['status'], 'pass')


class TestReporting(unittest.TestCase):
    @staticmethod
    def successful_graph(profile):
        specs = P.RICARDO + (P.COMPETITION if profile == 'competition' else ())
        graph = {kind: {} for kind in P.KINDS}
        for kind, name, expected, required, desc in specs:
            graph[kind].setdefault(name, set()).add(expected)
        return graph

    def test_ricardo_fully_discovered(self):
        report = P.build_report('ricardo', self.successful_graph('ricardo'))
        self.assertEqual(report['overall'], 'discovery_ok')

    def test_competition_fully_discovered(self):
        report = P.build_report('competition', self.successful_graph('competition'))
        self.assertEqual(report['overall'], 'discovery_ok')
        self.assertGreater(len(report['interface_checks']), len(P.RICARDO))

    def test_missing_competition_action_only_affects_competition_profile(self):
        graph = self.successful_graph('ricardo')
        self.assertEqual(P.build_report('ricardo', graph)['overall'], 'discovery_ok')
        self.assertEqual(P.build_report('competition', graph)['overall'], 'incomplete')

    def test_optional_missing_does_not_fail(self):
        graph = self.successful_graph('ricardo')
        graph['topic'].pop('/rosie/interaction/speaking')
        self.assertEqual(P.build_report('ricardo', graph)['overall'], 'discovery_ok')

    def test_missing_required_fails(self):
        graph = self.successful_graph('ricardo')
        graph['action'].pop('/rosie/navigation/navigate_to_location')
        self.assertEqual(P.build_report('ricardo', graph)['overall'], 'incomplete')

    def test_cli_failure_not_misreported_as_missing_endpoint(self):
        report = P.build_report('ricardo', {}, {'action': 'timed out'})
        self.assertEqual(report['overall'], 'unavailable')
        row = next(x for x in report['interface_checks'] if x['kind'] == 'action')
        self.assertEqual(row['status'], 'error')

    def test_invalid_profile(self):
        with self.assertRaises(ValueError):
            P.build_report('wrong', {})

    def test_qwen_check_is_get_only(self):
        cmds = []
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
        def fetch(req, **kw):
            cmds.append(req.get_method())
            return Response()
        self.assertEqual(P.check_qwen_health('http://localhost:8080/health', fetch)['status'], 'pass')
        self.assertEqual(cmds, ['GET'])

    def test_qwen_offline_is_warning(self):
        def fetch(*args, **kw):
            raise OSError('offline')
        self.assertEqual(P.check_qwen_health('http://localhost:8080/health', fetch)['status'], 'warn')

    def test_main_writes_json_without_sending_goals(self):
        def run(cmd, **kw):
            kind = cmd[1]
            text = ''.join(f'{name} [{value}]\n' for name, types in self.successful_graph('ricardo')[kind].items()
                           for value in types)
            return SimpleNamespace(returncode=0, stdout=text, stderr='')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'audit.json'
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = P.main(['--json-out', str(path)], run=run)
            self.assertEqual(code, 0)
            obj = json.loads(path.read_text())
            self.assertEqual(obj['overall'], 'discovery_ok')
            self.assertIn('does NOT confirm', obj['safety'])

    def test_main_failure_exit(self):
        def run(cmd, **kw):
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(P.main([], run=run), 2)

    def test_main_missing_ros2_exit(self):
        def run(cmd, **kw):
            raise OSError('ros2 missing')
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(P.main([], run=run), 3)


if __name__ == '__main__':
    unittest.main()
