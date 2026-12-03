#!/usr/bin/env python3
"""Interactive microphone -> remote Whisper check. No ROS or robot commands."""
import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'rosie_whisper_probe_stt',
    ROOT / 'ros2/interaction_pkg/rosie_interaction/silero_whisper_stt.py')
stt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stt)

EMEET_SOURCE = 'alsa_input.usb-EMEET_EMEET_OfficeCore_M1A_EM140c8d78cae7b724-00.mono-fallback'


def record(source, seconds):
    """Capture bounded PCM; always terminate and reap our recorder."""
    with subprocess.Popen(
        ['parec', '--device=' + source, '--raw', '--format=s16le',
         '--rate=16000', '--channels=1'],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as recorder:
        try:
            pcm, error = recorder.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            recorder.terminate()
            pcm, error = recorder.communicate(timeout=3)
        finally:
            if recorder.poll() is None:
                recorder.kill()
                recorder.communicate()
    if recorder.returncode not in (0, -15):
        raise RuntimeError(error.decode(errors='replace').strip() or 'Microphone capture failed')
    if not pcm:
        raise RuntimeError('No audio captured from microphone')
    return stt.wav_bytes([pcm])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', choices=('human', 'general', 'off'), default='general',
                        help='general: unified Interaction vocabulary; human: legacy alias; off: no hint')
    parser.add_argument('--source', default=EMEET_SOURCE)
    parser.add_argument('--seconds', type=float, default=6.0)
    parser.add_argument('--url', default=stt.whisper_endpoint())
    args = parser.parse_args()
    if not 1 <= args.seconds <= 20:
        parser.error('--seconds must be between 1 and 20')
    import requests
    data = stt.whisper_request_data(args.context != 'off')
    print('TESTE DE TRANSCRIÇÃO: sem ROS, sem comandos ou movimento.', flush=True)
    context_label = 'desativado' if args.context == 'off' else 'geral da Interaction (unificado)'
    print(f'Whisper: {args.url}\nContexto: {context_label}; microfone: {args.source}', flush=True)
    print('Encerre a Interaction antes deste teste. Ctrl+C encerra o teste.', flush=True)
    try:
        with requests.Session() as http:
            while True:
                input('\nPressione Enter quando estiver pronto para falar... ')
                print(f'FALE AGORA — gravando por {args.seconds:g} segundos.', flush=True)
                try:
                    wav = record(args.source, args.seconds)
                    print('Consultando Whisper...', flush=True)
                    with http.post(args.url, data=data,
                                   files={'file': ('speech.wav', wav, 'audio/wav')},
                                   timeout=(3, 45)) as response:
                        response.raise_for_status()
                        print('[WHISPER]', response.text.strip(), flush=True)
                except (OSError, RuntimeError, subprocess.TimeoutExpired, requests.RequestException) as exc:
                    print(f'[ERRO] {exc}', file=sys.stderr, flush=True)
    except (KeyboardInterrupt, EOFError):
        print('\nTeste encerrado.')


if __name__ == '__main__':
    main()
