import subprocess
import json
import select
import time
import threading
from collections import deque

import os

from pathlib import Path

import rclpy

from rclpy.node import Node

from std_msgs.msg import String, Bool


class TTSSubscriber(Node):

    def __init__(self):
        super().__init__("rosie_tts")
        self._speech_lock = threading.Lock()
        self._pending_speech = deque()
        self._speech_active = False

        self.subscription = self.create_subscription(
            String,
            "/rosie/interaction/say",
            self.receive_speech,
            10
        )
        self.timed_subscription = self.create_subscription(
            String, "/rosie/interaction/say_timed", self.handle_timed_speech, 10)
        self.timing_publisher = self.create_publisher(
            String, "/rosie/interaction/speech_timing", 10)
        self.playback_started_at = None
        self.measure_playback = False

        self.speaking_publisher = self.create_publisher(
            Bool,
            "/rosie/interaction/speaking",
            10
        )
        self.speech_finished_publisher = self.create_publisher(
            String,
            "/rosie/interaction/speech_finished",
            10
        )
        # Enabled only in the VAD launch; original launch keeps legacy mode.
        self.use_persistent = os.environ.get("ROSIE_TTS_PERSISTENT", "0") == "1"
        self.worker = None
        self.worker_output_buffer = b""
        self.tts_python = Path(os.environ.get(
            "ROSIE_TTS_PYTHON",
            str(Path.home() / "ROSIE/src/home-ROSIE-interaction/external/rosie-tts/venv/bin/python")
        )).expanduser()
        self.script_path = Path(__file__).resolve().with_name("text_to_speech.py")
        if self.use_persistent:
            try:
                self._start_worker()
                self.get_logger().info("Persistent Piper worker ready")
            except (OSError, ValueError, TimeoutError, EOFError) as exc:
                self.get_logger().warning(f"Persistent Piper unavailable ({exc}); legacy TTS enabled")
                self._stop_worker()
                self.use_persistent = False

    def _read_worker_reply(self, timeout_seconds):
        """Read one newline-delimited JSON reply without blocking forever."""
        end = time.monotonic() + timeout_seconds
        while True:
            if b"\n" in self.worker_output_buffer:
                line, self.worker_output_buffer = self.worker_output_buffer.split(b"\n", 1)
                try:
                    return json.loads(line.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    # Ignore unexpected ONNX/Piper stdout, if any.
                    continue
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Piper worker response timed out")
            readable, _, _ = select.select([self.worker.stdout], [], [], remaining)
            if not readable:
                raise TimeoutError("Piper worker response timed out")
            part = os.read(self.worker.stdout.fileno(), 4096)
            if not part:
                raise EOFError("Piper worker closed stdout")
            self.worker_output_buffer += part
            if len(self.worker_output_buffer) > 65536:
                raise ValueError("Piper worker output exceeded limit")

    def _start_worker(self):
        script = Path(__file__).resolve().with_name("tts_worker.py")
        self.worker_output_buffer = b""
        self.worker = subprocess.Popen(
            [str(self.tts_python), str(script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            # Diagnostics appear in the launch log, not the JSON channel.
            stderr=None,
            bufsize=0,
        )
        response = self._read_worker_reply(45)
        if response.get("ready") is not True:
            raise ValueError("Piper worker did not initialize")

    def _stop_worker(self):
        worker = self.worker
        self.worker = None
        self.worker_output_buffer = b""
        if worker is None:
            return
        if worker.poll() is None:
            worker.terminate()
            try:
                worker.wait(timeout=2)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=2)
        for pipe in (worker.stdin, worker.stdout):
            if pipe is not None:
                pipe.close()

    def _speak_persistent(self, text):
        if self.worker is None or self.worker.poll() is not None:
            raise EOFError("Persistent Piper worker is not running")
        payload = json.dumps({"text": text, "measure_playback": self.measure_playback},
                             ensure_ascii=False).encode("utf-8") + b"\n"
        self.worker.stdin.write(payload)
        self.worker.stdin.flush()
        result = self._read_worker_reply(45)
        if not isinstance(result, dict) or not result.get("ok"):
            raise RuntimeError(f"Persistent Piper failed: {result.get('error', 'unknown') if isinstance(result, dict) else 'invalid reply'}")
        self.playback_started_at = result.get("playback_started_at")
        return True

    def enable_speech_buffering(self):
        # One executor thread plays speech; the other promptly accepts arrivals.
        # Only the active drainer may access Piper or the shared output WAV.
        from rclpy.callback_groups import ReentrantCallbackGroup
        self._speech_group = ReentrantCallbackGroup()
        self.destroy_subscription(self.subscription)
        self.destroy_subscription(self.timed_subscription)
        self.subscription = self.create_subscription(
            String, '/rosie/interaction/say', self.receive_speech, 10,
            callback_group=self._speech_group)
        self.timed_subscription = self.create_subscription(
            String, '/rosie/interaction/say_timed', self.handle_timed_speech, 10,
            callback_group=self._speech_group)
        self.get_logger().info('TTS speech buffer ready: announcements play in arrival order')

    def receive_speech(self, msg, info=None):
        self.handle_speech_request(msg, info=info)

    def handle_timed_speech(self, msg, info=None):
        try:
            item = json.loads(msg.data)
            if not isinstance(item.get("text"), str) or not isinstance(item.get("request_id"), str):
                raise ValueError("Invalid timed speech")
        except (ValueError, TypeError, AttributeError):
            self.get_logger().warning("Ignoring invalid timed speech request")
            return
        self.handle_speech_request(String(data=item["text"]), timing=item, info=info)

    def handle_speech_request(self, msg, timing=None, info=None):
        text = msg.data.strip()
        if not text:
            return
        with self._speech_lock:
            self._pending_speech.append((String(data=text), timing))
            if self._speech_active:
                self.get_logger().info(f'Speech waiting for playback: {text}')
                return
            self._speech_active = True
        self._drain_speech()

    def _drain_speech(self):
        try:
            self.speaking_publisher.publish(Bool(data=True))
            while True:
                with self._speech_lock:
                    if not self._pending_speech:
                        # Serialize the idle transition with the next arrival.
                        # Never reopen the microphone between buffered phrases.
                        self._publish_during_cleanup(self.speaking_publisher, Bool(data=False))
                        self._speech_active = False
                        return
                    msg, timing = self._pending_speech.popleft()
                spoken = self._play_speech_request(msg, timing)
                if spoken:
                    # Publish outside the lock: a procedure can enqueue its
                    # next announcement from this completion callback.
                    self._publish_during_cleanup(self.speech_finished_publisher, msg)
        except BaseException:
            with self._speech_lock:
                self._speech_active = False
                self._publish_during_cleanup(self.speaking_publisher, Bool(data=False))
            raise

    def _play_speech_request(self, msg, timing=None):
        text = msg.data.strip()

        if not text:
            return

        self.get_logger().info(f"Speech requested: {text}")

        started = time.monotonic()
        self.playback_started_at = None
        self.measure_playback = timing is not None
        spoken = False

        try:
            if self.use_persistent:
                # Never retry a timed-out utterance automatically: it might
                # already be playing, and repeating it can change task flow.
                spoken = self._speak_persistent(text)
            elif timing is not None:
                # Same protocol and boundary in one-shot mode; includes loading
                # Piper in the end-to-end interval. No retry of failed playback.
                result = subprocess.run(
                    [str(self.tts_python), str(self.script_path.with_name("tts_worker.py"))],
                    input=json.dumps({"text": text, "measure_playback": True}) + "\n",
                    stdout=subprocess.PIPE, text=True, check=True, timeout=45)
                replies = [json.loads(line) for line in result.stdout.splitlines()]
                reply = next((value for value in reversed(replies) if "ok" in value), {})
                if not reply.get("ok"):
                    raise RuntimeError("One-shot playback failed")
                self.playback_started_at = reply.get("playback_started_at")
                spoken = True
            else:
                python_path = Path(os.environ.get(
                    "ROSIE_TTS_PYTHON", str(self.tts_python)
                )).expanduser()
                subprocess.run(
                    [str(python_path), str(self.script_path), text],
                    check=True,
                    timeout=45,
                )
                spoken = True
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired,
                OSError, ValueError, RuntimeError, TimeoutError, EOFError) as exc:
            self.get_logger().error(f"TTS failed: {exc}")
            if self.use_persistent:
                # The next request uses the known working one-shot path.
                self._stop_worker()
                self.use_persistent = False

        finally:
            if timing is not None:
                self._publish_during_cleanup(self.timing_publisher, String(data=json.dumps({
                    "request_id": timing["request_id"], "ok": spoken,
                    "playback_started_at": self.playback_started_at if spoken else None,
                })))
            if os.environ.get("ROSIE_VOICE_LATENCY_LOG", "0") == "1":
                self.get_logger().info(
                    f"[LATENCY] TTS synthesis + playback: {time.monotonic()-started:.2f}s"
                )
        return spoken

    @staticmethod
    def _publish_during_cleanup(publisher, message):
        try:
            publisher.publish(message)
        except Exception:
            # Do not hide real publisher errors during normal operation.
            # A destroyed ROS context cannot accept a final speaking=False.
            if rclpy.ok():
                raise


def main():
    from .subscription_executor import SpeechExecutor
    rclpy.init()

    node = TTSSubscriber()
    node.enable_speech_buffering()
    executor = SpeechExecutor(num_threads=2, metadata_callbacks=(
        node.receive_speech, node.handle_timed_speech))
    executor.add_node(node)

    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        executor.shutdown()
        node._stop_worker()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()

if __name__ == "__main__":
    main()
