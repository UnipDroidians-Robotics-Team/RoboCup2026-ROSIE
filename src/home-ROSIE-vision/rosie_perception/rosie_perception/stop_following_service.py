"""Service /rosie/vision/stop_following (StopFollowing).

Mixin do nó follow_person_node: registra o service e implementa o callback.
"""
from rosie_vision_interfaces.srv import StopFollowing


class StopFollowingServiceMixin:
    def init_stop_following_service(self):
        self.create_service(StopFollowing, '/rosie/vision/stop_following', self.stop_following)

    def stop_following(self, request, response):
        if self.motion_actions is not None:
            self.motion_actions.request_stop()
        if self.hand_trigger is not None:
            self.hand_trigger.disarm()
        self.selection.stop()
        self.navigation.stop()
        self.stop_turning()
        self.clear_marker()
        self.publish_selection()
        self.publish_eyes()
        response.success = True
        response.message = 'Seleção limpa; nenhuma pessoa selecionada.'
        if self.hand_trigger is not None:
            response.message += (' Gesto desarmado; envie uma nova goal ApproachRaisedHand.'
                                 if self.approach_hand else
                                 ' Gesto desarmado; use /rosie/vision/arm_raised_hand para rearmar.')
        self.get_logger().info(response.message)
        return response
