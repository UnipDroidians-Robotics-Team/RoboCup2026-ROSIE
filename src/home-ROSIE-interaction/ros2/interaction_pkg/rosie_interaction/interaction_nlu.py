import json

from .llm_client import request_completion

from .rosie_identity import ROSIE_FACTS, identity_question_field
from .question_routing import is_general_question

import re


def greeting_kind(text):
    normalized = text.lower().replace("’", "'").strip()
    is_question = normalized.endswith("?")
    normalized = re.sub(r"[.!?]+$", "", normalized).strip()
    normalized = re.sub(r"\s+", " ", normalized)

    normalized = re.sub(
        r"^(?:(?:hi|hello|hey)[\s,]+)?(?:rosie|rose)\b[\s,]*",
        "", normalized
    )
    normalized = re.sub(r"[\s,]+(?:rosie|rose)$", "", normalized)

    if normalized in ("hi", "hello", "hey", ""):
        return "simple"

    if normalized in ("good morning", "morning"):
        return "morning"

    if normalized in ("good afternoon", "afternoon"):
        return "afternoon"

    if normalized in ("good evening", "evening", "good night"):
        return "evening"

    if normalized in (
        "how are you", "how are you doing", "how have you been",
        "how's it going", "how is it going", "how are things",
        "how do you do", "you good", "are you good",
        "you okay", "are you okay", "are you alright",
        "are you all right", "you alright", "you all right"
    ) or (is_question and normalized in ("all right", "alright")):
        return "wellbeing"

    if normalized in ("what's up", "what is up", "sup"):
        return "casual"

    return None


def interpret_text(text):

    if not isinstance(text, str):
        return None

    text = text.strip()

    if not text:
        return None

    kind = greeting_kind(text)
    if kind == "simple":
        return {"intent": "greeting", "data": {}}
    elif kind is not None:
        return {"intent": "greeting", "data": {"kind": kind}}

    normalized_text = text.lower().replace("’", "'")

    has_negation = re.search(
        r"\b(?:don't|do not|never)\b",
        normalized_text
    )

    has_movement = re.search(
        r"\b(?:go|navigate|move|head|travel)\b",
        normalized_text
    )

    if has_negation and has_movement:
        return None

    field = identity_question_field(text)
    if field is not None:
        return {"intent": "identity_quest", "data": {"field": field}}
    if is_general_question(text):
        return {"intent": "question", "data": {"text": text}}

    identity_fields = tuple(ROSIE_FACTS) + ("unknown",)

    system_prompt = f"""Classify an English request for ROSIE, a service robot.
Return ONLY valid JSON with "intent" and "data". Do not answer or execute commands.

Intents and required data:
- greeting: greetings and social greetings ("hi", "how are you", "good morning"); data={{}}. Personal introductions are NOT greetings.
- navigate: named destination -> target. Vague, negated or missing destinations -> unknown.
- question: factual/general question not about ROSIE -> text (copy exact question).
- identity_quest: question about ROSIE herself -> field from {", ".join(identity_fields)}; use unknown for unavailable personal facts.
- follow_person: follow request -> name (empty if unspecified).
- register_person: registration or introduction ("I'm Alice", "My name is Alice") -> name. "I'm tired" is NOT a name. Missing name -> unknown.
- perceive_scene: operation find_object, count_people or count_objects; object operations also need query.
- manipulate_object: operation pick, place, pick_and_place or pick_and_place_many. Use object_name for the object; required for pick/pick_and_place. For placements, target is table/person/same/shelf as appropriate; for multiple objects, include count if specified.
- control_task: operation stop_following for ending following, otherwise cancel_current.
- unknown: unclear, incomplete, negated or unsupported requests; data={{}}.

Examples: "Go to the kitchen" -> navigate(target=kitchen); "Who developed you?" -> identity_quest(field=team); "What is two plus two?" -> question; "Follow me" -> follow_person(name=""); "Find the bottle" -> perceive_scene(find_object,query=bottle); "Pick up the apple" -> manipulate_object(pick,object_name=apple); "Stop following me" -> control_task(stop_following).
Never invent missing information or transform a question into a physical action."""

    messages = [
        {
            "role": "system",
            "content": system_prompt
        },
        {
            "role": "user",
            "content": text
        }
    ]

    nlu_schema = {
        "type": "object",
        "properties": {
            "intent": {
                "type": "string",
                "enum": [
                    "greeting", "navigate", "question", "identity_quest",
                    "follow_person", "register_person", "perceive_scene",
                    "manipulate_object", "control_task", "unknown"
                ]
            },
            "data": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "text": {"type": "string"},
                    "field": {"type": "string", "enum": list(identity_fields)},
                    "name": {"type": "string"},
                    "operation": {
                        "type": "string",
                        "enum": [
                            "find_object", "count_people", "count_objects",
                            "pick", "place", "pick_and_place", "pick_and_place_many",
                            "cancel_current", "stop_following"
                        ]
                    },
                    "query": {"type": "string"},
                    "object_name": {"type": "string"},
                    "count": {"type": "integer"}
                },
                "additionalProperties": False
            }
        },
        "required": ["intent", "data"],
        "additionalProperties": False
    }

    response = request_completion(
        messages,
        response_format={
            "type": "json_object",
            "schema": nlu_schema
        },
        chat_template_kwargs={"enable_thinking": False}
    )

    if not response:
        return None

    try:
        response_dict = json.loads(response)

    except (json.JSONDecodeError, TypeError):
        return None

    if not isinstance(response_dict, dict):
        return None

    intent = response_dict.get("intent")
    data = response_dict.get("data")

    if not isinstance(data, dict):
        return None

    if intent == "greeting":

        return {"intent": "greeting", "data": {}}

    elif intent == "navigate":

        target = data.get("target")

        if not isinstance(target, str) or not target.strip():
            return None

        target = target.strip()
        normalized_target = target.lower().strip(".,!?")
        vague_targets = ("there", "here", "somewhere", "over there", "over here")

        if normalized_target in vague_targets:
            return None

        return {
            "intent": intent,
            "data": {"target": target}
        }

    elif intent == "question":

        question = data.get("text")

        if not isinstance(question, str) or not question.strip():
            return None

        return {
            "intent": intent,
            "data": {"text": text}
        }

    elif intent == "identity_quest":

        field = data.get("field")

        if field not in identity_fields:
            return None

        # Explicit identity questions were handled above. A model-selected
        # personal field is not evidence that this question is about ROSIE.
        return {"intent": "question", "data": {"text": text}}

    elif intent in ("follow_person", "register_person"):

        name = data.get("name", "")

        if not isinstance(name, str):
            return None

        name = name.strip()

        if intent == "register_person" and not name:
            return None

        return {
            "intent": intent,
            "data": {"name": name}
        }

    elif intent == "perceive_scene":

        operation = data.get("operation")

        if operation not in ("find_object", "count_people", "count_objects"):
            return None

        if operation == "count_people":
            return {"intent": intent, "data": {"operation": operation}}

        query = data.get("query")

        if not isinstance(query, str) or not query.strip():
            return None

        return {
            "intent": intent,
            "data": {"operation": operation, "query": query.strip()}
        }

    elif intent == "manipulate_object":

        operation = data.get("operation")
        valid_operations = ("pick", "place", "pick_and_place", "pick_and_place_many")

        if operation not in valid_operations:
            return None

        object_name = data.get("object_name", "")

        if not isinstance(object_name, str):
            return None

        object_name = object_name.strip()

        if operation in ("pick", "pick_and_place") and not object_name:
            return None

        result = {"operation": operation, "object_name": object_name}

        if operation != "pick":

            target = data.get("target", "")

            if not isinstance(target, str):
                return None

            target = target.strip()
            valid_targets = {
                "place": ("", "table", "person"),
                "pick_and_place": ("", "table", "person", "same"),
                "pick_and_place_many": ("", "table", "person", "shelf")
            }

            if target not in valid_targets[operation]:
                return None

            result["target"] = target or "table"

        if operation == "pick_and_place_many":

            count = data.get("count", 0)

            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                return None

            result["count"] = count

        return {"intent": intent, "data": result}

    elif intent == "control_task":

        operation = data.get("operation")

        if operation not in ("cancel_current", "stop_following"):
            return None

        return {
            "intent": intent,
            "data": {"operation": operation}
        }

    elif intent == "unknown":
        print("intent not identified")
        return None

    else:
        return None
