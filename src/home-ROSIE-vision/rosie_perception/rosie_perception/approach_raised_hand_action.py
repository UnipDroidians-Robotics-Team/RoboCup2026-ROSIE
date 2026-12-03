"""Action /rosie/vision/approach_raised_hand (ApproachRaisedHand).

Registra o action server. A validação, a execução e o cancelamento ficam no
coordenador PersonActions (person_actions.py), que garante um único dono do movimento.
"""
from rclpy.action import ActionServer
from rosie_vision_interfaces.action import ApproachRaisedHand


class ApproachRaisedHandAction:
    def __init__(self, actions):
        self.server = ActionServer(
            actions.node, ApproachRaisedHand, '/rosie/vision/approach_raised_hand', execute_callback=actions.execute,
            goal_callback=lambda request: actions.goal(request, 'approach'),
            handle_accepted_callback=lambda handle: actions.accepted(handle, 'approach'),
            cancel_callback=actions.cancel, callback_group=actions.group)
