"""IR-based door observation for the inspection entry leg only."""
from rosie_map_interfaces.action import WaitForDoorOpen

from .door_request import DoorRequester


class NavigationDoorRequester(DoorRequester):
    maximum_timeout = 3600.0
    allow_unlimited = True

    def __init__(self, node):
        super().__init__(node, '/rosie/navigation/wait_for_door_open',
                         action_type=WaitForDoorOpen)
