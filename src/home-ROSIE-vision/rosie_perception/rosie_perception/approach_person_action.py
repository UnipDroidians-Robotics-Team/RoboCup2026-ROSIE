"""Action /rosie/vision/approach_person (ApproachPerson).

Registra o action server. A validação, a execução e o cancelamento ficam no
coordenador PersonActions (person_actions.py), que garante um único dono do movimento.
"""
from rclpy.action import ActionServer
from rosie_vision_interfaces.action import ApproachPerson


class ApproachPersonAction:
    def __init__(self, actions):
        self.server = ActionServer(
            actions.node, ApproachPerson, '/rosie/vision/approach_person', execute_callback=actions.execute,
            goal_callback=lambda request: actions.goal(request, 'approach_person'),
            handle_accepted_callback=lambda handle: actions.accepted(handle, 'approach_person'),
            cancel_callback=actions.cancel, callback_group=actions.group)
