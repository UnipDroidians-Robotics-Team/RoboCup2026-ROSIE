import re


ROSIE_FACTS = {
    "name": "ROSIE",
    "team": "UnipDroidians",
    "role": "service robot",
    "competition": "RoboCup@Home",
    "origin": "UNIP, São José dos Campos, São Paulo, Brazil",
}


def identity_question_field(question):
    """Require an explicit self reference in the original question."""
    text = re.sub(r"\s+", " ", question.casefold().replace("’", "'")).strip()
    text = text.rstrip(".!? ")
    text = re.sub(r"^(?:please |(?:can|could) you tell me )", "", text)
    subject = r"(?:you|rosie|the robot)"
    possessive = r"(?:your|rosie's|the robot's)"
    patterns = {
        "name": [rf"who (?:are you|is rosie|is the robot)",
                 rf"what (?:is|was) {possessive} name", "what's your name"],
        "team": [rf"who (?:created|developed|built|made|designed|programmed) {subject}",
                 rf"(?:what|which) team (?:created|developed|built|made|designed) {subject}",
                 rf"what is {possessive} (?:team|team's name|team name)",
                 rf"who are {possessive} (?:creators|developers)",
                 rf"who (?:are you|was rosie|were you) (?:created|developed|built|made) by"],
        "origin": [r"where (?:are you|is rosie|is the robot) from",
                   "where do you come from",
                   r"where were you (?:created|developed|built|made)",
                   rf"what is {possessive} (?:origin|university|institution)",
                   rf"(?:what|which) (?:university|institution) (?:created|developed|built) {subject}",
                   r"(?:what|which) (?:university|institution|city|country) are you from"],
        "role": [rf"what is {possessive} (?:role|purpose)", "what kind of robot are you"],
        "competition": [r"(?:what|which) competition (?:do you participate in|are you participating in)"],
    }
    for field, expressions in patterns.items():
        if any(re.fullmatch(pattern, text) for pattern in expressions):
            return field
    # Unknown personal facts must not become invented names, dates or affiliations.
    if re.fullmatch(rf"(?:who|what|which) (?:is|are|was|were) {possessive} .+", text):
        return "unknown"
    return None


def answer_identity_question(question):
    """Use registered self facts without asking a language model to guess."""
    field = identity_question_field(question)
    return responder_identidade(field) if field is not None else None


def responder_identidade(field):
    """Answer with registered facts only, never a guessed personal detail."""
    answers = {
        "name": f"My name is {ROSIE_FACTS['name']}.",
        "team": f"I was developed by the {ROSIE_FACTS['team']} team.",
        "role": f"I am a {ROSIE_FACTS['role']}.",
        "competition": f"I participate in {ROSIE_FACTS['competition']}.",
        "origin": f"I am from {ROSIE_FACTS['origin']}.",
    }
    return answers.get(field, "I don't have that information.")
