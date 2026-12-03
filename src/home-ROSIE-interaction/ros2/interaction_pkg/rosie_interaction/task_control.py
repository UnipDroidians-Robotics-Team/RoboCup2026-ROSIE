"""Coordinate one Interaction task at a time across ROSIE modules."""


class TaskController:

    def __init__(self, navigation=None, vision=None, manipulation=None, spin=None, door=None,
                 person_approach=None, restaurant_scan=None, object_scan=None, object_approach=None):
        self.navigation = navigation
        self.vision = vision
        self.manipulation = manipulation
        self.spin = spin
        self.door = door
        self.person_approach = person_approach
        self.restaurant_scan = restaurant_scan
        self.object_scan, self.object_approach = object_scan, object_approach
        self.human = None

    def active_task(self):
        # Requesters own the real ROS 2 goal handles and their result callbacks.
        for name, requester in (
                ("human", self.human),
                ("navigation", self.navigation),
                ("vision", self.vision),
                ("manipulation", self.manipulation),
                ("spin", self.spin), ("restaurant_scan", self.restaurant_scan), ("door", self.door),
                ("person_approach", self.person_approach),
                ("object_scan", self.object_scan), ("object_approach", self.object_approach)):
            if requester is None:
                continue

            check = getattr(requester, "is_active", None)
            if callable(check) and check() is True:
                return name

        return None

    def is_busy(self):
        return self.active_task() is not None

    def cancel_current(self):
        name = self.active_task()
        if name is None:
            return False

        requester = getattr(self, name)
        cancel = getattr(requester, "cancel_current", None)
        if not callable(cancel):
            return False

        # Requesting cancellation is not the same as a canceled result.
        return cancel() is True
