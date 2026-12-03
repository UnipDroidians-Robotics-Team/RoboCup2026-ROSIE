#!/usr/bin/env python3
"""Read-only ROS 2 discovery audit for ROSIE field testing.

No goals or commands are sent. Presence and declared types do NOT prove
functional/physical readiness. Run on a computer with the ROS 2 environment
sourced and the intended ROS 2 graph already running.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError, HTTPError
from urllib.request import Request, urlopen


# Format: (kind, name, expected ROS type, required, explanation).
# These names and interface types are sourced from Interaction's ROS clients.
RICARDO = (
    ('service', '/rosie/interaction/procedure_status', 'std_srvs/srv/Trigger', False,
     'Interaction responde a consultas de estado'),
    ('topic', '/rosie/interaction/text', 'std_msgs/msg/String', True,
     'Entrada de comandos reconhecidos'),
    ('topic', '/rosie/interaction/say', 'std_msgs/msg/String', True,
     'Saida de texto para o TTS'),
    ('action', '/rosie/navigation/navigate_to_location',
     'rosie_map_interfaces/action/NavigateToLocation', True,
     'Action usada por navigate_to_location'),
    ('topic', '/rosie/interaction/speaking', 'std_msgs/msg/Bool', False,
     'TTS informa inicio e fim da fala'),
    ('topic', '/rosie/interaction/speech_finished', 'std_msgs/msg/String', False,
     'TTS informa texto concluido'),
    ('topic', '/rosie/interaction/transcript', 'std_msgs/msg/String', False,
     'STT informa transcricoes'),
)
COMPETITION = (
    ('action', '/rosie/navigation/wait_for_door_open',
     'rosie_map_interfaces/action/WaitForDoorOpen', True,
     'Porta por IR obrigatoria na entrada da Safety Inspection; nao usada na saida'),
    ('action', '/rosie/vision/wait_for_door_open',
     'rosie_vision_interfaces/action/WaitForDoorOpen', False,
     'Opcional: usado apenas com navigation_follow.wait_for_door=true'),
    ('service', '/rosie/interaction/submit_evidence',
     'rosie_evidence_interfaces/srv/SubmitEvidence', True,
     'Entrada de JPEG para relatorios'),
    ('service', '/rosie/interaction/export_reports', 'std_srvs/srv/Trigger', True,
     'Exportacao de relatorios'),
    ('topic', '/rosie/vision/persons', 'std_msgs/msg/String', True,
     'Pessoas detectadas'),
    ('topic', '/rosie/vision/objects', 'std_msgs/msg/String', True,
     'Objetos detectados'),
    ('action', '/rosie/vision/follow_person', 'rosie_vision_interfaces/action/FollowPerson', True,
     'Acompanhamento do operador'),
    ('service', '/rosie/vision/stop_following', 'rosie_vision_interfaces/srv/StopFollowing', True,
     'Parada do acompanhamento'),
    ('action', '/rosie/person/register', 'rosie_vision_interfaces/action/RegisterPerson', True,
     'Cadastro visual de pessoas'),
    ('action', '/rosie/vision/find_object', 'rosie_vision_interfaces/action/FindObject', True,
     'Busca visual de objeto'),
    ('action', '/rosie/vision/approach_person',
     'rosie_vision_interfaces/action/ApproachPerson', True,
     'Aproximacao ao operador ou cliente por track selecionado'),
    ('topic', '/rosie/world/objects', 'rosie_map_interfaces/msg/ObjectMap', True,
     'Posicoes medidas por camera/profundidade para Object Recognition Only'),
    ('topic', '/rosie/navigation/object_status', 'std_msgs/msg/String', True,
     'Confirmacao de parada e bloqueio da aproximacao a objetos'),
    ('action', '/rosie/navigation/navigate_to_object', 'rosie_map_interfaces/action/NavigateToObject', True,
     'Aproximacao visual sem ponto de coleta cadastrado'),
    ('action', '/rosie/interaction/object_scan', 'nav2_msgs/action/Spin', True,
     'Giro exclusivo de busca de objetos, limitado a 0.5 rad/s'),
    ('action', '/rosie/interaction/restaurant_scan', 'nav2_msgs/action/Spin', True,
     'Giro exclusivo do Restaurant, limitado a 0.5 rad/s'),
    ('action', '/rosie/vision/approach_raised_hand',
     'rosie_vision_interfaces/action/ApproachRaisedHand', True,
     'Approach de cliente no Restaurant'),
    ('service', '/rosie/vision/count_people', 'rosie_vision_interfaces/srv/CountPeople', True,
     'Contagem da multidao'),
    ('service', '/rosie/vision/count_object', 'rosie_vision_interfaces/srv/CountObject', True,
     'Contagem de objetos'),
    ('action', '/rosie/manipulation/pick_object',
     'rosie_manipulation_interfaces/action/PickObject', True,
     'Pegar objeto; NAO valida semantica de object_id'),
    ('action', '/rosie/manipulation/place_object',
     'rosie_manipulation_interfaces/action/PlaceObject', True,
     'Colocar objeto; NAO valida suporte a tray_point_N'),
    ('action', '/rosie/manipulation/pick_and_place_many',
     'rosie_manipulation_interfaces/action/PickAndPlaceMany', True,
     'Manipulacao de varios objetos'),
    ('action', '/rosie/manipulation/pick_and_place',
     'rosie_manipulation_interfaces/action/PickAndPlace', False,
     'Manipulacao simples, quando utilizada'),
    ('service', '/rosie/maps/add_location', 'rosie_map_interfaces/srv/AddLocation', True,
     'Registro de bar e mesa'),
    ('service', '/rosie/world/resolve_location',
     'rosie_map_interfaces/srv/ResolveLocation', True,
     'Resolucao dos destinos de navegacao'),
    ('service', '/rosie/interaction/start_verbal_interaction',
     'std_srvs/srv/Trigger', True, 'Ativacao da prova verbal'),
    ('service', '/rosie/interaction/start_object_recognition',
     'std_srvs/srv/Trigger', True, 'Reconhecimento de objetos sem manipulacao'),
    ('service', '/rosie/interaction/start_restaurant',
     'std_srvs/srv/Trigger', True, 'Ativacao do Restaurant'),
    ('service', '/rosie/interaction/start_restaurant_assisted',
     'std_srvs/srv/Trigger', True, 'Ativacao do Restaurant com bandeja e ajuda humana'),
    ('service', '/rosie/interaction/stop_procedure',
     'std_srvs/srv/Trigger', True, 'Solicitacao de parada'),
)

KINDS = ('action', 'service', 'topic')
LIST_COMMANDS = {kind: ('ros2', kind, 'list', '-t') for kind in KINDS}
LINE = re.compile(r'^(/\S+)\s+\[([^\]]+)\]\s*$')


def parse_typed_list(output):
    """Parse `ros2 {action,service,topic} list -t` without interpreting data."""
    found = {}
    for line in output.splitlines():
        match = LINE.match(line.strip())
        if match:
            found.setdefault(match.group(1), set()).add(match.group(2).strip())
    return found


def collect_graph(run=None, timeout=6):
    """Read ROS graph; return (typed interface sets, errors)."""
    if run is None:
        run = subprocess.run
    found, errors = {}, {}
    for kind in KINDS:
        command = LIST_COMMANDS[kind]
        try:
            result = run(command, capture_output=True, text=True,
                         timeout=timeout, check=False)
            if result.returncode:
                errors[kind] = (result.stderr or result.stdout or
                                'ros2 returned nonzero status').strip()[:300]
                continue
            found[kind] = parse_typed_list(result.stdout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            errors[kind] = str(exc)[:300]
    return found, errors


def evaluate(checks, graph, errors):
    result = []
    for kind, name, expected, required, explanation in checks:
        if kind in errors or kind not in graph:
            status = 'error'
            discovered = []
        else:
            discovered = sorted(graph[kind].get(name, set()))
            status = ('pass' if expected in discovered else
                      ('wrong_type' if discovered else
                       ('missing' if required else 'optional_missing')))
        result.append({
            'kind': kind, 'name': name, 'expected_type': expected,
            'discovered_types': discovered, 'required': required,
            'status': status, 'description': explanation,
        })
    return result


def check_qwen_health(url, fetch=None, timeout=3):
    """Optional local health check; never sends a generation request."""
    if fetch is None:
        fetch = urlopen
    try:
        with fetch(Request(url, method='GET'), timeout=timeout) as response:
            return {'status': 'pass' if response.status == 200 else 'warn',
                    'http_status': response.status,
                    'note': 'HTTP health endpoint only; does not test Qwen answers'}
    except (OSError, URLError, HTTPError, ValueError) as exc:
        return {'status': 'warn', 'note': str(exc)[:300]}


def build_report(profile='ricardo', graph=None, errors=None, qwen=None):
    if profile not in ('ricardo', 'competition'):
        raise ValueError('Unknown profile')
    graph = {} if graph is None else graph
    errors = {} if errors is None else errors
    checks = RICARDO + (COMPETITION if profile == 'competition' else ())
    rows = evaluate(checks, graph, errors)
    has_infra_error = any(row['status'] == 'error' for row in rows)
    has_required_issue = any(row['required'] and row['status'] != 'pass'
                             for row in rows)
    return {
        'profile': profile,
        'generated_at_utc': datetime.now(timezone.utc).isoformat(),
        'safety': 'Read-only discovery; does NOT confirm Actions, movement, audio, or competition readiness',
        'overall': 'unavailable' if has_infra_error else
                   ('incomplete' if has_required_issue else 'discovery_ok'),
        'interface_checks': rows,
        'ros2_command_errors': errors,
        'qwen_health': qwen,
    }


def default_qwen_health_url():
    """Mirror the NUC launch selection, including explicit local fallback."""
    location = os.environ.get("ROSIE_QWEN_ON", "pandora").strip().lower()
    if location not in {"nuc", "pandora"}:
        raise ValueError("ROSIE_QWEN_ON must be 'nuc' or 'pandora'")
    host = ("127.0.0.1" if location == "nuc" else
            os.environ.get("ROSIE_PANDORA_HOST", "").strip() or "192.168.0.30")
    port = os.environ.get("ROSIE_QWEN_SERVER_PORT", "8080")
    return f"http://{host}:{port}/health"


def main(argv=None, run=None, fetch=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=('ricardo', 'competition'),
                        default='ricardo')
    parser.add_argument('--timeout', type=float, default=6.0,
                        help='Seconds per ROS 2 discovery command')
    parser.add_argument('--check-qwen', action='store_true',
                        help='Check selected Qwen HTTP /health (Pandora by default; no inference)')
    parser.add_argument('--qwen-health-url', default=None)
    parser.add_argument('--json-out', type=Path,
                        help='Optional path for JSON evidence (no credentials)')
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    if args.check_qwen and not args.qwen_health_url:
        try:
            args.qwen_health_url = default_qwen_health_url()
        except ValueError as exc:
            parser.error(str(exc))
    graph, errors = collect_graph(run=run, timeout=args.timeout)
    qwen = (check_qwen_health(args.qwen_health_url, fetch=fetch)
            if args.check_qwen else None)
    report = build_report(args.profile, graph, errors, qwen)
    for row in report['interface_checks']:
        label = row['status'].upper()
        suffix = ' | OPTIONAL' if not row['required'] else ''
        print(f"[{label}] {row['kind']} {row['name']}{suffix}")
        if row['status'] == 'wrong_type':
            print(f"  Expected: {row['expected_type']}; found: {row['discovered_types']}")
    for kind, message in errors.items():
        print(f"[ERROR] ros2 {kind} list -t: {message}", file=sys.stderr)
    if qwen is not None:
        print(f"[QWEN] {qwen['status']}: {qwen.get('note', qwen.get('http_status'))}")
    print(f"Result: {report['overall']}")
    print(report['safety'])
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False)
                                 + '\n', encoding='utf-8')
        print(f'JSON: {args.json_out}')
    return 3 if report['overall'] == 'unavailable' else (
        2 if report['overall'] == 'incomplete' else 0)


if __name__ == '__main__':
    sys.exit(main())
