"""Action /rosie/vision/follow_person (FollowPerson).

Registra o action server. A validação, a execução e o cancelamento ficam no
coordenador PersonActions (person_actions.py), que garante um único dono do movimento.
"""
from rclpy.action import ActionServer
from rosie_vision_interfaces.action import FollowPerson


class FollowPersonAction:
    def __init__(self, actions):
        self.server = ActionServer(
            actions.node, FollowPerson, '/rosie/vision/follow_person', execute_callback=actions.execute,
            goal_callback=lambda request: actions.goal(request, 'follow'),
            handle_accepted_callback=lambda handle: actions.accepted(handle, 'follow'),
            cancel_callback=actions.cancel, callback_group=actions.group)
