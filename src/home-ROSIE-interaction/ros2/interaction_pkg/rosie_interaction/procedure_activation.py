"""Select one ROSIE competition procedure on demand, without queuing others.

The selection layer is separate from the physical procedure executors. Its
start acknowledgement is never evidence of a completed ROS 2 Action.
"""

import re

from .wake_words import WAKE_WORD_FRAGMENT


PROCEDURES = {
    "pick_and_place": "Pick and Place",
    "laundry": "Laundry Arrival",
    "gpsr": "GPSR Planning",
    "human": "Human Robot Interaction",
    "human_assisted": "Human Robot Interaction Assisted",
    "security_inspection": "Safety Inspection",
    "personal_recognition": "Personal Recognition",
    "navigation_follow": "Navigation and Follow Me",
    "object_manipulation": "Object Recognition and Manipulation",
    "object_recognition": "Object Recognition Only",
    "restaurant": "Restaurant",
    "restaurant_assisted": "Restaurant Assisted",
    "verbal_interaction": "Verbal Interaction",
}


# Match whole commands: a customer's food order must never start a competition.
COMMAND_NAMES = {
    "pick and place": "pick_and_place",
    "pick and place challenge": "pick_and_place",
    "pick and place arrival": "pick_and_place",
    "laundry": "laundry",
    "laundry arrival": "laundry",
    "service": "gpsr",
    "gpsr": "gpsr",
    "gpsr planning": "gpsr",
    "g p s r": "gpsr",
    "general purpose service robot": "gpsr",
    "human": "human",
    "human assisted": "human_assisted",
    "human robot interaction assisted": "human_assisted",
    "human robot interaction": "human",
    "human interaction": "human",
    "safety inspection": "security_inspection",
    "security inspection": "security_inspection",
    "robot inspection": "security_inspection",
    "inspection": "security_inspection",
    "personal recognition": "personal_recognition",
    "personal": "personal_recognition",
    "navigation and follow me": "navigation_follow",
    "navigation follow me": "navigation_follow",
    "navigation": "navigation_follow",
    "object recognition and manipulation": "object_manipulation",
    "object recognition manipulation": "object_manipulation",
    "objects": "object_manipulation",
    "object recognition": "object_recognition",
    "object recognition only": "object_recognition",
    "recognition only": "object_recognition",
    "restaurant": "restaurant",
    "restaurant assisted": "restaurant_assisted",
    "assisted restaurant": "restaurant_assisted",
    "verbal interaction": "verbal_interaction",
    "verbal": "verbal_interaction",
}


def _normalized_control(text):
    if not isinstance(text, str):
        return ""
    # Accept Whisper punctuation inside a control, keeping all words and
    # negations. The complete phrase must still match a known command.
    text = re.sub(r"[.,!?;:]+", " ", text.lower().replace("’", "'"))
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(
        r"^(?:(?:hi|hello|hey)[, ]+)?" + WAKE_WORD_FRAGMENT + r"(?![\w\u0300-\u036f])[, :]+", "", text)
    text = re.sub(r"^(?:(?:can|could|would|will) you )?(?:please[, ]+)?", "", text)
    return re.sub(r",? please$", "", text).strip()


def parse_procedure_command(text):
    normalized = _normalized_control(text)
    # Treat task/test alike only in control parsing; preserve the raw transcript.
    normalized = re.sub(r"\btest\b", "task", normalized)
    if normalized in (
        "what task are you doing", "which task is running",
        "what procedure is active", "task status", "procedure status"
    ):
        return ("status", None)

    if normalized in (
        "stop the task", "stop task", "stop the current task",
        "cancel the task", "cancel current task",
        "cancel the current task", "stop the procedure",
        "cancel the procedure"
    ):
        return ("stop", None)

    command = re.fullmatch(
        r"(start|begin|stop|cancel) (?:the )?(.+?)(?: (?:task|procedure))?",
        normalized)
    if command:
        name = COMMAND_NAMES.get(command.group(2))
        if name:
            return ("start" if command.group(1) in ("start", "begin") else "stop", name)
    return None


def is_procedure_control_attempt(text):
    """Reserve explicit control requests; never guess the corrupted task name.

    Ordinary questions containing these words are not control requests. Existing
    follow-stop commands are handled separately by the coordinator.
    """
    return bool(re.match(
        r"^(?:(?:do not|don't|never) )?(?:start|begin|stop|cancel)\b",
        _normalized_control(text)))


# Recover a separately addressed start command, not an arbitrary mention of
# ROSIE inside a sentence. The complete suffix must match the strict parser.
_START_ADDRESS = re.compile(
    r"(?:^|[.!?\n])\s*(?:[-–—]\s*)?"
    r"(?P<address>(?:(?:hey|hi|hello)[, ]+)?" + WAKE_WORD_FRAGMENT + r"(?![\w\u0300-\u036f])[, :]+)",
    re.IGNORECASE,
)


def addressed_procedure_start(text):
    """Return a wake-prefixed explicit start after preceding speech, or None.

    No fuzzy task-name guessing: questions, orders, negations after the wake
    word, quoted inline mentions and incomplete commands must not start tasks.
    """
    if not isinstance(text, str):
        return None
    for match in _START_ADDRESS.finditer(text):
        candidate = text[match.start("address"):].strip()
        parsed = parse_procedure_command(text[match.end():])
        if parsed is not None and parsed[0] == "start":
            return candidate
    return None


class ProcedureActivation:
    """Own only the selection and safety lock, not robot actuators."""

    def __init__(self):
        self.active = None
        self.stop_pending = False

    def status(self):
        if self.active is None:
            return "No competition task is selected."
        if self.stop_pending:
            return f"I'm waiting for {PROCEDURES[self.active]} to stop safely."
        return f"{PROCEDURES[self.active]} is selected."

    def start(self, name, robot_busy=False, execution_connected=False):
        if name not in PROCEDURES:
            return False, "Unknown competition task."
        if self.active is not None:
            return False, f"{PROCEDURES[self.active]} is already selected. Stop it first."
        if robot_busy:
            return False, "I'm still finishing another robot action. Please wait."
        self.active = name
        self.stop_pending = False
        if execution_connected:
            # A friendly acknowledgement is not proof of an accepted ROS 2
            # goal or a completed task. The executor reports actual results.
            return True, f"Sure, I'm starting the {PROCEDURES[name]} task."
        return True, f"{PROCEDURES[name]} is selected. Automatic execution is not connected yet."

    def request_stop(self, robot_busy=False, cancel_accepted=False):
        if self.active is None:
            return False, "No competition task is selected."
        if self.stop_pending:
            return False, "I'm already waiting for the current action to stop."
        if robot_busy:
            if not cancel_accepted:
                return False, "I couldn't request a safe stop of the robot action."
            self.stop_pending = True
            return True, "Stop requested. I'm waiting for the robot action to finish."
        name = PROCEDURES[self.active]
        self.active = None
        return True, f"{name} has ended."

    def confirm_stopped(self, robot_busy=False, result_confirmed=False):
        # A requester looking idle is not proof that a cancel Action finished.
        if not self.stop_pending or robot_busy or not result_confirmed:
            return False
        self.active = None
        self.stop_pending = False
        return True

    def complete(self, robot_busy=False):
        """Called by the future procedure executor after it actually finishes."""
        if self.active is None or self.stop_pending or robot_busy:
            return False
        self.active = None
        return True
