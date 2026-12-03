"""Service /rosie/vision/count_object (CountObject).

Mixin do nó perception_node: registra o service e implementa o callback.
"""
import math
from helpers import normalize_object_name
from rosie_vision_interfaces.srv import CountObject


class CountObjectServiceMixin:
    def init_count_object_service(self):
        self.create_service(CountObject, '/rosie/vision/count_object', self.count_object_srv)

    def count_object_srv(self, request, response):
        target = normalize_object_name(request.query)
        response.success, response.count = False, -1
        response.class_name, response.age_seconds = target, -1.0
        if (not target or len(request.query.strip()) > 128
                or not math.isfinite(request.min_confidence) or not 0 <= request.min_confidence <= 1):
            response.message = 'Informe query e min_confidence entre 0 e 1.'
            return response
        fresh, age, stamp_ns = self._object_frame_status()
        response.age_seconds = age
        if not fresh:
            response.message = 'Imagem ausente, inválida ou desatualizada; contagem indisponível.'
            return response
        matches = [obj for obj in self.latest_objects
                   if normalize_object_name(obj['class_name']) == target
                   and obj['confidence'] >= request.min_confidence]
        response.count = len(matches)
        response.success = True
        response.message = f'{response.count} objeto(s) da classe {target} no último frame válido.'
        # Object pictures exist only for requests: one crop per counted object.
        record = getattr(self, '_record_object_evidence', None)
        if record is not None:
            record(matches, stamp_ns)
        return response
