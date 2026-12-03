"""Read-only, fact-based Restaurant competition outcome snapshots.

Records FSM-confirmed outcomes, not referee scoring or assumptions about
unconfirmed manipulation, person recognition, or physical completion.
"""

from collections import Counter


TERMINAL_RESULTS = frozenset(("completed", "partial", "failed", "cancelled", "interrupted"))


def _text(value, limit=160):
    return value.strip()[:limit] if isinstance(value, str) else ""


def _items(value):
    if not isinstance(value, (list, tuple)):
        return []
    return [_text(item, 100) for item in value[:12]
            if isinstance(item, str) and item.strip()]


def restaurant_snapshot(procedure, terminal_result):
    """Return a plain snapshot without changing the running procedure.

    ``terminal_result`` is what the executor reported; ``fsm_state`` is what
    the state machine actually held at that moment. Both are shown so a
    mismatch cannot silently become a claim of physical success.
    """
    if (not isinstance(terminal_result, str)
            or terminal_result not in TERMINAL_RESULTS or procedure is None):
        return None
    state = _text(getattr(procedure, "state", None), 60)
    if not state:
        return None
    source = getattr(procedure, "customers", None)
    if not isinstance(source, (list, tuple)):
        return None
    customers = []
    consistent = True
    for customer in source[:25]:
        if not isinstance(customer, dict):
            return None
        ordered = _items(customer.get("order"))
        collected = _items(customer.get("collected"))
        delivered = _items(customer.get("delivered"))
        if Counter(collected) - Counter(ordered) or Counter(delivered) - Counter(collected):
            consistent = False
        customers.append({
            "customer_id": _text(customer.get("id"), 120),
            "name": _text(customer.get("name"), 100),
            "person_id": customer.get("person_id"),
            "evidence_id": _text(customer.get("evidence_id"), 128),
            "collection_method": _text(customer.get("collection_method"), 80),
            "delivery_method": _text(customer.get("delivery_method"), 80),
            "loading_confirmation": _text(customer.get("loading_confirmation")),
            "delivery_confirmation": _text(customer.get("delivery_confirmation")),
            "returned_to_bar": customer.get("returned_to_bar") is True,
            "table_location": _text(customer.get("table_location"), 120),
            "reached": customer.get("reached") is True,
            "status": _text(customer.get("status"), 80),
            "ordered": ordered,
            "collected": collected,
            "delivered": delivered,
        })
    if len(source) > 25:
        consistent = False
    # The FSM may only increase delivered_count after delivery_finished, not
    # per individual intermediate placement. Preserve that count verbatim.
    count = getattr(procedure, "delivered_count", None)
    if type(count) is not int or count < 0:
        return None
    if count != sum(len(c["delivered"]) for c in customers):
        consistent = False
    return {
        "assisted": getattr(procedure, "assisted", False) is True,
        "terminal_result": terminal_result,
        "fsm_state": state,
        "bar_location": _text(getattr(procedure, "bar_location", None), 120),
        "failure_reason": _text(getattr(procedure, "failure_reason", None), 500),
        "confirmed_delivered_units": count,
        "customers": customers,
        "snapshot_consistent": consistent,
    }
