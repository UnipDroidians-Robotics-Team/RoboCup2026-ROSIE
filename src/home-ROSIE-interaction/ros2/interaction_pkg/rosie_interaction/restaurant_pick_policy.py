"""Explicit restaurant menu -> YOLO class mapping for safe pick requests.

A customer-facing product name is not a Vision ID. At the bar, PickObject
receives the YOLO class with object_id=0 and verifies the real numeric ID in
its terminal Result. The tray adapter stores that ID for delivery picks.
Vision's opaque string object_id must never be coerced into a manipulation ID.
"""

import re


CLASS_PATTERN = re.compile(r"[a-z][a-z0-9 _-]{0,63}")


def parse_class_map(entries):
    """Accept ROS 2 string-array entries like 'Coca-Cola=bottle'.

    A malformed or conflicting configuration fails closed (returns {}).
    """
    if not isinstance(entries, (list, tuple)):
        return {}
    mapping = {}
    for entry in entries:
        if not isinstance(entry, str):
            return {}
        if not entry.strip():
            return {}
        if entry.count("=") != 1:
            return {}
        product, class_name = (part.strip() for part in entry.split("=", 1))
        key = product.casefold()
        class_name = class_name.casefold()
        if (not key or len(key) > 64 or key in mapping
                or not CLASS_PATTERN.fullmatch(class_name)):
            return {}
        mapping[key] = class_name
    return mapping


def planned_pick(order, class_map):
    """Select exactly the first ordered unit for transport in the gripper.

    A single PickObject cannot carry 2-3 ordered objects. Further trips are a
    later stage, never silently treated as collected in this stage.
    """
    if not isinstance(order, (list, tuple)) or not 1 <= len(order) <= 3:
        return None
    if not isinstance(class_map, dict):
        return None
    item = order[0]
    if not isinstance(item, str) or not item.strip():
        return None
    class_name = class_map.get(item.strip().casefold())
    return (item, class_name) if class_name else None
