"""Service /rosie/vision/arm_raised_hand (Trigger).

Mixin do nó follow_person_node: registra o service e implementa o callback.
"""
from std_srvs.srv import Trigger


class ArmRaisedHandServiceMixin:
    def init_arm_raised_hand_service(self):
        self.create_service(Trigger, '/rosie/vision/arm_raised_hand', self.arm_raised_hand)

    def arm_raised_hand(self, request, response):
        if self.motion_actions is not None and (self.motion_actions.busy or self.motion_actions.stop_fault):
            response.success = False
            response.message = 'Action ativa ou parada não confirmada; não é possível rearmar.'
            return response
        if self.approach_hand:
            response.success = False
            response.message = 'Modo restaurante: envie uma nova goal ApproachRaisedHand.'
            return response
        self.stop_following(request, response)
        self.hand_trigger.arm()
        response.message = 'Aguardando uma pessoa com a mão levantada.'
        self.hand_status_time = float('-inf')
        self.publish_hand_status()
        return response
