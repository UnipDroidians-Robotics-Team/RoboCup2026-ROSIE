"""Service /rosie/vision/follow_person (FollowPerson).

Mixin do nó follow_person_node: registra o service e implementa o callback.
"""
import time
from rosie_vision_interfaces.srv import FollowPerson


class FollowPersonServiceMixin:
    def init_follow_person_service(self):
        self.create_service(FollowPerson, '/rosie/vision/follow_person', self.follow)

    def follow(self, request, response):
        if self.motion_actions is not None and (self.motion_actions.busy or self.motion_actions.stop_fault):
            response.success = False
            response.selected_id = self.selection.selected_id
            response.message = 'Action ativa ou parada não confirmada; comando recusado.'
            return response
        frame = self.frame if time.monotonic() - self.received <= 1.0 else None
        try:
            self.selection.select(request.id, frame, name=request.name)
            if self.hand_trigger is not None:
                self.hand_trigger.disarm()
            self.navigation.stop_on_target_loss = False
            self.stop_turning()
            self.navigation.reset(tracking=True, continuous=True)
            self.clear_marker()
            self.position_done = False
            self.camera_done = False
        except ValueError as exc:
            response.success = False
            response.message = str(exc)
        else:
            response.success = True
            if self.selection.waiting:
                if self.selection.name:
                    response.message = f'Aguardando reconhecimento de {self.selection.name}.'
                elif self.selection.selected_id >= 0:
                    response.message = f'Aguardando trajetória confiável para o ID {self.selection.selected_id}.'
                else:
                    response.message = 'Aguardando pessoa com distância válida para selecionar a mais próxima.'
            else:
                response.message = f'ID {self.selection.selected_id} selecionado e travado.'
                if self.selection.name:
                    response.message += f' Nome monitorado: {self.selection.name}.' 
            self.publish_selection()
            self.publish_eyes()
            self.get_logger().info(response.message)
        response.selected_id = self.selection.selected_id
        return response
