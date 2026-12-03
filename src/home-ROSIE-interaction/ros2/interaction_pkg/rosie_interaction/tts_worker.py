"""Long-lived Piper playback worker for ROSIE's TTS ROS node.

Run using the existing Piper virtual environment. The only stdout messages are
JSON replies; diagnostics are sent to stderr. No ROS dependency is required.
"""
import contextlib
import json
import sys
import time


def report(**values):
    print(json.dumps(values, ensure_ascii=False), flush=True)


def main():
    try:
        # Piper/ONNX may log to stdout during model loading; keep the JSON
        # protocol on stdout clean.
        with contextlib.redirect_stdout(sys.stderr):
            from text_to_speech import speak
    except Exception as exc:
        print(f"[ROSIE TTS worker] Failed to load voice: {exc}", file=sys.stderr, flush=True)
        report(ready=False)
        return 1

    report(ready=True)
    for line in sys.stdin:
        try:
            item = json.loads(line)
            message = item.get("text")
            if not isinstance(message, str) or not message.strip():
                raise ValueError("Missing non-empty text")
            start = time.monotonic()
            playback = []
            with contextlib.redirect_stdout(sys.stderr):
                if item.get("measure_playback"):
                    played = speak(message, quiet=True, on_playback_started=playback.append)
                else:
                    played = speak(message, quiet=True)
            report(ok=bool(played), elapsed_seconds=round(time.monotonic()-start, 3),
                   playback_started_at=playback[0] if playback else None)
        except Exception as exc:
            print(f"[ROSIE TTS worker] Playback error: {exc}", file=sys.stderr, flush=True)
            report(ok=False, error=type(exc).__name__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
