"""Result-driven states for RoboCup@Home Restaurant (sub-league B).

The ROS 2 coordinator owns navigation, vision, speech, manipulation and the
customer-table map. This module only validates state changes and records
confirmed outcomes. No success is inferred from an accepted Action goal.
"""

import time
from collections import Counter


class RestaurantProcedure:

    ACTIVE_STATES = (
        "approaching_customer", "registering_table", "listening_order",
        "confirming_order", "navigating_to_bar", "telling_barman",
        "collecting_order", "returning_to_customer", "delivering_order",
        "asking_customer_name", "registering_customer", "awaiting_customer_photo",
        "returning_to_bar_after_delivery",
    )
    TERMINAL_STATES = ("completed", "partial", "failed", "cancelled")

    def __init__(self, clock=None, timeout_seconds=900.0, max_orders=2):
        self.clock = clock or time.monotonic
        self.timeout_seconds = timeout_seconds
        self.max_orders = max_orders
        self.return_to_bar = False
        self.assisted = False
        self.reset()

    def reset(self):
        self.state = "idle"
        self.started_at = None
        self.failure_reason = ""
        self.bar_location = ""
        self.customer = None
        self.customers = []
        self.orders = []
        self.delivered_count = 0
        self.evidence = {}

    def start(self, bar_location, wait_for_bar=False):
        if (self.state != "idle" or not isinstance(bar_location, str)
                or not bar_location.strip() or self.max_orders < 1
                or self.timeout_seconds <= 0):
            return False
        self.reset()
        self.bar_location = bar_location.strip()
        self.started_at = self.clock()
        self.state = "registering_bar" if wait_for_bar else "waiting_for_customer"
        return True

    def bar_registration_finished(self, success):
        if self.update() != "registering_bar":
            return False
        if success is not True:
            self._fail("The starting bar location could not be saved.")
            return False
        self.state = "waiting_for_customer"
        return True

    def update(self):
        if self.state in ("idle",) + self.TERMINAL_STATES:
            return self.state
        if self.started_at is not None and self.clock() - self.started_at >= self.timeout_seconds:
            self.failure_reason = "The Restaurant time limit was reached."
            self.state = "partial" if self.delivered_count else "failed"
        return self.state

    def remaining_seconds(self):
        if self.started_at is None:
            return self.timeout_seconds
        return max(0.0, self.timeout_seconds - (self.clock() - self.started_at))

    def customer_detected(self, customer_id, evidence_id=""):
        if self.update() != "waiting_for_customer":
            return False
        if (not isinstance(customer_id, str) or not customer_id.strip()
                or not isinstance(evidence_id, str)):
            return False
        customer_id = customer_id.strip()
        if any(item["id"] == customer_id for item in self.customers):
            return False
        self.customer = {"id": customer_id, "evidence_id": evidence_id.strip(),
                         "table_location": "", "reached": False, "order": [],
                         "collected": [], "delivered": [], "status": "detected"}
        self.customers.append(self.customer)
        self.state = "ready_to_approach"
        return True

    def customer_evidence_received(self, customer_id, evidence_id):
        if (self.update() in self.TERMINAL_STATES or not isinstance(customer_id, str)
                or not isinstance(evidence_id, str) or not evidence_id.strip()):
            return False
        if not any(item["id"] == customer_id for item in self.customers):
            return False
        self.evidence.setdefault(customer_id, set()).add(evidence_id.strip())
        return True

    def approach_started(self):
        return self._advance("ready_to_approach", "approaching_customer")

    def approach_finished(self, success):
        if self.update() != "approaching_customer":
            return False
        if success is not True:
            # Keep the detection and image evidence even when unreachable.
            self.customer["status"] = "unreachable"
            self.customer = None
            self.state = "waiting_for_customer"
            return False
        self.customer["reached"] = True
        self.state = "ready_to_register_table"
        return True

    def table_registration_started(self):
        return self._advance("ready_to_register_table", "registering_table")

    def table_registration_finished(self, success, location):
        if self.update() != "registering_table":
            return False
        if success is not True or not isinstance(location, str) or not location.strip():
            self._fail("The customer's table could not be saved.")
            return False
        self.customer["table_location"] = location.strip()
        self.state = "ready_to_listen"
        return True

    def order_listening_started(self):
        return self._advance("ready_to_listen", "listening_order")

    def order_captured(self, objects):
        if self.update() != "listening_order":
            return False
        if (not isinstance(objects, (list, tuple)) or not 1 <= len(objects) <= 3
                or any(not isinstance(name, str) or not name.strip() for name in objects)):
            return False
        self.customer["order"] = [name.strip() for name in objects]
        self.state = "ready_to_confirm_order"
        return True

    def confirmation_started(self):
        return self._advance("ready_to_confirm_order", "confirming_order")

    def confirmation_finished(self, confirmed):
        if self.update() != "confirming_order" or not isinstance(confirmed, bool):
            return False
        if not confirmed:
            self.customer["order"] = []
            self.state = "ready_to_listen"
            return True
        self.state = "ready_to_go_to_bar"
        return True

    def bar_navigation_started(self):
        return self._advance("ready_to_go_to_bar", "navigating_to_bar")

    def bar_navigation_finished(self, success):
        return self._result("navigating_to_bar", success, "ready_to_tell_barman",
                            "The robot could not return to the bar.")

    def barman_communication_started(self):
        return self._advance("ready_to_tell_barman", "telling_barman")

    def barman_communication_finished(self, success):
        return self._result("telling_barman", success, "ready_to_collect",
                            "The robot could not communicate the order to the barman.")

    def collection_started(self):
        return self._advance("ready_to_collect", "collecting_order")

    def collection_finished(self, collected):
        if self.update() != "collecting_order" or not self._valid_subset(collected, self.customer["order"]):
            return False
        self.customer["collected"] = list(collected)
        if not collected:
            self._finish_order("not_collected")
        else:
            self.state = "ready_to_return_customer"
        return True

    def customer_navigation_started(self):
        return self._advance("ready_to_return_customer", "returning_to_customer")

    def customer_navigation_finished(self, success):
        return self._result("returning_to_customer", success, "ready_to_deliver",
                            "The robot could not return to the customer's table.")

    def delivery_started(self):
        return self._advance("ready_to_deliver", "delivering_order")

    def delivery_finished(self, delivered):
        if self.update() != "delivering_order" or not self._valid_subset(delivered, self.customer["collected"]):
            return False
        self.customer["delivered"] = list(delivered)
        self.delivered_count += len(delivered)
        full = Counter(delivered) == Counter(self.customer["order"])
        self._finish_order("served" if full else "partially_served")
        return True

    def finish(self):
        if self.update() != "waiting_for_customer":
            return False
        self._finish_procedure()
        return True

    def request_cancel(self):
        if self.update() in ("idle", "cancelling") + self.TERMINAL_STATES:
            return False
        self.state = "cancelling" if self.state in self.ACTIVE_STATES else "cancelled"
        return True

    def cancellation_finished(self, success):
        if self.state != "cancelling":
            return False
        if success is True:
            self.state = "cancelled"
            return True
        self._fail("Cancellation was not confirmed.")
        return False

    def emergency_stop(self, reason="Unsafe condition detected."):
        if self.update() in ("idle",) + self.TERMINAL_STATES:
            return False
        self._fail(reason if isinstance(reason, str) and reason.strip()
                   else "Unsafe condition detected.")
        return True

    def _finish_order(self, status):
        self.customer["status"] = status
        self.orders.append(self.customer)
        self.customer = None
        if self.return_to_bar:
            self.state = "ready_to_return_bar"
        elif len(self.orders) >= self.max_orders:
            self._finish_procedure()
        else:
            self.state = "waiting_for_customer"

    def bar_reset_started(self):
        return self._advance("ready_to_return_bar", "returning_to_bar_after_delivery")

    def bar_reset_finished(self, success):
        if self.update() != "returning_to_bar_after_delivery":
            return False
        if success is not True:
            self._fail("The return to the bar after delivery was not confirmed.")
            return False
        self.orders[-1]["returned_to_bar"] = True
        if len(self.orders) >= self.max_orders:
            self._finish_procedure()
        else:
            self.state = "waiting_for_customer"
        return True

    def _finish_procedure(self):
        if len(self.orders) >= self.max_orders and all(item["status"] == "served" for item in self.orders):
            self.state = "completed"
        else:
            self.state = "partial" if self.delivered_count else "failed"

    def _advance(self, expected, target):
        if self.update() != expected:
            return False
        self.state = target
        return True

    def _result(self, expected, success, target, error):
        if self.update() != expected:
            return False
        if success is not True:
            self._fail(error)
            return False
        self.state = target
        return True

    def _valid_subset(self, items, available):
        if not isinstance(items, (list, tuple)):
            return False
        if any(not isinstance(item, str) or not item.strip() for item in items):
            return False
        return not (Counter(items) - Counter(available))

    def _fail(self, reason):
        self.failure_reason = reason
        self.state = "failed"
