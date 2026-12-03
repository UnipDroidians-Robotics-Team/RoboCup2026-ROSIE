"""Pick and Place arrival-only route; no grasping or placement is requested."""
from .laundry_executor import LaundryExecutor


class PickAndPlaceExecutor(LaundryExecutor):
    entry_start = "The Pick and Place task has started. I'm waiting for the entrance door to open."
    entered = "I've entered the arena. I'm going to the kitchen table."
    complete = "I've arrived at the kitchen table. The Pick and Place arrival procedure is complete."
    canceled = "I've stopped the Pick and Place arrival procedure."
    event_kind = 'pick_and_place_step'
    scope = 'pick_and_place_arrival_only'
    failure_notice = 'The Pick and Place arrival procedure could not continue.'

    def start(self, start='Start', entrance='Entrance', destination='kitchen table'):
        return super().start(start, entrance, destination)
