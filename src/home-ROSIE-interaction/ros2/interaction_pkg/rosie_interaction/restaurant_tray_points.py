"""Guarded fixed-tray transfer using existing PickObject and PlaceObject Actions.

Agreement with João (physical behavior remains untested):
- PlaceObject.target = 'tray_point_N' stores the currently held item.
- A successful bar PickObject Result supplies the positive numeric object_id.
- João's server remembers that ID's last position after PlaceObject succeeds.
- PickObject(object_name=<class>, object_id=<numeric ID>) retrieves that same
  item from its last recorded tray position, without camera visibility.

No physical movement is sent by the adapter until its methods are explicitly
called. Production wiring is disabled by default, independently of mocks.
"""

from types import SimpleNamespace

from .restaurant_pick_policy import parse_class_map


TRAY_POINTS = ("tray_point_1", "tray_point_2", "tray_point_3")


def _valid_manipulation_id(value):
    # PickObject.object_id is a ROS numeric field. Do not accept a Vision UUID,
    # bool, 0 (class selection), negative or an out-of-range integer.
    return type(value) is int and 0 < value <= 2147483647


def _matches_holding(outcome, result, class_name, expected_id=None):
    if not (outcome == "succeeded" and result is not None
            and getattr(result, "success", None) is True
            and isinstance(getattr(result, "object_name", None), str)
            and result.object_name.strip().casefold() == class_name
            and isinstance(getattr(result, "holding", None), str)
            and result.holding.strip().casefold() == class_name):
        return False
    returned_id = getattr(result, "object_id", None)
    return (_valid_manipulation_id(returned_id)
            and (expected_id is None or returned_id == expected_id))


def _matches_placement(outcome, result, class_name, object_id=None):
    if not (outcome == "succeeded" and result is not None
            and getattr(result, "success", None) is True
            and isinstance(getattr(result, "object_name", None), str)
            and result.object_name.strip().casefold() == class_name
            and isinstance(getattr(result, "holding", None), str)
            and not result.holding.strip()):
        return False
    # Older PlaceObject Results do not expose object_id. If João adds the
    # optional field, a contradictory ID must still block the transition.
    reported_id = getattr(result, "object_id", None)
    return (reported_id is None or
            (_valid_manipulation_id(reported_id) and reported_id == object_id))


class RestaurantTrayPointTransfer:
    """Sequenced PickObject→PlaceObject, with per-slot inventory and safety lock.

    Receipts are produced only from final Action Result callbacks; never from
    Goal acceptance or feedback. Unknown results permanently latch the adapter
    until a real-world inspection and node restart.
    """

    def __init__(self, manipulation, class_map, id_protocol_verified=False,
                 capacity=3):
        self.manipulation = manipulation
        self.class_map = parse_class_map(class_map)
        self.id_protocol_verified = id_protocol_verified is True
        self.slots = TRAY_POINTS[:capacity] if type(capacity) is int and 1 <= capacity <= 3 else ()
        self.stored = []  # (slot, menu item, class name, numeric ID) in load order
        self.busy = False
        self.uncertain = False
        self.operation = None
        self.generation = 0

    def is_active(self):
        return (self.busy or self.uncertain or
                (self.manipulation is not None and self.manipulation.is_active()))

    def _class(self, menu_item):
        return (self.class_map.get(menu_item.strip().casefold())
                if isinstance(menu_item, str) else None)

    def _begin(self, operation, item, callback):
        if (not self.id_protocol_verified or not self.slots or not self.class_map
                or not callable(callback) or self.is_active()
                or getattr(self.manipulation, "held_object_name", None)):
            return None
        class_name = self._class(item)
        if not class_name:
            return None
        self.busy = True
        self.generation += 1
        self.operation = (self.generation, operation, item, class_name, callback)
        return self.generation

    def _current(self, generation):
        if not self.busy or self.uncertain or self.operation is None:
            return None
        return self.operation if self.operation[0] == generation else None

    def _fail(self, generation):
        op = self._current(generation)
        if op is None:
            return
        self.busy = False
        self.uncertain = True
        self.operation = None
        op[4]("failed", None)

    def _finish(self, generation, destination, slot, object_id):
        op = self._current(generation)
        if op is None:
            return
        _, kind, item, class_name, callback = op
        self.busy = False
        self.operation = None
        receipt = SimpleNamespace(
            success=True, placement_confirmed=True, item_name=item,
            destination=destination, holding="", tray_slot=slot,
            object_id=object_id,
        )
        callback("succeeded", receipt)

    def transfer_to_tray(self, item, on_finished):
        if len(self.stored) >= len(self.slots):
            return False
        generation = self._begin("load", item, on_finished)
        if generation is None:
            return False
        slot = self.slots[len(self.stored)]
        class_name = self.operation[3]
        selected_id = None

        def picked(outcome, result):
            nonlocal selected_id
            if self._current(generation) is None:
                return
            if not _matches_holding(outcome, result, class_name):
                self._fail(generation)
                return
            selected_id = result.object_id
            # Two identical products must never share a manipulation ID.
            if any(row[3] == selected_id for row in self.stored):
                self._fail(generation)
                return
            try:
                accepted = self.manipulation.send_place_request(
                    slot, on_finished=placed, allow_base_motion=False)
            except Exception:
                accepted = False
            if not accepted:
                self._fail(generation)

        def placed(outcome, result):
            if self._current(generation) is None:
                return
            if not _matches_placement(outcome, result, class_name, selected_id):
                self._fail(generation)
                return
            self.stored.append((slot, item, class_name, selected_id))
            self._finish(generation, "robot_tray", slot, selected_id)

        try:
            accepted = self.manipulation.send_pick_request(
                class_name, on_finished=picked, allow_base_motion=False)
        except Exception:
            accepted = False
        if not accepted:
            self._fail(generation)
            return False
        return True

    def transfer_to_customer_table(self, item, on_finished):
        if not self.stored or not isinstance(item, str):
            return False
        slot, loaded_item, class_name, object_id = self.stored[0]
        if item.strip().casefold() != loaded_item.strip().casefold():
            return False
        generation = self._begin("deliver", item, on_finished)
        if generation is None:
            return False

        def picked(outcome, result):
            if self._current(generation) is None:
                return
            if not _matches_holding(outcome, result, class_name, object_id):
                self._fail(generation)
                return
            try:
                accepted = self.manipulation.send_place_request(
                    "table", on_finished=placed, allow_base_motion=False)
            except Exception:
                accepted = False
            if not accepted:
                self._fail(generation)

        def placed(outcome, result):
            if self._current(generation) is None:
                return
            if not _matches_placement(outcome, result, class_name, object_id):
                self._fail(generation)
                return
            if not self.stored or self.stored[0] != (slot, loaded_item, class_name, object_id):
                self._fail(generation)
                return
            self.stored.pop(0)
            self._finish(generation, "customer_table", slot, object_id)

        # João's server resolves the last known pose by numeric object ID.
        # The goal keeps the recognized class as object_name; no tray slot is
        # passed as a fake object class, and no camera lookup is required.
        try:
            accepted = self.manipulation.send_pick_request(
                class_name, on_finished=picked, allow_base_motion=False,
                object_id=object_id)
        except Exception:
            accepted = False
        if not accepted:
            self._fail(generation)
            return False
        return True

    def cancel_current(self):
        if not self.busy:
            return False
        # A partially moved item is uncertain, even when cancellation is acked.
        self.uncertain = True
        self.generation += 1
        self.busy = False
        self.operation = None
        try:
            return self.manipulation.cancel_current()
        except Exception:
            return False
