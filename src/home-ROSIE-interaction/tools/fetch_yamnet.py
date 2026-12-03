#!/usr/bin/env python3
"""Fetch the YAMNet artifact linked by Google AI Edge, verifying HF LFS SHA-256."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
from urllib.request import urlopen

REPOSITORY = 'litert-community/MediaPipe-AudioClassifier-YAMNet'


def fetch(destination):
    with urlopen(f'https://huggingface.co/api/models/{REPOSITORY}?blobs=true', timeout=20) as response:
        metadata = json.load(response)
    revision = metadata['sha']
    artifact = next(item for item in metadata['siblings'] if item['rfilename'] == 'yamnet.tflite')
    expected = artifact['lfs']['sha256']
    size = artifact['lfs']['size']
    if (not re.fullmatch(r'[a-f0-9]{40}', revision)
            or not re.fullmatch(r'[a-f0-9]{64}', expected) or not 0 < size <= 20_000_000):
        raise ValueError('Unexpected model metadata')
    url = f'https://huggingface.co/{REPOSITORY}/resolve/{revision}/yamnet.tflite'
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / 'yamnet.tflite'
    temporary = None
    try:
        digest = hashlib.sha256()
        received = 0
        with tempfile.NamedTemporaryFile(dir=destination, suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            with urlopen(url, timeout=30) as response:
                while block := response.read(65536):
                    received += len(block)
                    if received > size:
                        raise ValueError('Model exceeds advertised size')
                    digest.update(block)
                    output.write(block)
        if received != size or digest.hexdigest() != expected:
            raise ValueError('YAMNet size/SHA-256 mismatch')
        temporary.replace(target)
        (destination / 'source.json').write_text(json.dumps(
            {'url': url, 'sha256': expected, 'size': size}, indent=2) + '\n')
        print(f'YAMNet verified: {target} (SHA-256 {expected})')
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    fetch(parser.parse_args().destination)
