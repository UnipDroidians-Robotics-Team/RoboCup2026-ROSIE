"""ROSIE STT: Silero and microphone on NUC, Whisper HTTP service on Pandora.

Run with the ROS workspace sourced and a Python interpreter containing numpy,
onnxruntime and requests. Audio is not persisted unless the temporary diagnostic
ROSIE_STT_DEBUG_AUDIO=1 is enabled (at most three Whisper input WAVs per run).
"""

import io
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from collections import deque, namedtuple
from pathlib import Path

RATE = 16000
CHUNK = 512  # 32 ms required for this Silero ONNX model at 16 kHz.
MAX_QUEUE_WAIT_SECONDS = 3.0
AudioSegment = namedtuple("AudioSegment", "payload generation queued_at speech_end", defaults=[None])


def whisper_endpoint():
    explicit = os.environ.get("ROSIE_WHISPER_SERVER_URL", "").strip()
    if explicit:
        return explicit
    host = os.environ.get("ROSIE_PANDORA_HOST", "").strip() or "192.168.0.30"
    port = os.environ.get("ROSIE_WHISPER_SERVER_PORT", "8091")
    return f"http://{host}:{port}/inference"


def clear_pending_audio(pending):
    cleared = 0
    while True:
        try:
            pending.get_nowait()
        except queue.Empty:
            return cleared
        pending.task_done()
        cleared += 1


def queue_latest_audio(pending, segment):
    """Offer one segment; never retain another behind pending/in-flight HTTP.

    unfinished_tasks stays nonzero after get() until the worker's task_done().
    Use the Queue's condition lock to make admission and reservation atomic.
    """
    with pending.not_full:
        if pending.unfinished_tasks:
            print('[VAD] Audio discarded: Whisper busy; no waiting queue', flush=True)
            return False
        pending._put(segment)
        pending.unfinished_tasks += 1
        pending.not_empty.notify()
        return True


def audio_generation(ros_node):
    with ros_node.speaking_lock:
        return ros_node.audio_generation


def run_inference_worker(pending, stop, ros_node, on_transcription, http,
                         endpoint, request_data, debug_audio, is_running):
    """Discard stale work before HTTP and invalidate results across robot speech."""
    while not stop.is_set() and is_running():
        try:
            segment = pending.get(timeout=0.2)
        except queue.Empty:
            continue
        debug_path = None
        try:
            if stop.is_set():
                continue
            if (segment.generation != audio_generation(ros_node)
                    or capture_is_suppressed(ros_node)):
                print("[VAD] Pending audio dropped: listening turn changed", flush=True)
                continue
            if time.monotonic() - segment.queued_at > MAX_QUEUE_WAIT_SECONDS:
                print("[VAD] Pending audio dropped: queue wait exceeded 3 seconds", flush=True)
                continue
            debug_path = debug_audio.save(segment.payload)
            started = time.monotonic()
            data = dict(request_data)
            response = http.post(
                endpoint, files={"file": ("speech.wav", segment.payload, "audio/wav")},
                data=data, timeout=(3, 45),
            )
            response.raise_for_status()
            transcript = response.text.strip()
            elapsed = time.monotonic() - started
            print(f"[WHISPER] {elapsed:.2f}s: {transcript!r}", flush=True)
            if debug_path is not None:
                print(f"[STT DEBUG] {debug_path} -> {transcript!r}", flush=True)
            if stop.is_set() or not is_running():
                continue
            if segment.generation != audio_generation(ros_node):
                print("[VAD] Whisper result dropped: listening turn changed", flush=True)
                continue
            if transcript:
                timing = {} if segment.speech_end is None else {"speech_end": segment.speech_end}
                on_transcription(transcript, audio_generation=segment.generation, **timing)
        except Exception as exc:
            print(f"[WHISPER] ERROR: {exc}", flush=True)
            if debug_path is not None:
                print(f"[STT DEBUG] {debug_path} -> ERROR: {exc}", flush=True)
        finally:
            pending.task_done()


# Vocabulary hints only: no expected answers, commands or forced substitutions.
# Official competition lists consulted 2026-11-26:
# https://robocupathomelatinamerica.github.io/2026_JoaoPessoa/Photos/objects/index.csv
# https://robocupathomelatinamerica.github.io/2026_JoaoPessoa/csv/people.csv
# https://robocupathomelatinamerica.github.io/2026_JoaoPessoa/Photos/arena/floor-plan-locations.png
# One compact vocabulary for every turn, independent of the active task.
WHISPER_VOCABULARY = (
    "Rosie. Human Robot Interaction, human assisted, GPSR, Pick and Place, Doing Laundry. "
    "Liam Noah Oliver Theodore Henry Olivia Charlotte Emma Amelia Sophia "
    "Avery Rowan Parker Riley Logan Cameron River Casey Taylor Jordan. "
    "Kitchen, living room, bedroom, home office, balcony, laundry. "
    "Bed bedside table desk office chair trash bin armchair coffee table side cabinet "
    "washing machine ironing board laundry basket dining table sofa shelf TV stand "
    "dishwasher sink kitchen table refrigerator. "
    "Parmalat milk, coconut water, Indaiá Guaraná, Indaiá Coke, Yakult, Bom Bril, "
    "Scotch-Brite, furniture polish, Limpol, cloth, dishwasher tab, tomato extract, "
    "vegetable broth, instant coffee, Tambaú sauce, plum, kiwi, lime, green apple, "
    "Tortinhas, Pocket chips, Japanese peanuts, white chocolate, Kinder Joy, cereal, "
    "Even toothpaste, Even soap, sanitary pad, plate, bowl, cup, fork, knife, spoon, bag."
)


def whisper_request_data(vocabulary_hint=None):
    if vocabulary_hint is None:
        vocabulary_hint = os.environ.get(
            "ROSIE_WHISPER_VOCAB_HINT", "1"
        ).strip().lower() in {"1", "true", "yes"}
    # Explicitly clear the prompt when disabled: whisper-server may retain
    # parameters from earlier requests (including manual diagnostic requests).
    return {"response_format": "text",
            "prompt": WHISPER_VOCABULARY if vocabulary_hint else ""}


def wav_bytes(frames):
    """Encode a mono PCM16 block sequence in-memory."""
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(b"".join(frames))
    return output.getvalue()


class DebugAudioRecorder:
    """Optional bounded copy of the exact HTTP payload, outside capture/VAD."""

    def __init__(self, enabled=False):
        self.enabled = enabled
        self.directory = None
        self.saved = 0

    def save(self, segment):
        if not self.enabled or self.saved >= 3:
            return None
        try:
            if self.directory is None:
                self.directory = Path(tempfile.mkdtemp(
                    prefix="rosie_stt_audio_", dir="/tmp"
                ))
            path = self.directory / f"segment_{self.saved + 1:03d}.wav"
            with path.open("xb") as output:
                output.write(segment)
            self.saved += 1
            print(f"[STT DEBUG] Saved {self.saved}/3: {path}", flush=True)
            return path
        except OSError as exc:
            # A full/unwritable disk must not prevent speech recognition.
            self.enabled = False
            print(f"[STT DEBUG] Recording disabled after write error: {exc}",
                  flush=True)
            return None


def read_exact(stream, size):
    """Collect partial reads, distinguishing EOF from short pipe reads."""
    parts = []
    remaining = size
    while remaining:
        part = stream.read(remaining)
        if not part:
            return b"".join(parts)
        parts.append(part)
        remaining -= len(part)
    return b"".join(parts)


def microphone_capture_command():
    """Return the PCM16 16-kHz mono capture command and readable source label.

    PulseAudio is opt-in for other launches; interaction_vad launches it by
    default because its selected source was verified on the ROSIE NUC.
    """
    backend = os.environ.get("ROSIE_MIC_BACKEND", "alsa").strip().lower()
    if backend == "pulse":
        if shutil.which("parec") is None:
            raise RuntimeError("parec is required for PulseAudio capture")
        source = os.environ.get("ROSIE_PULSE_SOURCE", "").strip()
        if not source:
            if shutil.which("pactl") is None:
                raise RuntimeError("pactl is required to select the default PulseAudio source")
            source = subprocess.check_output(
                ["pactl", "get-default-source"], text=True, timeout=3
            ).strip()
        if not source:
            raise RuntimeError("PulseAudio has no selected capture source")
        return (
            ["parec", f"--device={source}", "--format=s16le", "--rate=16000",
             "--channels=1", "--raw"],
            f"PulseAudio ({source})",
        )
    if backend != "alsa":
        raise ValueError(f"Unknown ROSIE_MIC_BACKEND: {backend}")
    if shutil.which("arecord") is None:
        raise RuntimeError("arecord is required for ALSA capture")
    device = os.environ.get("ROSIE_MIC_DEVICE", "default")
    return (
        ["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", "16000",
         "-c", "1", "-t", "raw", "-"],
        f"ALSA ({device})",
    )


def capture_is_suppressed(ros_node, now=None):
    """Mirror STTNode's TTS guard without blocking an expected reply.

    A contextual answer (e.g. a name or restaurant order) may arrive during
    the post-TTS cooldown. It must still be blocked while ROSIE is speaking.
    """
    if now is None:
        now = time.monotonic()
    with ros_node.speaking_lock:
        expecting = (ros_node.expecting_response
                     and now < ros_node.response_expires_at)
        return (ros_node.speaking_event.is_set()
                or (not expecting and now < ros_node.block_until))


def rosie_listen_to_microphone(on_transcription, *, detector="silero"):
    """Capture continuously, VAD-segment and send text to STTNode callback."""
    import numpy as np
    import requests
    import rclpy

    if on_transcription is None:
        raise ValueError("STTNode callback is required")
    ros_node = getattr(on_transcription, "__self__", None)
    if not all(hasattr(ros_node, name) for name in
               ("speaking_event", "speaking_lock", "block_until",
                "expecting_response", "response_expires_at", "audio_generation")):
        raise RuntimeError("STTNode speaking/cooldown guard is required")

    default_model = Path.home() / "ROSIE/src/home-ROSIE-interaction/external/rosie-vad/models/silero_vad_v6.2.1.onnx"
    model = Path(os.environ.get("ROSIE_SILERO_MODEL", str(default_model))).expanduser()
    endpoint = whisper_endpoint()
    start_threshold = float(os.environ.get("ROSIE_VAD_START_THRESHOLD", "0.50"))
    end_threshold = float(os.environ.get("ROSIE_VAD_END_THRESHOLD", "0.35"))
    silence_frames = int(os.environ.get("ROSIE_VAD_SILENCE_FRAMES", "19"))
    max_frames = int(os.environ.get("ROSIE_VAD_MAX_FRAMES", "625"))

    if detector not in {"silero", "energy"}:
        raise ValueError(f"Unknown speech detector: {detector}")
    if detector == "energy":
        from .energy_detector import energy_thresholds
        start_threshold, end_threshold = energy_thresholds()
    if detector == "silero" and not model.is_file():
        raise FileNotFoundError(f"Silero VAD model not found: {model}")
    if not 0 <= end_threshold <= start_threshold <= 1:
        raise ValueError("VAD thresholds must satisfy 0 <= end <= start <= 1")
    if silence_frames < 1 or max_frames <= silence_frames:
        raise ValueError("Invalid VAD length/silence configuration")

    session = None
    if detector == "silero":
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        session = ort.InferenceSession(
            str(model), sess_options=opts, providers=["CPUExecutionProvider"]
        )
    else:
        print(f"[STT] Energy segmentation, no Silero: start RMS={start_threshold:.4f}, "
              f"end RMS={end_threshold:.4f}", flush=True)
    state = np.zeros((2, 1, 128), dtype=np.float32)
    context = np.zeros(64, dtype=np.float32)
    recent = deque(maxlen=10)
    pending = queue.Queue(maxsize=1)
    stop = threading.Event()
    debug_audio = DebugAudioRecorder(enabled=os.environ.get(
        "ROSIE_STT_DEBUG_AUDIO", "0"
    ).strip().lower() in {"1", "true", "yes"})
    if debug_audio.enabled:
        print("[STT DEBUG] Enabled: saving at most 3 Whisper input WAVs in /tmp.",
              flush=True)

    request_data = whisper_request_data()
    if request_data["prompt"]:
        print("[WHISPER] Global competition vocabulary enabled for all Interaction tasks.", flush=True)

    def inference_worker():
        with requests.Session() as http:
            run_inference_worker(pending, stop, ros_node, on_transcription, http,
                                 endpoint, request_data, debug_audio, rclpy.ok)

    worker = threading.Thread(target=inference_worker, daemon=True)
    from .doorbell_ros import create_doorbell_branch
    doorbell = create_doorbell_branch(ros_node)
    worker.start()
    mic_errors = tempfile.TemporaryFile(mode="w+b")
    try:
        mic_command, mic_label = microphone_capture_command()
        mic = subprocess.Popen(
            mic_command, stdout=subprocess.PIPE, stderr=mic_errors,
        )
    except BaseException:
        stop.set()
        if doorbell is not None:
            doorbell.close()
        worker.join(timeout=2)
        mic_errors.close()
        raise

    active = False
    high_count = low_count = voiced_frames = 0
    recording = []
    was_blocked = False
    capture_generation = audio_generation(ros_node)
    print(f"[VAD] Continuous listening via {mic_label}; Ctrl+C to stop.", flush=True)
    try:
        while rclpy.ok():
            raw = read_exact(mic.stdout, CHUNK * 2)
            frame_received_at = time.monotonic()
            if len(raw) != CHUNK * 2:
                code = mic.poll()
                mic_errors.flush()
                mic_errors.seek(0)
                details = mic_errors.read().decode("utf-8", errors="replace").strip()
                raise RuntimeError(
                    f"Microphone capture stopped ({mic_label}, exit={code}, "
                    f"bytes={len(raw)}/{CHUNK * 2}). "
                    f"Details: {details or '[no details]'}"
                )

            # Raw PCM branches BEFORE Silero/energy, segment admission and HTTP.
            # A non-speech sound must still reach YAMNet. Its own TTS/state gate
            # prevents ROSIE's playback or an old task from triggering an event.
            if doorbell is not None:
                doorbell.feed(raw)

            generation = audio_generation(ros_node)
            if generation != capture_generation:
                # Also catch a TTS/mode transition that ended between reads.
                cleared = clear_pending_audio(pending)
                if cleared:
                    print(f"[VAD] Dropped {cleared} pending segment(s): listening turn changed",
                          flush=True)
                active = False
                high_count = low_count = voiced_frames = 0
                recording.clear()
                recent.clear()
                state.fill(0)
                context.fill(0)
                capture_generation = generation
            blocked = capture_is_suppressed(ros_node)
            if blocked:
                if not was_blocked:
                    clear_pending_audio(pending)
                    print("[VAD] TTS/cooldown; capture suppressed", flush=True)
                active = False
                high_count = low_count = voiced_frames = 0
                recording.clear()
                recent.clear()
                state.fill(0)
                context.fill(0)
                was_blocked = True
                continue
            if was_blocked:
                print("[VAD] Ready for wake word", flush=True)
                was_blocked = False

            audio = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            if session is None:
                from .energy_detector import rms_level
                probability = rms_level(raw)
            else:
                model_input = np.concatenate((context, audio))[None, :]
                output, state = session.run(
                    None, {"input": model_input, "state": state,
                           "sr": np.array(RATE, dtype=np.int64)}
                )
                probability = float(output[0, 0])
                context = audio[-64:].copy()

            if not active:
                recent.append(raw)
                high_count = high_count + 1 if probability >= start_threshold else 0
                if high_count >= 2:
                    active = True
                    last_voice_at = frame_received_at
                    low_count = 0
                    voiced_frames = high_count
                    recording = list(recent)
                    print(f"[VAD] Speech start p={probability:.2f}", flush=True)
            else:
                recording.append(raw)
                if probability >= end_threshold:
                    last_voice_at = frame_received_at
                    low_count = 0
                    if probability >= start_threshold:
                        voiced_frames += 1
                else:
                    low_count += 1
                if low_count >= silence_frames or len(recording) >= max_frames:
                    duration = len(recording) * CHUNK / RATE
                    if voiced_frames >= 5:
                        # Capture keeps running while Whisper processes another
                        # utterance. Its generation travels with the exact WAV.
                        segment = AudioSegment(wav_bytes(recording), capture_generation,
                                               time.monotonic(), last_voice_at)
                        if (capture_generation == audio_generation(ros_node)
                                and not capture_is_suppressed(ros_node)):
                            if queue_latest_audio(pending, segment):
                                print(f"[VAD] Speech end {duration:.2f}s; submitted", flush=True)
                    else:
                        print(f"[VAD] Short event ignored ({duration:.2f}s)", flush=True)
                    active = False
                    high_count = low_count = voiced_frames = 0
                    recording = []
                    recent.clear()
    finally:
        stop.set()
        if doorbell is not None:
            doorbell.close()
        clear_pending_audio(pending)
        if mic.poll() is None:
            mic.terminate()
        try:
            mic.wait(timeout=2)
        except subprocess.TimeoutExpired:
            mic.kill()
            mic.wait()
        worker.join(timeout=2)
        if mic.stdout is not None:
            mic.stdout.close()
        mic_errors.close()
        print("[VAD] Stopped", flush=True)


def main():
    from . import stt_node
    print("[ROSIE] Silero VAD + Whisper Server + existing STTNode", flush=True)
    stt_node.main(listening_backend=rosie_listen_to_microphone)


if __name__ == "__main__":
    main()
