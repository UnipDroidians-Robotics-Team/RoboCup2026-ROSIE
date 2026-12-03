"""EMEET microphone: Silero speech detection and an independent YAMNet tap."""
import importlib.util
import os
from pathlib import Path

EMEET_SOURCE = "alsa_input.usb-EMEET_EMEET_OfficeCore_M1A_EM140c8d78cae7b724-00.mono-fallback"


def generate_launch_description():
    spec = importlib.util.spec_from_file_location(
        "rosie_nuc_shared_launch", Path(__file__).with_name("interaction_nuc.launch.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = os.environ.get("ROSIE_EMEET_SOURCE", "").strip() or EMEET_SOURCE
    return module.generate_launch_description(
        speech_detector="silero", pulse_source=source, doorbell_enabled=True)
