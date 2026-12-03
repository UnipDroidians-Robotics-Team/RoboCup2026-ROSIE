#!/usr/bin/env python3
"""One direct Qwen explanation in the terminal; no ROS or movement."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ros2/interaction_pkg'))
from rosie_interaction.gpsr_explanation import explain_command, spoken_proposal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command')
    parser.add_argument('--url', help='Completion endpoint, or server base URL')
    args = parser.parse_args()
    url = args.url
    if url and not url.rstrip('/').endswith('/v1/chat/completions'):
        url = url.rstrip('/') + '/v1/chat/completions'
    try:
        proposal = explain_command(args.command, url=url)
    except Exception as exc:
        print(f'Could not prepare a plan: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 1
    print(json.dumps(proposal, indent=2, ensure_ascii=False))
    print(spoken_proposal(proposal))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
