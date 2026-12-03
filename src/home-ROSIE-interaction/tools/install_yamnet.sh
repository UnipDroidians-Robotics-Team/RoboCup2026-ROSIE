#!/usr/bin/env bash
# Only Interaction's assets/venv; no ROS processes, audio capture or robot motion.
set -euo pipefail

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
voice_python="${ROSIE_VAD_PYTHON:-$repo_dir/external/rosie-vad/venv/bin/python}"

if [[ ! -x "$voice_python" ]]; then
  echo "Python da voz não encontrado: $voice_python" >&2
  exit 1
fi

# Preserve the existing Silero dependencies; TFLite 2.14 requires numpy 1.x.
"$voice_python" -c 'import numpy; assert int(numpy.__version__.split(".")[0]) < 2, "tflite-runtime 2.14 requires numpy 1.x"'
python3 "$repo_dir/tools/fetch_yamnet.py" "$repo_dir/external/rosie-yamnet"
"$voice_python" -m pip install --no-cache-dir --no-deps 'tflite-runtime==2.14.0'

PYTHONPATH="$repo_dir/ros2/interaction_pkg${PYTHONPATH:+:$PYTHONPATH}" \
  "$voice_python" -m rosie_interaction.doorbell_audio \
    "$repo_dir/external/rosie-yamnet/yamnet.tflite"
