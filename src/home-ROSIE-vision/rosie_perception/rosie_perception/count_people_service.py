"""Service /rosie/vision/count_people (CountPeople).

Mixin do nó perception_node: registra o service e implementa o callback.
"""
from rosie_vision_interfaces.srv import CountPeople


class CountPeopleServiceMixin:
    def init_count_people_service(self):
        self.create_service(CountPeople, '/rosie/vision/count_people', self.count_people_srv)

    def count_people_srv(self, request, response):
        result = self._people_count_result()
        for field in ('success', 'count', 'identified_count', 'unknown_count', 'age_seconds', 'message'):
            setattr(response, field, result[field])
        # Personal Recognition validates the crowd picture against this count,
        # so the annotated image is taken from the same counted frame.
        record = getattr(self, '_record_crowd_evidence', None)
        if record is not None:
            record(result)
        return response
