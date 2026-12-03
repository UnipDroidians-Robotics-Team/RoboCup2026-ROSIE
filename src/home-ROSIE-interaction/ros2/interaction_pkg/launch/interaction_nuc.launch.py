"""ROSIE voice nodes for the NUC: TTS + Interaction + microphone/STT.

Whisper and Qwen run on Pandora by default and are reached over
HTTP. The microphone and the speaker stay connected to the NUC.

ROSIE_QWEN_ON=nuc explicitly restores local Qwen execution.
ROSIE_PANDORA_HOST overrides Pandora's address on the robot's local network.
"""

import os
import socket
from pathlib import Path

from launch import LaunchDescription
from launch.actions import ExecuteProcess, LogInfo, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node


# Robot LAN: NUC 192.168.0.20, Pandora 192.168.0.30.
PANDORA_HOST = "192.168.0.30"


def existing_file(path, description, executable=False):
    # Keep the venv/bin/python path: resolving its symlink loses the venv.
    path = Path(path).expanduser().absolute()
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
    location = os.environ.get("ROSIE_QWEN_ON", "pandora").strip().lower()
    if location not in ("nuc", "pandora"):
        raise ValueError(f"ROSIE_QWEN_ON must be 'nuc' or 'pandora', not {location!r}")
    return location


def server_warning(label, host, port):
    """Voice still starts without Pandora; say so instead of failing later in silence."""
    try:
        with socket.create_connection((host, int(port)), timeout=1.0):
            return []
    except (OSError, ValueError) as exc:
        return [LogInfo(msg=f"[ROSIE] WARNING: {label} unreachable at {host}:{port} ({exc}). "
                            "Check the corresponding HTTP service on Pandora.")]


def generate_launch_description(*, speech_detector="silero", pulse_source=None,
                                doorbell_enabled=False):
    pandora_host = os.environ.get("ROSIE_PANDORA_HOST", "").strip() or PANDORA_HOST
    qwen_port = os.environ.get("ROSIE_QWEN_SERVER_PORT", "8080")
    whisper_port = os.environ.get("ROSIE_WHISPER_SERVER_PORT", "8091")
    whisper_url = f"http://{pandora_host}:{whisper_port}/inference"

    actions = server_warning("Whisper server", pandora_host, whisper_port)
    if qwen_location() == "nuc":
        llama_dir_value = os.environ.get("ROSIE_LLAMA_DIR")
        if not llama_dir_value:
            raise RuntimeError("Source ROSIE environment: ROSIE_LLAMA_DIR is required")
        llama_dir = Path(llama_dir_value).expanduser().resolve()
        llama_server = existing_file(llama_dir / "build/bin/llama-server", "Qwen server", True)
        qwen_model = model_from_environment(
            "ROSIE_QWEN_MODEL", llama_dir, "Qwen3-1.7B-Q4_K_M.gguf", "Qwen model"
        )
        qwen_host = "127.0.0.1"
        actions.append(ExecuteProcess(
            cmd=[str(llama_server), "-m", str(qwen_model), "-c", "2048",
                 "--host", qwen_host, "--port", qwen_port],
            cwd=str(llama_dir), name="qwen3_server", output="screen",
        ))
    else:
        qwen_host = pandora_host
        actions += server_warning("Qwen server", pandora_host, qwen_port)
    qwen_url = f"http://{qwen_host}:{qwen_port}/v1/chat/completions"
    actions.append(LogInfo(msg=f"[ROSIE] Qwen endpoint: {qwen_url} (runs on {qwen_location()})"))

    vad_python = existing_file(os.environ.get(
        "ROSIE_VAD_PYTHON", str(Path.home() / "ROSIE/src/home-ROSIE-interaction/external/rosie-vad/venv/bin/python")
    ), "Silero Python", True)
    silero_model = None
    if speech_detector == "silero":
        silero_model = existing_file(os.environ.get(
            "ROSIE_SILERO_MODEL", str(Path.home() / "ROSIE/src/home-ROSIE-interaction/external/rosie-vad/models/silero_vad_v6.2.1.onnx")
        ), "Silero model")
    elif speech_detector != "energy":
        raise ValueError(f"Unknown speech detector: {speech_detector}")

    restaurant_file = os.environ.get("ROSIE_RESTAURANT_PARAMS", "").strip()
    interaction_parameters = []
    if restaurant_file:
        interaction_parameters = [str(existing_file(restaurant_file, "Restaurant configuration"))]
    human_file = os.environ.get('ROSIE_HUMAN_PARAMS', '').strip()
    if human_file:
        interaction_parameters.append(str(existing_file(human_file, 'Human configuration')))

    stt_env = {
        "ROSIE_DOORBELL_ENABLED": os.environ.get(
            "ROSIE_DOORBELL_ENABLED", "1" if doorbell_enabled else "0"),
        "ROSIE_VOICE_TIMING": "1",
        "ROSIE_WHISPER_SERVER_URL": whisper_url,
        "ROSIE_MIC_BACKEND": os.environ.get("ROSIE_MIC_BACKEND", "pulse"),
        "ROSIE_STT_COOLDOWN_SECONDS": os.environ.get("ROSIE_STT_COOLDOWN_SECONDS", "1.5"),
        "ROSIE_VAD_SILENCE_FRAMES": os.environ.get("ROSIE_VAD_SILENCE_FRAMES", "19"),
        "ROSIE_STT_VERBAL_COOLDOWN_SECONDS": os.environ.get(
            "ROSIE_STT_VERBAL_COOLDOWN_SECONDS", "1.5"
        ),
    }

    if silero_model is not None:
        stt_env["ROSIE_SILERO_MODEL"] = str(silero_model)
    if pulse_source is not None:
        stt_env["ROSIE_MIC_BACKEND"] = "pulse"
        stt_env["ROSIE_PULSE_SOURCE"] = pulse_source
        stt_env["ROSIE_STT_WAKE_ANYWHERE"] = "1"
    stt_module = ("energy_whisper_stt" if speech_detector == "energy"
                  else "silero_whisper_stt")

    return LaunchDescription([
        *actions,
        IncludeLaunchDescription(PythonLaunchDescriptionSource(
            str(Path(__file__).with_name("restaurant_scan.launch.py")))),
        IncludeLaunchDescription(PythonLaunchDescriptionSource(
            str(Path(__file__).with_name("object_scan.launch.py")))),
        Node(package="rosie_interaction", executable="tts_node", output="screen",
             additional_env={
                 "ROSIE_TTS_PERSISTENT": os.environ.get("ROSIE_TTS_PERSISTENT", "1"),
                 "ROSIE_VOICE_LATENCY_LOG": os.environ.get("ROSIE_VOICE_LATENCY_LOG", "1"),
             }),
        Node(package="rosie_interaction", executable="interaction_node",
             parameters=interaction_parameters, output="screen",
             additional_env={"ROSIE_VOICE_TIMING": "1",
                             "ROSIE_QWEN_SERVER_URL": qwen_url,
                             "ROSIE_VOICE_LATENCY_LOG": os.environ.get("ROSIE_VOICE_LATENCY_LOG", "1")}),
        ExecuteProcess(
            cmd=[str(vad_python), "-m", f"rosie_interaction.{stt_module}"],
            additional_env=stt_env, name=stt_module, output="screen",
        ),
    ])
