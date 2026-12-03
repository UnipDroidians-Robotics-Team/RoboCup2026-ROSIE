import re
import json
import uuid

import rclpy

from rclpy.node import Node

from std_msgs.msg import String

from .speech_repeat import is_repeat_request
from .procedure_activation import addressed_procedure_start

import threading

from std_msgs.msg import Bool

from rclpy.executors import ExternalShutdownException

import time

import os


from .wake_words import WAKE_WORD_PATTERN, WAKE_WORD_ANYWHERE_PATTERN


def listen_to_microphone(on_transcription):
    """Use the same HTTP/Silero backend as the NUC launch, never local Whisper."""
    from .silero_whisper_stt import rosie_listen_to_microphone
    return rosie_listen_to_microphone(on_transcription)


class STTNode(Node):

    def __init__(self):
        super().__init__("rosie_stt")

        self.text_publisher = self.create_publisher(
            String,
            "/rosie/interaction/text",
            10
        )
        self.timed_text_publisher = self.create_publisher(
            String, "/rosie/interaction/timed_text", 10)

        self.transcript_publisher = self.create_publisher(
            String,
            "/rosie/interaction/transcript",
            10
        )
        self.wake_only_publisher = self.create_publisher(
            String,
            "/rosie/interaction/wake_only",
            10
        )

        self.speaking_event = threading.Event()
        self.expecting_response = False
        self.response_expires_at = 0.0
        self.repeat_expires_at = 0.0
        # Short one-shot follow-up after an isolated wake word greeting.
        self.dialogue_expires_at = 0.0
        self.dialogue_window_seconds = min(10.0, max(1.0, float(
            os.environ.get("ROSIE_WAKE_DIALOGUE_WINDOW_SECONDS", "5.0")
        )))
        self.verbal_active = False
        self.human_active = False
        self.inspection_active = False
        self.gpsr_active = False
        self.laundry_active = False
        self.pick_and_place_active = False
        self.audio_generation = 0
        self.verbal_cooldown = max(
            0.0, float(os.environ.get("ROSIE_STT_VERBAL_COOLDOWN_SECONDS", "0.5"))
        )

        # Enable temporarily for microphone diagnostics without logging audio.
        self.diagnostics = os.environ.get(
            "ROSIE_STT_DIAGNOSTICS", "0"
        ).strip().lower() in {"1", "true", "yes"}
        self.speaking_lock = threading.Lock()
        self.block_until = 0.0
        # Keep the existing six-second default until we compare mic behavior.
        self.speech_cooldown = max(
            0.0,
            float(os.environ.get("ROSIE_STT_COOLDOWN_SECONDS", "6.0"))
        )

        self.speaking_subscription = self.create_subscription(
            Bool,
            "/rosie/interaction/speaking",
            self.handle_speaking_status,
            10
        )
        self.contextual_subscription = self.create_subscription(
            String,
            "/rosie/interaction/expect_response",
            self.handle_expect_response,
            10
        )
        self.verbal_subscription = self.create_subscription(
            String, "/rosie/interaction/verbal_active", self.handle_verbal_active, 10
        )
        self.human_subscription = self.create_subscription(
            String, '/rosie/interaction/human_active', self.handle_human_active, 10)
        self.inspection_subscription = self.create_subscription(
            String, '/rosie/interaction/inspection_active', self.handle_inspection_active, 10)
        self.gpsr_subscription = self.create_subscription(
            String, '/rosie/interaction/gpsr_active', self.handle_gpsr_active, 10)
        self.laundry_subscription = self.create_subscription(
            String, '/rosie/interaction/laundry_active', self.handle_laundry_active, 10)
        self.pick_and_place_subscription = self.create_subscription(
            String, '/rosie/interaction/pick_and_place_active', self.handle_pick_and_place_active, 10)
        self.repeat_finished_subscription = self.create_subscription(
            String, "/rosie/interaction/speech_finished",
            self.handle_repeat_window, 10
        )

    def handle_laundry_active(self, msg):
        with self.speaking_lock:
            active = str(msg.data).strip().lower() == 'true'
            if active != self.laundry_active:
                self.audio_generation += 1
            self.laundry_active = active
            self.expecting_response = False
            self.response_expires_at = self.dialogue_expires_at = 0.0

    def handle_pick_and_place_active(self, msg):
        with self.speaking_lock:
            active = str(msg.data).strip().lower() == 'true'
            if active != self.pick_and_place_active:
                self.audio_generation += 1
            self.pick_and_place_active = active
            self.expecting_response = False
            self.response_expires_at = self.dialogue_expires_at = 0.0

    def handle_gpsr_active(self, msg):
        with self.speaking_lock:
            active = str(msg.data).strip().lower() == 'true'
            if active != self.gpsr_active:
                self.audio_generation += 1
            self.gpsr_active = active
            self.expecting_response = False
            self.response_expires_at = self.dialogue_expires_at = 0.0

    def handle_inspection_active(self, msg):
        with self.speaking_lock:
            active = str(msg.data).strip().lower() == 'true'
            if active != self.inspection_active:
                self.audio_generation += 1
            self.inspection_active = active
            self.expecting_response = False
            self.response_expires_at = self.dialogue_expires_at = 0.0

    def handle_human_active(self, msg):
        with self.speaking_lock:
            active = str(msg.data).strip().lower() == 'true'
            if active != self.human_active:
                self.audio_generation += 1
            self.human_active = active
            self.expecting_response = False
            self.response_expires_at = self.dialogue_expires_at = 0.0

    def handle_verbal_active(self, msg):
        with self.speaking_lock:
            active = str(msg.data).strip().lower() == "true"
            if active != self.verbal_active:
                self.audio_generation += 1
            self.verbal_active = active
            # Verbal Interaction requires a wake-prefixed question in each
            # utterance; do not inherit contextual Name/Restaurant listening.
            self.expecting_response = False
            self.response_expires_at = 0.0
            self.dialogue_expires_at = 0.0
            if self.verbal_active and not self.speaking_event.is_set():
                self.block_until = min(self.block_until,
                                       time.monotonic() + self.verbal_cooldown)

    def handle_repeat_window(self, msg):
        # Only explicit repeat requests bypass the Wake Word briefly after
        # ROSIE speaks. Ordinary commands still require the Wake Word.
        with self.speaking_lock:
            self.repeat_expires_at = time.monotonic() + 20.0

    def handle_expect_response(self, msg):
        value = str(msg.data).strip().lower()
        with self.speaking_lock:
            if value == "dialogue":
                # Do not overwrite Personal Recognition/Restaurant listening.
                if not self.expecting_response and not self.verbal_active:
                    # Give the user a full window *after* the TTS cooldown.
                    self.dialogue_expires_at = (max(time.monotonic(), self.block_until)
                                                + self.dialogue_window_seconds)
                return
            self.dialogue_expires_at = 0.0
            self.expecting_response = value == "true"
            self.response_expires_at = (time.monotonic() + 18.0
                                        if self.expecting_response else 0.0)

    def handle_transcription(self, text, *, audio_generation=None, speech_end=None):

        with self.speaking_lock:
            if audio_generation is not None and audio_generation != self.audio_generation:
                self.get_logger().info("STT ignored: audio belongs to an earlier listening turn")
                return
            expecting = (self.expecting_response and
                         time.monotonic() < self.response_expires_at)
            if self.expecting_response and not expecting:
                self.expecting_response = False
            verbal = self.verbal_active
            human = getattr(self, 'human_active', False)
            inspection = getattr(self, 'inspection_active', False)
            gpsr = getattr(self, 'gpsr_active', False)
            laundry = getattr(self, 'laundry_active', False)
            pick_and_place = getattr(self, 'pick_and_place_active', False)
            dialogue = (not verbal and not expecting
                        and time.monotonic() < self.dialogue_expires_at)
            if not dialogue and self.dialogue_expires_at:
                self.dialogue_expires_at = 0.0
            speaking = self.speaking_event.is_set()
            remaining = max(0.0, self.block_until - time.monotonic())
            blocked = speaking or (not expecting and remaining > 0)

        if blocked:
            if self.diagnostics:
                reason = ("speaking" if speaking else
                          f"cooldown ({remaining:.2f}s remaining)")
                self.get_logger().info(f"STT ignored: {reason}")
            return

        if not isinstance(text, str) or not text.strip():
            return

        addressed_text = text
        wake_pattern = WAKE_WORD_PATTERN
        match = wake_pattern.match(addressed_text)
        if not match and os.environ.get("ROSIE_STT_WAKE_ANYWHERE", "0") == "1":
            embedded = WAKE_WORD_ANYWHERE_PATTERN.search(text)
            if embedded:
                addressed_text = text[embedded.start():]
                match = wake_pattern.match(addressed_text)
        if not match and not expecting:
            recovered = addressed_procedure_start(text)
            if recovered is not None:
                addressed_text = recovered
                match = wake_pattern.match(addressed_text)
                self.get_logger().info(
                    "Explicit procedure start recognized after preceding speech.")
        command = addressed_text[match.end():].strip() if match else text.strip()

        # Preserve raw recognition evidence even when the command gate rejects it.
        transcript = String()
        transcript.data = text
        self.transcript_publisher.publish(transcript)

        # Apply the trial's strict gate before publishing commands.
        # Repeat/contextual windows cannot bypass it. An isolated wake word
        # must neither consume a question nor trigger TTS or arm a follow-up.
        if (verbal or human or inspection or gpsr or laundry or pick_and_place) and (not match or not command):
            self.get_logger().info(
                "Task response ignored: wake word and answer "
                "must be in the same utterance."
            )
            return

        repeat_without_wake = (not match and not expecting
                               and time.monotonic() < self.repeat_expires_at
                               and is_repeat_request(text))
        if not match and not expecting and not verbal and not repeat_without_wake and not dialogue:
            if self.diagnostics:
                self.get_logger().info("STT ignored: wake word not recognized")
            return

        if not command:
            greeting = re.match(
                r"^\s*(good\s+(?:morning|afternoon|evening|night))\b",
                text, re.IGNORECASE
            )
            if greeting:
                command = greeting.group(1)
            elif re.match(r"^\s*(?:hi|hello|hey)\b", text, re.IGNORECASE):
                command = "hello"
            else:
                # Never start another dialogue while a trial/response is active.
                if not expecting and not verbal:
                    with self.speaking_lock:
                        self.dialogue_expires_at = 0.0
                    event = String()
                    event.data = "wake"
                    self.wake_only_publisher.publish(event)
                self.get_logger().info("Wake word detected.")
                return

        message = String()
        message.data = command
        if expecting or dialogue:
            with self.speaking_lock:
                if expecting:
                    self.expecting_response = False
                    self.response_expires_at = 0.0
                if dialogue:
                    self.dialogue_expires_at = 0.0
        self.text_publisher.publish(message)
        if os.environ.get("ROSIE_VOICE_TIMING", "0") == "1":
            self.timed_text_publisher.publish(String(data=json.dumps({
                "text": command, "request_id": uuid.uuid4().hex,
                "speech_end": speech_end,
            })))

        self.get_logger().info(
            f"Command recognized: {command}"
        )

    def handle_speaking_status(self, msg):
        with self.speaking_lock:
            if msg.data:
                self.audio_generation += 1
                self.dialogue_expires_at = 0.0
                self.speaking_event.set()
                self.get_logger().info("Speech recognition paused")
            else:
                cooldown = (self.verbal_cooldown if self.verbal_active
                            else self.speech_cooldown)
                self.block_until = time.monotonic() + cooldown
                self.speaking_event.clear()
                self.get_logger().info("Speech cooldown started")

def spin_callbacks(node):
    try:
        rclpy.spin(node)
    except ExternalShutdownException:
        pass


def main(listening_backend=None):
    rclpy.init()
    node = STTNode()

    spin_thread = threading.Thread(
        target=spin_callbacks,
        args=(node,),
        daemon=True
    )
    spin_thread.start()

    try:
        backend = listening_backend if listening_backend is not None else listen_to_microphone
        backend(node.handle_transcription)
    finally:
        if rclpy.ok():
            rclpy.shutdown()

        spin_thread.join(timeout=2)
        node.destroy_node()


if __name__ == "__main__":
    main()
