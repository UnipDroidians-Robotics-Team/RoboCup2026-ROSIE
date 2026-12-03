#!/usr/bin/env python3
"""Official GPSR commands -> production Qwen explanations. No ROS or movement."""
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import random
import re
import sys
import time
from urllib.request import urlopen
import warnings
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'ros2/interaction_pkg'))
from rosie_interaction.gpsr_explanation import explain_command, spoken_proposal, PROMPT
from rosie_interaction.gpsr_interpreter import http_json
from rosie_interaction.gpsr_plan_grounding import command_plan

COMMIT = '2bb864fa5cad826836008a999a2d476117a57359'
ARCHIVE_SHA256 = '5a699c7817cf1e448bd0558fe51135f9a5e3688bc11a8ffc64c3992857d08942'
SOURCE = 'https://github.com/RoboCupAtHomeLatinAmerica/CommandGenerator'
ARCHIVE_URL = f'https://codeload.github.com/RoboCupAtHomeLatinAmerica/CommandGenerator/zip/{COMMIT}'
CACHE = ROOT / 'external/rosie-command-generator' / f'{COMMIT}.zip'


def official_batch(seed, cache=CACHE):
    """Use upstream grammar AND parsers, including their existing limitations.

    Only the four table-parser function definitions are loaded from generator.py:
    its interactive QR/image UI is unnecessary. Source is pinned and hash checked
    before executing any upstream Python. Nothing is extracted onto the filesystem.
    """
    if cache.exists():
        archive = cache.read_bytes()
    else:
        print('Baixando versão fixada do gerador oficial...', file=sys.stderr, flush=True)
        with urlopen(ARCHIVE_URL, timeout=30) as response:
            archive = response.read()
    if hashlib.sha256(archive).hexdigest() != ARCHIVE_SHA256:
        raise ValueError('Checksum do gerador diferente do esperado; download não será executado.')
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(archive)
    prefix = f'CommandGenerator-{COMMIT}/'
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        def read(path):
            return bundle.read(prefix + path).decode('utf-8')

        namespace = {'re': re, 'warnings': warnings}
        names = {'parse_names', 'parse_locations', 'parse_rooms', 'parse_objects'}
        tree = ast.parse(read('src/robocupathome_generator/generator.py'))
        functions = [node for node in tree.body
                     if isinstance(node, ast.FunctionDef) and node.name in names]
        if {node.name for node in functions} != names:
            raise ValueError('Gerador sem os quatro leitores esperados.')
        exec(compile(ast.Module(body=functions, type_ignores=[]), 'official_parsers', 'exec'), namespace)
        core = {}
        exec(compile(read('src/robocupathome_generator/gpsr_commands.py'),
                     'official_gpsr_commands', 'exec'), core)
        persons = namespace['parse_names'](read('data/names/names.md'))
        locations, placements = namespace['parse_locations'](read('data/maps/location_names.md'))
        rooms = namespace['parse_rooms'](read('data/maps/room_names.md'))
        objects, plurals, singulars = namespace['parse_objects'](read('data/objects/objects.md'))
    generator = core['CommandGenerator'](persons, locations, placements, rooms,
                                         objects, plurals, singulars)
    previous_random_state = random.getstate()
    try:
        random.seed(seed)
        # Exactly upstream's "Batch of three commands" selection and ordering.
        commands = [generator.generate_command_start(cmd_category=category)
                    for category in ('people', 'objects', '')]
        commands = [command[0].upper() + command[1:] for command in commands]
        random.shuffle(commands)
        return commands
    finally:
        random.setstate(previous_random_state)


def evaluate(command, url, transport=http_json):
    result = {'command': command, 'origin': 'local_policy', 'semantic_review': 'not_evaluated'}

    def record_transport(endpoint, **kwargs):
        result['origin'] = 'qwen'
        result['request'] = kwargs['payload']
        response = transport(endpoint, **kwargs)
        result['raw_response'] = response
        return response

    started = time.monotonic()
    try:
        proposal = explain_command(command, url=url, timeout=None, transport=record_transport)
        if result['origin'] == 'qwen' and command_plan(command) is not None:
            result['origin'] = 'qwen_with_command_grounding'
            result['plan_grounding'] = 'complete_command_grammar'
        result.update(status=proposal['status'], proposal=proposal,
                      spoken_plan=spoken_proposal(proposal))
    except KeyboardInterrupt:
        result.update(status='interrupted', error='Interrompido pelo usuário.')
    except Exception as exc:
        result.update(status='error', error=f'{type(exc).__name__}: {exc}')
    result['seconds'] = round(time.monotonic() - started, 3)
    return result


def commands_for_test(seed, count):
    """Concatenate official three-command batches for static testing only."""
    commands = []
    batch_index = 0
    while len(commands) < count:
        commands.extend(official_batch(seed + batch_index))
        batch_index += 1
    return commands[:count]


def save_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default=os.environ.get('ROSIE_QWEN_SERVER_URL') or
                        f"http://{os.environ.get('ROSIE_PANDORA_HOST', '192.168.0.30')}:8080",
                        help='Servidor Qwen ou endpoint /v1/chat/completions')
    parser.add_argument('--seed', type=int, help='Reproduz os mesmos três comandos')
    parser.add_argument('--count', type=int, default=3,
                        help='Quantidade no teste estático (padrão: 3; não altera a tarefa)')
    parser.add_argument('--output', type=Path, help='Relatório JSON (padrão: /tmp/rosie_gpsr_static_<data>.json)')
    parser.add_argument('--generate-only', action='store_true', help='Lista comandos sem consultar Qwen')
    parser.add_argument('--verbose', action='store_true', help='Exibe comandos, classificação, passos técnicos e tempos')
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error('--count deve ser maior que zero')

    def detail(*values, **kwargs):
        if args.verbose:
            print(*values, **kwargs)

    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(2**32)
    url = args.url.rstrip('/')
    if not url.endswith('/v1/chat/completions'):
        url += '/v1/chat/completions'
    output = args.output or Path('/tmp') / f'rosie_gpsr_static_{datetime.now():%Y%m%d_%H%M%S_%f}.json'
    detail(f'TESTE ESTÁTICO GPSR: {args.count} comandos oficiais; sem ROS, voz ou movimento.', flush=True)
    detail('Perfil da tarefa: thinking=false; sem teto de tokens e sem timeout HTTP do cliente.')
    detail('A classificação/forma são validadas; a interpretação precisa de revisão humana.')
    try:
        commands = commands_for_test(seed, args.count)
    except Exception as exc:
        print(f'Não foi possível gerar os comandos: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 1
    report = {
        'created_utc': datetime.now(timezone.utc).isoformat(), 'mode': 'static_no_ros',
        'generator': {'repository': SOURCE, 'commit': COMMIT, 'archive_sha256': ARCHIVE_SHA256,
                      'data': 'Bundled upstream tables and parsers, not the live arena map'},
        'seed': seed, 'count': args.count,
        'batch_seeds': [seed + i for i in range((args.count + 2) // 3)],
        'endpoint': url, 'commands': commands,
        'profile': {'thinking': False, 'max_tokens': 'omitted', 'timeout': None,
                    'sampling': 'server defaults', 'prompt_sha256': hashlib.sha256(PROMPT.encode()).hexdigest()},
        'results': [], 'finished': False,
    }
    save_report(output, report)
    detail(f'Gerador: {COMMIT[:12]}; seed: {seed}; Qwen: {url}', flush=True)
    for index, command in enumerate(commands, 1):
        print(f'\nFRASE {index}/{len(commands)}: {command}', flush=True)
        if args.generate_only:
            continue
        result = evaluate(command, url)
        report['results'].append(result)
        save_report(output, report)
        detail(f"Origem: {result['origin']} | {result['status']} | {result['seconds']:.2f}s", flush=True)
        if 'proposal' in result:
            detail('Classificação:', result['proposal']['category'])
            for number, step in enumerate(result['proposal']['steps'], 1):
                detail(f"  {number}. {step['operation']}: {step['target']}")
            print('PLANO PROPOSTO:', result['spoken_plan'], flush=True)
        else:
            print(f"Comando {index}: {result['error']}", file=sys.stderr, flush=True)
        if result['status'] == 'interrupted':
            print(f'Relatório parcial: {output}', file=sys.stderr)
            return 130
    report['finished'] = True
    report['generate_only'] = args.generate_only
    report['summary'] = {status: sum(r['status'] == status for r in report['results'])
                         for status in ('proposed', 'clarify', 'unsupported', 'error')}
    save_report(output, report)
    detail(f'\nRelatório: {output}')
    detail('Revise ordem, omissões e ações inventadas. Não há nota automática de acerto semântico.')
    return 1 if report['summary']['error'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
