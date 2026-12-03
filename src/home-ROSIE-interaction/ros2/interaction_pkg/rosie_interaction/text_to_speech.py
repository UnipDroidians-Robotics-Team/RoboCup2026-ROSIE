import wave

import os

from pathlib import Path

from piper import PiperVoice

import subprocess
import time

VOICE_PATH = Path(
    os.environ.get(
        "ROSIE_TTS_VOICE",
        str(Path.home() / "ROSIE/src/home-ROSIE-interaction/external/rosie-tts/voices/en_US-amy-medium.onnx")
    )
).expanduser()

voice = PiperVoice.load(str(VOICE_PATH))
# Piper controls phoneme duration: 0.85x speed requires 1 / 0.85 times
# the voice's original duration scale. Shared by persistent and one-shot TTS.
SPEECH_SPEED = 0.85
voice.config.length_scale /= SPEECH_SPEED

OUTPUT_PATH = Path(
    os.environ.get(
        "ROSIE_TTS_OUTPUT",
        str(Path.home() / "ROSIE/src/home-ROSIE-interaction/external/rosie-tts/samples/rosie_amy_test.wav")
    )
).expanduser()

def speak(text, *, quiet=False, on_playback_started=None):
    if not isinstance(text, str) or not text.strip():
        return False

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(OUTPUT_PATH), "wb") as wav_file:
        voice.synthesize_wav(text, wav_file)

    command = ["aplay", str(OUTPUT_PATH)]
    if on_playback_started is None:
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL if quiet else None)
    else:
        with subprocess.Popen(command, stdout=subprocess.DEVNULL if quiet else None) as player:
            # Software boundary: player launched after synthesis. Hardware/DAC
            # buffering is not measurable here and is not claimed as measured.
            on_playback_started(time.monotonic())
            code = player.wait()
            if code:
                raise subprocess.CalledProcessError(code, command)

    return True

if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        speak(" ".join(sys.argv[1:]))
