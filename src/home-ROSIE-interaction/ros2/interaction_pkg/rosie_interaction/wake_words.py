"""Shared explicit spellings of the robot name produced by speech recognition."""
import re
import unicodedata

WAKE_WORD_ALIASES = (
    "rosie", "rosy", "rozy", "rose", "rules", "rosen", "rosey",
    "rossie", "rozzy", "rosi", "rozi", "rozie", "rossi", "rosé", "ruth", "bruce",
    "rulzy", "rolzy", "rulsie", "rolsie", "rolls", "rolsy",
    "brulzy", "brulsy", "brulzie", "brulsie", "brutes"
)
_SPELLINGS = sorted({form for alias in WAKE_WORD_ALIASES
                     for form in (alias, unicodedata.normalize("NFD", alias))},
                    key=len, reverse=True)
WAKE_WORD_FRAGMENT = "(?:" + "|".join(re.escape(alias) for alias in _SPELLINGS) + ")"
WAKE_WORD_PATTERN = re.compile(
    r"^\s*(?:(?:hey|hi|hello|good\s+(?:morning|afternoon|evening|night))[\s,]+)?"
    + r"(?P<wake_word>" + WAKE_WORD_FRAGMENT + r")(?![\w\u0300-\u036f])[\s,.:!?-]*",
    re.IGNORECASE,
)

# Opt-in for the second microphone: preserve word boundaries for all aliases.
WAKE_WORD_ANYWHERE_PATTERN = re.compile(
    r"(?<![\w\u0300-\u036f])" + WAKE_WORD_FRAGMENT
    + r"(?![\w\u0300-\u036f])", re.IGNORECASE,
)
