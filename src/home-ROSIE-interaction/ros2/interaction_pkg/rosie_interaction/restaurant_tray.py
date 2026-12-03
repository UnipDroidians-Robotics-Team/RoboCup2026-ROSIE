"""Guarded fixed-tray bookkeeping for Restaurant.

This module defines a *future* manipulation adapter contract. The current
rosie_manipulation_interfaces package does NOT implement a tray destination.
No ROS Action is fabricated, and no physical motion is enabled by default.
"""

from collections import Counter


TRAY_DESTINATION = "robot_tray"


def valid_tray_order(items, capacity=3):
    """Only a known 1..3 unit order within the approved fixed-tray capacity."""
    if (type(capacity) is not int or not 1 <= capacity <= 3
            or not isinstance(items, (tuple, list))
            or not 1 <= len(items) <= capacity):
        return False
    return all(isinstance(item, str) and item.strip() for item in items)


def confirmed_table_placement(receipt, requested):
    """Stage 7 rule: actual delivery means on customer's table, not in hand."""
    if receipt is None or not isinstance(requested, str):
        return False
    item = getattr(receipt, "item_name", None)
    held = getattr(receipt, "holding", None)
    return (getattr(receipt, "success", None) is True
            and getattr(receipt, "placement_confirmed", None) is True
            and isinstance(item, str)
            and item.strip().casefold() == requested.strip().casefold()
            and getattr(receipt, "destination", None) == "customer_table"
            and isinstance(held, str) and not held.strip())


def confirmed_tray_placement(receipt, requested):
    """Require an adapter's *final* placement confirmation, not goal acceptance.

    A real adapter MUST verify that the specific requested menu item was
    transferred onto the fixed onboard tray, and the gripper is now empty.
    ``placement_confirmed`` must be an actual Action result/sensor-derived
    confirmation, not optimistic inference from command delivery.
    """
    if receipt is None or not isinstance(requested, str):
        return False
    item = getattr(receipt, "item_name", None)
    target = getattr(receipt, "destination", None)
    held = getattr(receipt, "holding", None)
    return (getattr(receipt, "success", None) is True
            and getattr(receipt, "placement_confirmed", None) is True
            and isinstance(item, str)
            and item.strip().casefold() == requested.strip().casefold()
            and target == TRAY_DESTINATION
            and isinstance(held, str) and not held.strip())


class RestaurantTrayInventory:
    """Track placements once, in sequence, with per-unit result evidence."""

    def __init__(self, order, capacity=3):
        if not valid_tray_order(order, capacity):
            raise ValueError("Invalid order or tray capacity")
        self.order = list(order)
        self.stored = []
        self.delivered = []

    @property
    def next_item(self):
        return (self.order[len(self.stored)]
                if len(self.stored) < len(self.order) else None)

    @property
    def complete(self):
        return len(self.stored) == len(self.order)

    def register_placement(self, receipt):
        item = self.next_item
        if item is None or not confirmed_tray_placement(receipt, item):
            return False
        self.stored.append(item)
        return True

    def contents_match_order(self):
        return self.complete and Counter(self.stored) == Counter(self.order)

    @property
    def next_delivery(self):
        if len(self.delivered) >= len(self.stored):
            return None
        return self.stored[len(self.delivered)]

    def register_table_delivery(self, receipt):
        """Table-only delivery; never infer completion from robot arrival."""
        item = self.next_delivery
        if item is None or not confirmed_table_placement(receipt, item):
            return False
        self.delivered.append(item)
        return True

    def remaining_on_tray(self):
        """Units not yet confirmed on the customer table (preserves duplicates)."""
        return list(self.stored[len(self.delivered):])

    def deliveries_complete(self):
        return (self.contents_match_order()
                and Counter(self.delivered) == Counter(self.stored))
