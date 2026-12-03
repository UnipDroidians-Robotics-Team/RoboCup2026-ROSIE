#!/usr/bin/env python3
"""Read official GPSR commands aloud: microphone -> Whisper -> Qwen, no ROS."""
import argparse
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import random
import sys
import time

import rosie_gpsr_official_static as static
from rosie_whisper_mic_probe import EMEET_SOURCE, record, stt
from rosie_interaction.wake_words import WAKE_WORD_PATTERN, WAKE_WORD_ANYWHERE_PATTERN


def addressed_command(transcript):
    """Apply the task wake-word gate, using the shared production aliases."""
    text = transcript.strip()
    match = WAKE_WORD_PATTERN.match(text)
    if not match and os.environ.get('ROSIE_STT_WAKE_ANYWHERE', '0') == '1':
        embedded = WAKE_WORD_ANYWHERE_PATTERN.search(text)
        if embedded:
            text = text[embedded.start():]
            match = WAKE_WORD_PATTERN.match(text)
    return text[match.end():].strip() if match else ''


def transcribe(wav, http, endpoint):
    with http.post(endpoint, data=stt.whisper_request_data(),
                   files={'file': ('speech.wav', wav, 'audio/wav')},
                   timeout=(3, 45)) as response:
        response.raise_for_status()
        return response.text.strip()


def interpret_transcript(transcript, url):
    command = addressed_command(transcript)
    if not command:
        return {'status': 'ignored', 'origin': 'wake_word_gate',
                'reason': 'Diga Rosie e o comando na mesma gravação.'}
    # Never send the displayed reference command to Qwen: this tests heard speech.
    return static.evaluate(command, url)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', default=os.environ.get('ROSIE_MIC_SOURCE') or EMEET_SOURCE)
    parser.add_argument('--seconds', type=float, default=12.0,
                        help='Duração fixa de cada gravação, de 1 a 20 segundos (padrão: 12)')
    parser.add_argument('--whisper-url', default=stt.whisper_endpoint())
    parser.add_argument('--url', default=os.environ.get('ROSIE_QWEN_SERVER_URL') or
                        f"http://{os.environ.get('ROSIE_PANDORA_HOST', '192.168.0.30')}:8080")
    parser.add_argument('--seed', type=int, help='Mesmos comandos do teste direto com esta seed')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    if not 1 <= args.seconds <= 20:
        parser.error('--seconds deve estar entre 1 e 20')
    import requests
    url = args.url.rstrip('/')
    if not url.endswith('/v1/chat/completions'):
        url += '/v1/chat/completions'
    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(2**32)
    output = args.output or Path('/tmp') / f'rosie_gpsr_mic_{datetime.now():%Y%m%d_%H%M%S_%f}.json'
    print('TESTE ESTÁTICO: microfone -> Whisper -> Qwen. Sem ROS, TTS ou movimento.', flush=True)
    print('Encerre a Interaction antes deste teste. Mantenha Whisper e Qwen na Pandora.')
    print(f'Microfone: {args.source}\nWhisper: {args.whisper_url}\nQwen: {url}')
    print('Enter inicia gravação fixa; Ctrl+C encerra. Não usa segmentação Silero neste teste.')
    try:
        commands = static.official_batch(seed)
    except Exception as exc:
        print(f'Erro ao gerar comandos: {exc}', file=sys.stderr)
        return 1
    report = {
        'created_utc': datetime.now(timezone.utc).isoformat(), 'mode': 'microphone_no_ros',
        'generator': {'repository': static.SOURCE, 'commit': static.COMMIT,
                      'archive_sha256': static.ARCHIVE_SHA256},
        'seed': seed, 'commands': commands, 'source': args.source,
        'record_seconds': args.seconds, 'whisper_url': args.whisper_url, 'qwen_url': url,
        'whisper_request_data': stt.whisper_request_data(),
        'wake_anywhere': os.environ.get('ROSIE_STT_WAKE_ANYWHERE', '0') == '1',
        'profile': {'thinking': False, 'max_tokens': 'omitted', 'timeout': None,
                    'sampling': 'server defaults',
                    'prompt_sha256': hashlib.sha256(static.PROMPT.encode()).hexdigest()},
        'attempts': [], 'finished': False,
    }
    static.save_report(output, report)
    interrupted = False
    try:
        with requests.Session() as http:
            http.trust_env = False  # Local robot services must not go through a proxy.
            for index, reference in enumerate(commands, 1):
                while True:
                    print(f'\nCOMANDO {index}/3 — leia: Rosie, {reference}', flush=True)
                    input('Pressione Enter quando estiver pronto... ')
                    attempt = {'number': index, 'reference_command': reference}
                    report['attempts'].append(attempt)
                    try:
                        print(f'FALE AGORA — gravando por {args.seconds:g} segundos.', flush=True)
                        wav = record(args.source, args.seconds)
                        print('Consultando Whisper...', flush=True)
                        started = time.monotonic()
                        transcript = transcribe(wav, http, args.whisper_url)
                        attempt.update(transcript=transcript,
                                       whisper_seconds=round(time.monotonic() - started, 3))
                        print('[WHISPER]', transcript, flush=True)
                        static.save_report(output, report)
                        print('Verificando wake word e interpretando o texto ouvido...', flush=True)
                        result = interpret_transcript(transcript, url)
                        attempt['result'] = result
                        static.save_report(output, report)
                        if result['status'] == 'interrupted':
                            raise KeyboardInterrupt
                        if result['status'] == 'ignored':
                            print(result['reason'], flush=True)
                            continue
                        print(f"[{result['origin']}] {result['status']} — {result['seconds']:.2f}s")
                        if 'proposal' in result:
                            print('Classificação:', result['proposal']['category'])
                            for number, step in enumerate(result['proposal']['steps'], 1):
                                print(f"  {number}. {step['operation']}: {step['target']}")
                            print('Declaração proposta:', result['spoken_plan'], flush=True)
                        else:
                            print(result['error'], flush=True)
                    except KeyboardInterrupt:
                        attempt.setdefault('result', {'status': 'interrupted'})
                        raise
                    except Exception as exc:
                        attempt['error'] = f'{type(exc).__name__}: {exc}'
                        print('[ERRO]', attempt['error'], flush=True)
                    finally:
                        static.save_report(output, report)
                    choice = input('Enter: próximo comando | r: repetir este comando | q: sair: ').strip().lower()
                    while choice not in ('', 'r', 'q'):
                        choice = input('Use Enter, r ou q: ').strip().lower()
                    if choice == 'q':
                        raise EOFError
                    if choice != 'r':
                        break
        report['finished'] = True
    except (KeyboardInterrupt, EOFError):
        interrupted = True
        print('\nTeste encerrado; resultados preservados.')
    finally:
        static.save_report(output, report)
        print(f'Relatório: {output}')
    return 130 if interrupted else 0


if __name__ == '__main__':
    raise SystemExit(main())
