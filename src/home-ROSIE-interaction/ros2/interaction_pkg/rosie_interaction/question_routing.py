"""Conservative shortcuts for factual questions; physical requests still use NLU."""
import re


def is_general_question(text):
    # Never bypass the physical/scene request classifier on these references.
    if re.search(r"\b(?:you|your|me|my|here|nearby|wearing|see|find|count|follow|"
                 r"pick|place|navigate|move|stop|cancel)\b|"
                 r"\b(?:this|the) room\b|\bin front\b|\bon the (?:table|shelf)\b", text, re.I):
        return False
    return bool(re.match(
        r"^\s*(?:who (?:wrote|invented|created|developed|discovered|built|made)\b|"
        r"(?:in|at|on) (?:what|which)\b|"
        r"(?:what|which) (?:is|are|was|were|planet|country|city|ocean|year|temperature)\b|"
        r"how many (?:days|months|years|sides|slides|continents|planets)\b)", text, re.I))
