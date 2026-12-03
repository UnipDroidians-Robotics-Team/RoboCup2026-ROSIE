"""Amplitude-based segmentation for microphones with onboard noise suppression."""
import math
import os
import struct


def energy_thresholds():
    start_db = float(os.environ.get("ROSIE_ENERGY_START_DBFS", "-40"))
    end_db = float(os.environ.get("ROSIE_ENERGY_END_DBFS", "-45"))
    if not (math.isfinite(start_db) and math.isfinite(end_db)
            and -96 <= end_db <= start_db <= 0):
        raise ValueError("Energy thresholds require -96 <= end dBFS <= start dBFS <= 0")
    return 10 ** (start_db / 20), 10 ** (end_db / 20)


def rms_level(raw):
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    return (math.sqrt(sum(value * value for value in samples) / len(samples))
            / 32768.0) if samples else 0.0
