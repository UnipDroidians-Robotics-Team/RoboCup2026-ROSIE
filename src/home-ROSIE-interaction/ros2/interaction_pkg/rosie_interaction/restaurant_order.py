"""Small, deterministic Restaurant order parser for configured menu items.

Do not ask the general Qwen model to invent products or quantities. Only
accept canonical item names explicitly configured for this Restaurant trial.
"""

import re
from collections import Counter
from .wake_words import WAKE_WORD_FRAGMENT


NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "a": 1, "an": 1,
                "1": 1, "2": 2, "3": 3}


def _normalized(value):
    return re.sub(r"\s+", " ", value.lower().strip().replace("’", "'"))


def _singular(value):
    """Try a plural spelling without changing canonical menu labels."""
    words = value.split(" ")
    first = words[0]
    if len(first) > 3 and first.endswith("ies"):
        first = first[:-3] + "y"
    elif len(first) > 4 and first.endswith(("ches", "shes", "sses", "xes")):
        first = first[:-2]
    elif len(first) > 3 and first.endswith("s") and not first.endswith("ss"):
        first = first[:-1]
    words[0] = first
    return " ".join(words)


def _menu_map(menu_items):
    if not isinstance(menu_items, (tuple, list)):
        return {}
    result = {}
    for item in menu_items:
        if not isinstance(item, str):
            return {}
        name = _normalized(item)
        if not name or not re.fullmatch(r"[a-z][a-z0-9 '-]{0,64}", name):
            return {}
        if name in result:
            return {}
        result[name] = item.strip()
    return result


def valid_menu_items(menu_items):
    """Keep only a valid complete menu; invalid configuration stays disabled."""
    return list(_menu_map(menu_items).values())


def parse_order(text, menu_items):
    """Return the 1..3 confirmed object units, else None.

    Examples: "two bottles and an apple" -> ["bottle", "bottle", "apple"].
    Unexpected words or unknown products reject the *whole* request.
    """
    menu = _menu_map(menu_items)
    if not menu or not isinstance(text, str):
        return None
    value = _normalized(text)
    value = re.sub(r"[.!?]+$", "", value).strip()
    value = re.sub(r"^(?:rosie[, ]+)", "", value)
    value = re.sub(
        r"^(?:i'd like|i would like|i want|i'll have|i will have|"
        r"can i have|could i have|please bring me|please get me|"
        r"bring me|get me|give me|my order is|please)\s+", "", value
    )
    value = re.sub(r"(?:[, ]+please)$", "", value).strip()
    if not value:
        return None
    parts = re.split(r"\s*,\s*|\s+and\s+", value)
    if not parts or len(parts) > 3:
        return None
    items = []
    for part in parts:
        match = re.fullmatch(r"(?:(one|two|three|[1-3]|a|an)\s+)?(.+)", part)
        if not match:
            return None
        count = NUMBER_WORDS.get(match.group(1), 1)
        label = re.sub(r"^the\s+", "", match.group(2)).strip()
        name = menu.get(label) or menu.get(_singular(label))
        if name is None or len(items) + count > 3:
            return None
        items.extend([name] * count)
    return items if 1 <= len(items) <= 3 else None


def parse_confirmation(text):
    """Explicit affirmative / negative only; don't guess from a sentence."""
    if not isinstance(text, str):
        return None
    value = _normalized(text)
    value = re.sub(r"[.!?]+$", "", value)
    value = re.sub(r"^(?:" + WAKE_WORD_FRAGMENT + r")[, ]+", "", value)
    value = re.sub(r"[, ]+(?:" + WAKE_WORD_FRAGMENT + r")$", "", value)
    value = re.sub(r"^yes,\s+", "yes ", value)
    if value in ("yes", "yes it is", "yes that's correct", "yes that is correct",
                 "that's correct", "that is correct", "correct", "exactly", "right"):
        return True
    if value in ("no", "no it isn't", "no it is not", "that's wrong",
                 "that is wrong", "incorrect") or value.startswith("no, "):
        return False
    return None


def order_summary(items):
    """Short spoken summary of the exact confirmed quantities and labels."""
    counts = Counter(items)
    parts = []
    for name, count in counts.items():
        if count == 1:
            parts.append(f"1 {name}")
            continue
        words = name.split(" ", 1)
        first = words[0]
        if first.endswith("y") and len(first) > 1 and first[-2] not in "aeiou":
            first = first[:-1] + "ies"
        elif first.endswith(("s", "x", "ch", "sh")):
            first += "es"
        else:
            first += "s"
        plural = first + (" " + words[1] if len(words) > 1 else "")
        parts.append(f"{count} {plural}")
    return ", ".join(parts)


def confirmation_question(items):
    return "I heard " + order_summary(items) + ". Is that correct?"


def is_order_repeat_request(text):
    if not isinstance(text, str):
        return False
    value = re.sub(r"[.,!?]+", " ", _normalized(text))
    value = re.sub(r"\s+", " ", value).strip()
    value = re.sub(r"^" + WAKE_WORD_FRAGMENT + r"\s+", "", value)
    value = re.sub(r"\s+" + WAKE_WORD_FRAGMENT + r"$", "", value)
    return value in ('repeat the order', 'please repeat the order',
                     'repeat the order please', 'can you repeat the order',
                     'could you repeat the order')
