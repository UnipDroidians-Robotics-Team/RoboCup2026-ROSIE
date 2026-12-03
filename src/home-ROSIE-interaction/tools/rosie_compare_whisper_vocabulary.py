#!/usr/bin/env python3
"""Compare saved WAVs using Pandora HTTP, without ROS or microphone capture.

Each setting sends the identical file; timing includes HTTP and inference.
Run outside live trials to avoid competing for the same inference server.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import time

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'rosie_stt_comparison', ROOT / 'ros2/interaction_pkg/rosie_interaction/silero_whisper_stt.py')
stt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wav', type=Path, nargs='+')
    parser.add_argument('--url', default=stt.whisper_endpoint(), help='Whisper HTTP inference endpoint')
    parser.add_argument('--output', type=Path, help='Optional JSON results file')
    args = parser.parse_args()
    import requests
    for path in args.wav:
        if not path.is_file():
            parser.error(f'File not found: {path}')
    results = []
    for wav in args.wav:
        digest = hashlib.sha256(wav.read_bytes()).hexdigest()
        for enabled in (False, True):
            data = stt.whisper_request_data(enabled)
            started = time.monotonic()
            try:
                with wav.open('rb') as audio:
                    response = requests.post(args.url, data=data,
                                             files={'file': (wav.name, audio, 'audio/wav')}, timeout=60)
                with response:
                    response.raise_for_status()
                    transcript = response.text.strip()
            except requests.RequestException as exc:
                parser.exit(1, f'Whisper HTTP failed: {exc}\n')
            result = {'wav': str(wav), 'sha256': digest, 'endpoint': args.url,
                      'vocabulary_hint': enabled, 'prompt': data['prompt'],
                      'http_seconds': round(time.monotonic() - started, 3),
                      'transcript': transcript}
            results.append(result)
            print(f"{wav.name} | hint={enabled} | {result['http_seconds']}s\n"
                  f"{result['transcript']}", flush=True)
    if args.output:
        args.output.write_text(json.dumps(results, indent=2, ensure_ascii=False))
        print(f'Results: {args.output}')


if __name__ == '__main__':
    main()
