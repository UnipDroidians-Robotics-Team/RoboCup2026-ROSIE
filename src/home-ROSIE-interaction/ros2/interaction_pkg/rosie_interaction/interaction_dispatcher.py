from .question_response import responder_pergunta
from .rosie_identity import responder_identidade

def executar_guide(guide, navigation_requester=None, vision_requester=None, manipulation_requester=None, task_controller=None):

    if "greeting" == guide["intent"]:

        answers = {
            "morning": "Good morning! How can I help you?",
            "afternoon": "Good afternoon! How can I help you?",
            "evening": "Good evening! How can I help you?",
            "wellbeing": "I'm doing well, thanks for asking! How can I help you?",
            "casual": "Hey there! I'm ready to help. What's on your mind?"
        }
        return answers.get(guide.get("kind"), "Hi! How can I help you?")

    if (guide["intent"] == "control_task"
            and guide["operation"] == "cancel_current"
            and task_controller is not None):

        if task_controller.cancel_current():
            # The active requester's result callback reports the actual outcome.
            return None
        return "I can't cancel the current task right now."

    # Avoid concurrent movements from different modules. Stop/cancel remains available.
    if (task_controller is not None
            and guide["intent"] in ("navigate", "follow_person", "register_person",
                                    "perceive_scene", "manipulate_object")
            and task_controller.is_busy()):
        return "I'm still working on another task. Please wait or ask me to cancel it."

    if "follow_person" == guide["intent"]:

        if vision_requester is None:
            return "Following is unavailable right now."

        if not vision_requester.send_follow_command(guide["name"]):
            return "Following is unavailable right now."

        # Standalone preparation greets or registers the person before following.
        return None

    if "control_task" == guide["intent"] and guide["operation"] == "stop_following":

        if vision_requester is None:
            return "I can't stop following right now."

        if not vision_requester.stop_following():
            return "I'm not following anyone right now."

        # The Action/Service callback will announce the result.
        return None

    if "register_person" == guide["intent"]:

        if vision_requester is None:
            return "Registration is unavailable right now."

        if not vision_requester.send_register_request(guide["name"]):
            return "I can't start registration right now."

        # The Action callback will announce acceptance and the result.
        return None

    if "perceive_scene" == guide["intent"] and guide["operation"] == "find_object":

        if vision_requester is None:
            return "Visual search is unavailable right now."

        if not vision_requester.send_find_object_request(guide["query"]):
            return "Visual search is unavailable right now."

        # The Action callback will announce the result.
        return None

    if "perceive_scene" == guide["intent"] and guide["operation"] == "count_people":

        if vision_requester is None or not vision_requester.send_count_people_request():
            return "People counting is unavailable right now."

        # The Service callback will announce the count.
        return None

    if "perceive_scene" == guide["intent"] and guide["operation"] == "count_objects":

        if vision_requester is None or not vision_requester.send_count_object_request(guide["query"]):
            return "Object counting is unavailable right now."

        # The Service callback will announce the count.
        return None

    if "manipulate_object" == guide["intent"] and guide["operation"] == "pick":

        if manipulation_requester is None:
            return "Manipulation is unavailable right now."

        if not manipulation_requester.send_pick_request(guide["object_name"]):
            return "I can't start picking up that object right now."

        # The Action callback will announce acceptance and the result.
        return None

    if "manipulate_object" == guide["intent"] and guide["operation"] == "place":

        if manipulation_requester is None:
            return "Manipulation is unavailable right now."

        if not manipulation_requester.send_place_request(guide["target"]):
            return "I can't start placing the object right now."

        # The Action callback will announce acceptance and the result.
        return None

    if "manipulate_object" == guide["intent"] and guide["operation"] == "pick_and_place":

        if manipulation_requester is None:
            return "Manipulation is unavailable right now."

        if not manipulation_requester.send_pick_and_place_request(
                guide["object_name"], guide["target"]):
            return "I can't start picking up and placing that object right now."

        # The Action callback will announce acceptance and the result.
        return None

    if "manipulate_object" == guide["intent"] and guide["operation"] == "pick_and_place_many":

        if manipulation_requester is None:
            return "Manipulation is unavailable right now."

        if not manipulation_requester.send_pick_and_place_many_request(
                guide["object_name"], guide["target"], guide["count"]):
            return "I can't start moving those objects right now."

        # The Action callback will announce acceptance and the result.
        return None

    if "control_task" == guide["intent"] and guide["operation"] == "cancel_current":

        if manipulation_requester is not None and manipulation_requester.cancel_pick():
            # The Action result will announce the cancellation.
            return None

        # PlaceObject uses its own active goal handle.
        if (manipulation_requester is not None
                and getattr(manipulation_requester, "cancel_place", None) is not None
                and manipulation_requester.cancel_place() is True):
            return None

        if (manipulation_requester is not None
                and getattr(manipulation_requester, "cancel_pick_and_place", None) is not None
                and manipulation_requester.cancel_pick_and_place() is True):
            return None

        if (manipulation_requester is not None
                and getattr(manipulation_requester, "cancel_many", None) is not None
                and manipulation_requester.cancel_many() is True):
            return None

        return "I can't cancel the current task right now."

    if "question" == guide["intent"]:

        response = responder_pergunta(guide["text"])
        return response

    if "identity_quest" == guide["intent"]:

        return responder_identidade(guide["field"])

    if "navigate" == guide["intent"]:

        if navigation_requester is None:
            return None

        sent = navigation_requester.send_request(guide["target"])

        if not sent:
            return "Navigation is unavailable right now."

        if task_controller is not None:
            # The Action callback will announce acceptance and the final result.
            return None
        return f"Requesting navigation to {guide['target']}."
