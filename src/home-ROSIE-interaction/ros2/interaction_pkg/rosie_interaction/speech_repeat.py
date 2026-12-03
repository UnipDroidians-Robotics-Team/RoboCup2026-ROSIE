"""Repeat the last confirmed TTS utterance, never re-dispatch a robot action.

Recognition is deterministic and deliberately restricted: vague speech such
as 'what?' or an arbitrary question must not trigger a repeat.
"""
import re
from collections import deque


REPEAT_PHRASES = frozenset({
    'repeat', 'repeat please', 'repeat that', 'repeat that please',
    'please repeat', 'please repeat that', 'can you repeat',
    'can you repeat please', 'can you repeat that',
    'can you repeat that please', 'could you repeat',
    'could you repeat please', 'could you repeat that',
    'could you say that again', 'could you say that again please',
    'can you say that again', 'can you say that again please',
    'say that again', 'say that again please', 'one more time',
    'one more time please', 'what did you say', 'what did you say rosie',
    'i did not understand what you said',
    'i didnt understand what you said',
    'i dont understand what you said',
    'i dont understand what you say',
    'i dont understood what you say',
    'i couldnt understand what you said',
    'i didnt catch that', 'i did not catch that',
    'i couldnt hear you', 'i could not hear you',
    'sorry i didnt understand', 'sorry i didnt catch that',
    'sorry could you repeat', 'sorry can you repeat',
    'please say it again', 'can you say it again',
})


def is_repeat_request(text):
    if not isinstance(text, str):
        return False
    words = text.casefold().replace('’', "'")
    words = re.sub(r"\bcan't\b", 'cannot', words)
    words = re.sub(r"\bdidn't\b", 'didnt', words)
    words = re.sub(r"\bdon't\b", 'dont', words)
    words = re.sub(r"\bcouldn't\b", 'couldnt', words)
    words = re.sub(r"[^a-z0-9 ]", ' ', words)
    words = ' '.join(words.split())
    words = re.sub(r'^(?:hey|hi|hello)\s+', '', words)
    words = re.sub(r'^(?:rosie|rose)\s+', '', words)
    words = re.sub(r'\s+(?:rosie|rose)$', '', words)
    return words in REPEAT_PHRASES


class SpeechRepeat:
    """Tracks confirmed, completed TTS outputs only.

    ``requested`` captures messages sent on /say. Only an exact
    /speech_finished completion can promote a text to last spoken. A repeat
    is marked separately so the completion is not forwarded as a new task
    transition (e.g. Restaurant: begin navigation after bar announcement).
    """

    def __init__(self):
        self.requested = deque(maxlen=20)
        self.last_completed = None
        self.replay_pending = False

    def note_requested(self, text):
        if isinstance(text, str) and text.strip():
            self.requested.append(text)

    def note_finished(self, text):
        if self.replay_pending and text == self.last_completed:
            self.replay_pending = False
            return True
        if text in self.requested:
            # Finishing one text must not change the history of other speech.
            self.requested.remove(text)
            self.last_completed = text
        return False

    def replay_text(self):
        if not self.last_completed or self.replay_pending:
            return None
        self.replay_pending = True
        return self.last_completed
