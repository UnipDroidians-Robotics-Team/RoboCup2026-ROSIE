"""ROSIE voice inference for Pandora (Jetson): Whisper on GPU.

Run this on Pandora only. It starts no ROS 2 node, microphone or speaker: the
NUC reaches the server over HTTP (see interaction_nuc.launch.py).

ROSIE_QWEN_ON=pandora also serves Qwen3 here (set it on both machines).

whisper.cpp (and llama.cpp, when used) must be built with CUDA on Pandora,
otherwise the servers silently run on the Jetson CPU.
"""

import os
from pathlib import Path

from launch import LaunchDescription
from launch.actions import ExecuteProcess


def existing_file(path, description, executable=False):
    path = Path(path).expanduser().resolve()
    if not path.is_file() or (executable and not os.access(path, os.X_OK)):
        raise FileNotFoundError(f"{description} not available: {path}")
    return path


def model_from_environment(env_name, directory, default_name, label):
    value = os.environ.get(env_name, default_name)
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = (directory / candidate if candidate.parts and candidate.parts[0] == "models"
                     else directory / "models" / candidate)
    return existing_file(candidate, label)


def qwen_location():
    location = os.environ.get("ROSIE_QWEN_ON", "nuc").strip().lower()
    if location not in ("nuc", "pandora"):
        raise ValueError(f"ROSIE_QWEN_ON must be 'nuc' or 'pandora', not {location!r}")
    return location


def generate_launch_description():
    whisper_dir_value = os.environ.get("ROSIE_WHISPER_DIR")
    if not whisper_dir_value:
        raise RuntimeError("Source ROSIE environment: ROSIE_WHISPER_DIR is required")
    whisper_dir = Path(whisper_dir_value).expanduser().resolve()
    whisper_server = existing_file(whisper_dir / "build/bin/whisper-server", "Whisper server", True)
    # The GPU affords the more accurate model that is too slow on the NUC CPU.
    whisper_model = model_from_environment(
        "ROSIE_WHISPER_MODEL", whisper_dir, "ggml-small.en.bin", "Whisper model"
    )

    # The servers are unauthenticated. Prefer the address of the robot LAN
    # (192.168.0.30) over 0.0.0.0 when Pandora is also on a shared network.
    bind_host = os.environ.get("ROSIE_SERVER_BIND_HOST", "0.0.0.0")
    whisper_port = os.environ.get("ROSIE_WHISPER_SERVER_PORT", "8091")

    actions = [
        ExecuteProcess(
            cmd=[str(whisper_server), "-m", str(whisper_model), "-l", "en",
                 "-t", os.environ.get("ROSIE_WHISPER_THREADS", "4"),
                 "--host", bind_host, "--port", whisper_port],
            cwd=str(whisper_dir), name="whisper_server", output="screen",
        ),
    ]

    if qwen_location() == "pandora":
        llama_dir_value = os.environ.get("ROSIE_LLAMA_DIR")
        if not llama_dir_value:
            raise RuntimeError("ROSIE_QWEN_ON=pandora requires ROSIE_LLAMA_DIR")
        llama_dir = Path(llama_dir_value).expanduser().resolve()
        llama_server = existing_file(llama_dir / "build/bin/llama-server", "Qwen server", True)
        qwen_model = model_from_environment(
            "ROSIE_QWEN_MODEL", llama_dir, "Qwen3-1.7B-Q4_K_M.gguf", "Qwen model"
        )
        actions.append(ExecuteProcess(
            cmd=[str(llama_server), "-m", str(qwen_model), "-c", "2048",
                 "-ngl", os.environ.get("ROSIE_QWEN_GPU_LAYERS", "99"),
                 "--host", bind_host,
                 "--port", os.environ.get("ROSIE_QWEN_SERVER_PORT", "8080")],
            cwd=str(llama_dir), name="qwen3_server", output="screen",
        ))

    return LaunchDescription(actions)
