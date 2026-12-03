"""Connect Restaurant customer approach and map registration to ROS 2 results.

Bar and table poses come from the same fresh TF / AddLocation service path.
Order capture is intentionally not started until its speech interface is ready.
"""

from .restaurant_procedure import RestaurantProcedure
from .restaurant_search import RestaurantSearch
from .vision_persons import name_key
from .restaurant_hospitality import RestaurantHospitality
from .trial_callbacks import trial_callback
from .restaurant_pick_policy import parse_class_map, planned_pick
from .restaurant_tray import RestaurantTrayInventory
from .restaurant_order import (
    parse_order, parse_confirmation, confirmation_question, valid_menu_items,
    order_summary
)


class RestaurantExecutor(RestaurantHospitality):

    def __init__(self, vision, say, on_finished, on_perception=None, clock=None,
                 bar_registrar=None, table_registrar=None,
                 table_prefix="restaurant_table", menu_items=None,
                 on_listening_changed=None, response_timeout=14.0,
                 max_response_attempts=3, navigation=None,
                 manipulation=None, auto_pick=False, pick_class_map=None,
                 pick_allow_base_motion=False, tray_mode=False, tray_transfer=None,
                 tray_loading_enabled=False, tray_capacity=3,
                 tray_delivery_enabled=False, register_customers=False,
                 return_to_bar=False, evidence_clock=None, search_enabled=False,
                 search_turn=None, search_approach=None):
        self.vision = vision
        self.navigation = navigation
        self.manipulation = manipulation
        # Legacy gripper-only collection stays available to isolated unit tests;
        # the production node forces fixed-tray mode and disables this route.
        self.tray_mode = tray_mode is True
        self.auto_pick = auto_pick is True and not self.tray_mode
        self.pick_class_map = parse_class_map(pick_class_map)
        self.pick_allow_base_motion = pick_allow_base_motion is True
        self.expected_pick_item = None
        self.expected_pick_class = None
        self.pick_result_unknown = False
        self.tray_transfer = tray_transfer
        self.tray_loading_enabled = tray_loading_enabled is True
        self.tray_capacity = tray_capacity
        self.tray_delivery_enabled = tray_delivery_enabled is True and self.tray_mode
        self.tray_inventory = None
        self.tray_pending = False
        self.tray_inflight_item = None
        self.tray_callback_generation = 0
        self.tray_needs_manual_recovery = False
        self.bar_registrar = bar_registrar
        self.table_registrar = table_registrar
        self.table_prefix = table_prefix
        self.pending_table_name = ""
        self.say = say
        self.on_finished = on_finished
        self.on_perception = on_perception
        self.procedure = RestaurantProcedure(clock=clock)
        self.procedure.return_to_bar = return_to_bar
        self.register_customers = register_customers
        self.evidence_clock = evidence_clock
        self.search = (RestaurantSearch(search_turn, search_approach, self._customer_detected,
                                       self._approach_finished, clock=clock, ros_clock=evidence_clock)
                       if search_enabled else None)
        self.search_waiting = False
        self.start_notice_finished = False
        self.start_notice = ''
        self.order_repeat_pending = ''
        self.order_repeat_resume = False
        self.assisted = False
        self.registration_pending = False
        self.registration_started_stamp = None
        self.photo_wait_started = None
        self.manual_loaded = False
        self.active = False
        self.cancel_requested = False
        self.timeout_cancel_requested = False
        self.menu_items = valid_menu_items(menu_items)
        self.on_listening_changed = on_listening_changed
        self.response_timeout = response_timeout
        self.max_response_attempts = max_response_attempts
        self._trial_generation = 0
        self.expected_speech = ""
        self.speech_requested_at = None
        self.awaiting_response = False
        self.response_started_at = None
        self.response_kind = ""
        self.response_attempts = 0

    def start(self, bar_location, assisted=False):
        if self.active:
            return False
        if self.procedure.state in self.procedure.TERMINAL_STATES:
            self.procedure.reset()
        if not self.procedure.start(bar_location, wait_for_bar=self.bar_registrar is not None):
            return False
        self.assisted = assisted is True
        self.procedure.assisted = self.assisted
        self.registration_pending = False
        self.registration_started_stamp = None
        self.photo_wait_started = None
        self.manual_loaded = False
        self.active = True
        self.search_waiting = False
        self.start_notice_finished = False
        title = 'Restaurant Assisted' if self.assisted else 'Restaurant'
        self.start_notice = f"Sure, I'm starting the {title} task. I'll look for a customer now."
        self.start_notice_started = self.procedure.clock()
        self.order_repeat_pending = ''
        self.order_repeat_resume = False
        self._trial_generation += 1
        self.cancel_requested = False
        self.timeout_cancel_requested = False
        self.pending_table_name = ""
        self.expected_pick_item = None
        self.expected_pick_class = None
        self.pick_result_unknown = False
        self.tray_inventory = None
        self.tray_pending = False
        self.tray_inflight_item = None
        self.tray_needs_manual_recovery = False
        self.tray_callback_generation += 1
        self._clear_dialogue()
        if self.bar_registrar is not None:
            if not self.bar_registrar.register(bar_location, trial_callback(self, self._bar_registered)):
                self.procedure.emergency_stop("Couldn't save the initial bar position.")
                self._finish("failed")
                return False
            return True
        return self._start_approach()

    def _bar_registered(self, success):
        if not self.active or self.cancel_requested:
            return
        if not self.procedure.bar_registration_finished(success):
            self._finish("failed")
            return
        if self.on_perception is not None:
            self.on_perception("Restaurant: saved current map pose as bar.")
        self._start_approach()

    def _start_approach(self):
        if self.search is not None:
            if not self.start_notice_finished:
                self.search_waiting = True
                return True
            self.search_waiting = False
            if not self.search.start(self.procedure.orders):
                self.procedure.emergency_stop("Customer search is unavailable.")
                self._finish("failed")
                return False
            return True
        if not self.vision.send_approach_request(
                on_feedback=trial_callback(self, self._customer_detected),
                on_finished=trial_callback(self, self._approach_finished)):
            self.procedure.emergency_stop("Couldn't request the customer approach.")
            self._finish("failed")
            return False
        return True

    def _customer_detected(self, selected_id):
        if (not self.active or self.cancel_requested
                or self.procedure.state != "waiting_for_customer"):
            return
        if type(selected_id) is not int or selected_id < 0:
            return
        name = self.search.selected_name if self.search is not None else ""
        customer_id = f"name:{name_key(name)}" if name else f"track:{selected_id}"
        if self.procedure.customer_detected(customer_id):
            self.procedure.customer['track_id'] = selected_id
            if name:
                self.procedure.customer['name'] = name
            self.procedure.approach_started()
            if self.on_perception is not None:
                self.on_perception(f"Restaurant: waving customer {customer_id} detected.")

    def _approach_finished(self, success, selected_id, stopped=False):
        if not self.active:
            return
        if self.cancel_requested:
            if self.procedure.state == "cancelling":
                self.procedure.cancellation_finished(stopped is True)
            # Even an unexpected terminal failure is final; record it accurately.
            self._finish("cancelled" if stopped is True else "failed")
            return
        if self.procedure.state == "failed":
            self._finish("failed")
            return
        if type(selected_id) is int and selected_id >= 0:
            self._customer_detected(selected_id)
        name = self.search.selected_name if self.search is not None else ""
        expected_id = f"name:{name_key(name)}" if name else f"track:{selected_id}"
        if (success is not True or type(selected_id) is not int or selected_id < 0
                or self.procedure.customer is None
                or self.procedure.customer["id"] != expected_id):
            if self.procedure.state == "approaching_customer":
                self.procedure.approach_finished(False)
            self.procedure.emergency_stop("The customer approach was not confirmed.")
            self._finish("failed")
            return
        if not self.procedure.approach_finished(True):
            self.procedure.emergency_stop("Couldn't confirm arrival at the customer.")
            self._finish("failed")
            return
        if self.on_perception is not None:
            self.on_perception(
                f"Restaurant: reached customer {expected_id}; table position pending."
            )
        if self.table_registrar is None:
            # Legacy, isolated tests may not provide a ROS 2 map registrar.
            # Never pretend that the table has already been saved.
            self.say("I've reached the customer. I'll register this table before taking an order.")
            return
        if (not isinstance(self.table_prefix, str)
                or not self.table_prefix or not self.table_prefix.replace("_", "").isalnum()
                or self.table_prefix == self.procedure.bar_location):
            self.procedure.emergency_stop("Invalid Restaurant table naming configuration.")
            self._finish("failed")
            return
        table_name = f"{self.table_prefix}_{len(self.procedure.customers)}"
        if not self.procedure.table_registration_started():
            self.procedure.emergency_stop("Couldn't start table registration.")
            self._finish("failed")
            return
        self.pending_table_name = table_name
        if not self.table_registrar.register(table_name, trial_callback(self, self._table_registered)):
            self.procedure.table_registration_finished(False, table_name)
            self._finish("failed")

    def _table_registered(self, success):
        if not self.active or self.cancel_requested:
            return
        name = self.pending_table_name
        self.pending_table_name = ""
        if not self.procedure.table_registration_finished(success is True, name):
            self._finish("failed")
            return
        if self.on_perception is not None:
            self.on_perception(f"Restaurant: saved table for {self.procedure.customer['id']} at {name}.")
        if not self.menu_items:
            # Fail closed: without the trial's menu we cannot validate an order.
            self.say("I've saved your table, but the Restaurant menu is not configured yet.")
            return
        if self.register_customers:
            self.procedure.state = "asking_customer_name"
            self._ask("Hi! I'm Rosie. What's your name?", "customer_name")
        else:
            self._start_order_dialogue("Hi! I'm Rosie. What would you like to order?")

    def _listen(self, enabled):
        if self.on_listening_changed is not None:
            self.on_listening_changed(enabled)

    def _clear_dialogue(self):
        self._listen(False)
        self.expected_speech = ""
        self.speech_requested_at = None
        self.awaiting_response = False
        self.response_started_at = None
        self.response_kind = ""
        self.response_attempts = 0

    def _ask(self, text, kind):
        self.awaiting_response = False
        self._listen(False)
        self.expected_speech = text
        self.response_kind = kind
        self.speech_requested_at = self.procedure.clock()
        self.response_started_at = None
        self.say(text)

    def speech_finished(self, text):
        """Wait for actual TTS completion before listening or navigating."""
        if self.active and not self.cancel_requested:
            if self.search is not None and text == self.start_notice and not self.start_notice_finished:
                self.start_notice_finished = True
                if self.search_waiting:
                    return self._start_approach()
                return True
            if self.order_repeat_pending and text == self.order_repeat_pending:
                self._order_repeat_finished()
                return True
        if (not self.active or self.cancel_requested or not self.expected_speech
                or text != self.expected_speech or self.awaiting_response):
            return False
        state = self.procedure.state
        if self._hospitality_speech_finished(state):
            return True
        if state == "ready_to_go_to_bar" and self.response_kind == "bar_departure":
            self.expected_speech = ""
            self.speech_requested_at = None
            self.response_kind = ""
            return self._start_bar_navigation()
        if state == "telling_barman" and self.response_kind == "barman_announcement":
            self.expected_speech = ""
            self.speech_requested_at = None
            self.response_kind = ""
            if not self.procedure.barman_communication_finished(True):
                self.procedure.emergency_stop("Couldn't finish telling the barman.")
                self._finish("failed")
                return False
            if self.on_perception is not None:
                self.on_perception("Restaurant: order announced at the bar; ready for collection.")
            # The barman was addressed audibly; no claim of human confirmation.
            if self.assisted:
                return self._start_manual_collection()
            if self.tray_loading_enabled:
                return self._start_tray_collection()
            if self.auto_pick:
                return self._start_collection()
            return True
        if state == "ready_to_return_customer" and self.response_kind == "tray_departure":
            self.expected_speech = ""
            self.speech_requested_at = None
            self.response_kind = ""
            return self._start_customer_return()
        if state == "waiting_for_customer" and self.response_kind == "next_customer":
            self.expected_speech = ""
            self.speech_requested_at = None
            self.response_kind = ""
            return self._start_approach()
        if state not in ("listening_order", "confirming_order", "asking_customer_name"):
            return False
        self.expected_speech = ""
        self.speech_requested_at = None
        self.awaiting_response = True
        self.response_started_at = self.procedure.clock()
        self._listen(True)
        return True

    def _start_bar_navigation(self):
        if self.navigation is None:
            # Never leave a confirmed order indefinitely stuck if the
            # navigation integration is unavailable.
            self.procedure.emergency_stop("Bar navigation is unavailable.")
            self._finish("failed")
            return False
        if not self.procedure.bar_navigation_started():
            self.procedure.emergency_stop("Couldn't begin the return to the bar.")
            self._finish("failed")
            return False
        if self.on_perception is not None:
            self.on_perception("Restaurant: returning to " + self.procedure.bar_location)
        if not self.navigation.send_request(
                self.procedure.bar_location, on_finished=trial_callback(self, self._bar_navigation_finished)):
            # send_request may call its callback synchronously on request error.
            if self.active and self.procedure.state == "navigating_to_bar":
                self.procedure.bar_navigation_finished(False)
                self._finish("failed")
            return False
        return True

    def _bar_navigation_finished(self, success):
        if not self.active:
            return
        if self.cancel_requested:
            if self.procedure.state == "cancelling":
                # A terminal navigation callback proves the Action is no longer running.
                self.procedure.cancellation_finished(True)
            self._finish("cancelled")
            return
        if self.procedure.state in self.procedure.TERMINAL_STATES:
            self._finish("failed")
            return
        if not self.procedure.bar_navigation_finished(success is True):
            self._finish("failed")
            return
        if self.on_perception is not None:
            self.on_perception("Restaurant: arrived at the bar after confirmed navigation.")
        if not self.procedure.barman_communication_started():
            self.procedure.emergency_stop("Couldn't start speaking to the barman.")
            self._finish("failed")
            return
        message = ("Hello! The customer ordered " +
                   order_summary(self.procedure.customer["order"]) +
                   ". Could you prepare these items, please?")
        self._ask(message, "barman_announcement")

    def _start_tray_collection(self):
        """Prepare multi-item tray loading only when an approved adapter exists.

        This stage deliberately does not invoke unsupported PickObject/
        PlaceObject(target='tray') requests. A supported adapter must perform
        pick+place and produce a *verified placement receipt* per unit.
        """
        if (not self.active or self.cancel_requested or self.assisted
                or self.procedure.state != "ready_to_collect"):
            return False
        if self.tray_transfer is None:
            self.procedure.emergency_stop(
                "Fixed-tray manipulation adapter is not available.")
            self._finish("failed")
            return False
        try:
            inventory = RestaurantTrayInventory(
                self.procedure.customer["order"], self.tray_capacity)
        except (KeyError, TypeError, ValueError):
            self.procedure.emergency_stop("The order exceeds the fixed-tray capacity.")
            self._finish("failed")
            return False
        if self.tray_transfer.is_active():
            self.procedure.emergency_stop("Tray transfer is already in progress.")
            self._finish("failed")
            return False
        if not self.procedure.collection_started():
            return False
        self.tray_inventory = inventory
        return self._request_next_tray_item()

    def _request_next_tray_item(self):
        if self.order_repeat_pending:
            return False
        if (not self.active or self.cancel_requested or self.tray_needs_manual_recovery
                or self.procedure.state != "collecting_order"
                or self.tray_inventory is None or self.tray_pending):
            return False
        item = self.tray_inventory.next_item
        if item is None:
            if not self.tray_inventory.contents_match_order():
                self._tray_manual_recovery("The tray inventory cannot be verified.")
                return False
            if not self.procedure.collection_finished(self.tray_inventory.stored):
                self._tray_manual_recovery("Couldn't register the loaded tray.")
                return False
            if self.on_perception is not None:
                self.on_perception("Restaurant: all items verified on fixed tray: " +
                                   ", ".join(self.tray_inventory.stored))
            if self.tray_delivery_enabled:
                self._ask("All ordered items are on my tray. I'll return to your table now.",
                          "tray_departure")
            else:
                self.say("All ordered items are on my tray. I'm ready to return to your table.")
            return True
        self.tray_pending = True
        self.tray_inflight_item = item
        generation = self.tray_callback_generation
        if self.on_perception is not None:
            self.on_perception("Restaurant: requesting transfer to fixed tray for " + item)
        try:
            accepted = self.tray_transfer.transfer_to_tray(
                item, on_finished=lambda outcome, receipt:
                self._tray_item_finished(generation, item, outcome, receipt))
        except Exception:
            accepted = False
        if not accepted:
            if self.tray_pending and self.active:
                # Dispatch failure is not evidence that the gripper is empty.
                self._tray_manual_recovery("Tray transfer request was not accepted.")
            return False
        return True

    def _tray_item_finished(self, generation, requested, outcome, receipt):
        if (not self.active or self.tray_callback_generation != generation
                or not self.tray_pending or self.tray_inflight_item != requested):
            return
        self.tray_pending = False
        self.tray_inflight_item = None
        if self.cancel_requested or self.procedure.state == "cancelling":
            self._tray_manual_recovery("Tray transfer was interrupted; inspect the tray and arm.")
            return
        if (self.procedure.state != "collecting_order"
                or outcome != "succeeded" or self.tray_inventory is None
                or not self.tray_inventory.register_placement(receipt)):
            self._tray_manual_recovery("Tray placement could not be confirmed.")
            return
        if self.on_perception is not None:
            receipt_id = getattr(receipt, "object_id", None)
            receipt_slot = getattr(receipt, "tray_slot", None)
            detail = (f" (manipulation ID {receipt_id}, {receipt_slot})"
                      if type(receipt_id) is int and isinstance(receipt_slot, str)
                      else "")
            self.on_perception("Restaurant: placed " + requested + detail +
                               " on fixed tray; awaiting next item.")
        self._request_next_tray_item()

    def _start_customer_return(self):
        """Navigate with a verified loaded tray only when explicitly enabled."""
        if self.assisted:
            return self._manual_customer_return()
        if (self.assisted or not self.active or self.cancel_requested or self.tray_needs_manual_recovery
                or not self.tray_delivery_enabled
                or self.procedure.state != "ready_to_return_customer"
                or self.tray_inventory is None
                or not self.tray_inventory.contents_match_order()
                or self.tray_pending):
            return False
        if self.navigation is None or self.tray_transfer is None:
            self._tray_manual_recovery("Navigation or tray adapter unavailable with loaded products.")
            return False
        if self.tray_transfer.is_active() or self.navigation.is_active():
            return False
        customer = self.procedure.customer
        table = customer.get("table_location") if isinstance(customer, dict) else None
        if not isinstance(table, str) or not table.strip():
            self._tray_manual_recovery("No confirmed customer table destination.")
            return False
        if not self.procedure.customer_navigation_started():
            return False
        if self.on_perception is not None:
            self.on_perception("Restaurant: returning to registered table " + table)
        try:
            accepted = self.navigation.send_request(
                table, on_finished=trial_callback(self, self._customer_return_finished)
            )
        except Exception:
            accepted = False
        if not accepted:
            if self.active and self.procedure.state == "returning_to_customer":
                self._tray_manual_recovery("Couldn't request return to customer with loaded tray.")
            return False
        return True

    def _customer_return_finished(self, success):
        if self.assisted:
            return self._manual_customer_arrived(success)
        if not self.active or self.tray_needs_manual_recovery:
            return
        if self.procedure.state != "returning_to_customer":
            if self.tray_inventory is not None and self.tray_inventory.remaining_on_tray():
                self._tray_manual_recovery("Unexpected navigation result while carrying products.")
            return
        if success is not True or not self.procedure.customer_navigation_finished(True):
            self._tray_manual_recovery("Table arrival was not confirmed with loaded tray.")
            return
        if not self.procedure.delivery_started():
            self._tray_manual_recovery("Couldn't begin delivery at the customer table.")
            return
        if self.on_perception is not None:
            self.on_perception("Restaurant: arrived at customer's registered table; delivery starting.")
        self._request_next_table_delivery()

    def _request_next_table_delivery(self):
        if (self.assisted or not self.active or self.cancel_requested or self.tray_needs_manual_recovery
                or not self.tray_delivery_enabled or self.tray_pending
                or self.procedure.state != "delivering_order"
                or self.tray_inventory is None or self.tray_transfer is None):
            return False
        item = self.tray_inventory.next_delivery
        if item is None:
            if not self.tray_inventory.deliveries_complete():
                self._tray_manual_recovery("Cannot verify all products were served on the table.")
                return False
            if not self.procedure.delivery_finished(self.tray_inventory.delivered):
                self._tray_manual_recovery("Couldn't register completed table delivery.")
                return False
            if self.on_perception is not None:
                self.on_perception("Restaurant: all items placed on the customer's table.")
            self.tray_inventory = None
            if self.procedure.return_to_bar:
                return self._announce_bar_reset()
            state = self.procedure.state
            if state in self.procedure.TERMINAL_STATES:
                self.say("All orders have been placed on the customers' tables. Restaurant is complete.")
                self._finish(state)
                return True
            if state == "waiting_for_customer":
                self._ask("Your order is on your table. I'll look for the next customer.",
                          "next_customer")
                return True
            self._tray_manual_recovery("Unexpected Restaurant state after delivery.")
            return False
        if not callable(getattr(self.tray_transfer, "transfer_to_customer_table", None)):
            self._tray_manual_recovery("No approved tray-to-customer-table adapter is available.")
            return False
        self.tray_pending = True
        self.tray_inflight_item = item
        generation = self.tray_callback_generation
        if self.on_perception is not None:
            self.on_perception("Restaurant: placing " + item + " on customer's table.")
        try:
            accepted = self.tray_transfer.transfer_to_customer_table(
                item, on_finished=lambda outcome, receipt:
                self._table_item_finished(generation, item, outcome, receipt)
            )
        except Exception:
            accepted = False
        if not accepted:
            if self.active and self.tray_pending:
                self._tray_manual_recovery("Tray-to-table Action was not accepted.")
            return False
        return True

    def _table_item_finished(self, generation, requested, outcome, receipt):
        if (not self.active or self.tray_callback_generation != generation
                or not self.tray_pending or self.tray_inflight_item != requested):
            return
        self.tray_pending = False
        self.tray_inflight_item = None
        if (self.cancel_requested or self.procedure.state != "delivering_order"
                or outcome != "succeeded" or self.tray_inventory is None
                or not self.tray_inventory.register_table_delivery(receipt)):
            self._tray_manual_recovery("Delivery to customer table was not confirmed.")
            return
        if self.on_perception is not None:
            receipt_id = getattr(receipt, "object_id", None)
            detail = (f" (manipulation ID {receipt_id})"
                      if type(receipt_id) is int else "")
            self.on_perception("Restaurant: placed " + requested + detail +
                               " on customer table.")
        self._request_next_table_delivery()

    def _tray_manual_recovery(self, reason):
        """Never release global task ownership on uncertain physical contents."""
        self.tray_needs_manual_recovery = True
        if self.navigation is not None and self.navigation.is_active():
            self.navigation.cancel_current()
        if self.tray_transfer is not None and self.tray_transfer.is_active():
            self.tray_transfer.cancel_current()
        self.tray_pending = False
        self.tray_inflight_item = None
        self.tray_callback_generation += 1
        self.procedure.state = "manual_recovery"
        self._clear_dialogue()
        if self.on_perception is not None:
            self.on_perception("Restaurant SAFETY: " + reason)
        self.say("Please stop the robot. The arm and tray require a safety check.")

    def _start_collection(self):
        """Pick ONE item into the gripper; the customer trip comes later.

        PickAndPlaceMany cannot transport objects across the arena. Picking
        multiple units now would silently imply an onboard tray that the
        team's interface doesn't provide.
        """
        if self.assisted or not self.active or self.cancel_requested or self.procedure.state != "ready_to_collect":
            return False
        order = self.procedure.customer["order"] if self.procedure.customer else None
        selection = planned_pick(order, self.pick_class_map)
        if selection is None or self.manipulation is None:
            self.procedure.emergency_stop(
                "Restaurant pick requires a configured menu-to-Vision class mapping and Manipulation."
            )
            self._finish("failed")
            return False
        if (getattr(self.manipulation, "held_object_name", None)
                or self.manipulation.is_active()):
            self.procedure.emergency_stop("The robot arm is busy or already holding an object.")
            self._finish("failed")
            return False
        if not self.procedure.collection_started():
            self.procedure.emergency_stop("Couldn't begin collecting the Restaurant order.")
            self._finish("failed")
            return False
        self.expected_pick_item, self.expected_pick_class = selection
        if self.on_perception is not None:
            self.on_perception("Restaurant: requesting PickObject class " +
                               self.expected_pick_class + " (one unit).")
        accepted = self.manipulation.send_pick_request(
            self.expected_pick_class,
            on_feedback=trial_callback(self, self._pick_feedback),
            on_finished=trial_callback(self, self._pick_finished),
            allow_base_motion=self.pick_allow_base_motion,
        )
        if not accepted:
            # Requester can invoke callback synchronously on a request error.
            if self.active and self.procedure.state == "collecting_order":
                self.procedure.emergency_stop("PickObject could not be requested.")
                self._finish("failed")
            return False
        return True

    def _pick_feedback(self, feedback):
        if not self.active or self.procedure.state != "collecting_order":
            return
        # Informative only: feedback never proves that an item was picked.
        stage = getattr(feedback, "stage", "")
        if stage == "carrying" and self.on_perception is not None:
            self.on_perception("Restaurant: PickObject carrying feedback; awaiting Result.")

    def _enter_manual_recovery(self, reason):
        # An uncertain outcome or an unexpected held item must not release the
        # global procedure lock. The operator must secure the gripper and
        # restart Interaction after inspecting the robot.
        self.pick_result_unknown = True
        self.procedure.state = "manual_recovery"
        self._clear_dialogue()
        if self.on_perception is not None:
            self.on_perception("Restaurant SAFETY: " + reason)
        self.say("The arm needs a safety check. Please stop the robot and inspect the gripper.")

    def _pick_finished(self, outcome, result):
        if not self.active:
            return
        if outcome == "error" or (result is None and outcome != "rejected"):
            self._enter_manual_recovery("PickObject result could not be confirmed.")
            return
        held = getattr(result, "holding", None)
        if (result is not None and not isinstance(held, str)):
            self._enter_manual_recovery("PickObject returned no valid gripper holding state.")
            return
        if (isinstance(held, str) and held.strip()
                and (self.cancel_requested or outcome != "succeeded")):
            self._enter_manual_recovery("An object remains in the gripper after a non-successful pick.")
            return
        if self.cancel_requested:
            if self.procedure.state == "cancelling":
                self.procedure.cancellation_finished(True)
            self._finish("cancelled")
            return
        if self.procedure.state in self.procedure.TERMINAL_STATES:
            self._finish("failed")
            return
        item, class_name = self.expected_pick_item, self.expected_pick_class
        if self.procedure.state != "collecting_order" or not item or not class_name:
            return
        got_name = getattr(result, "object_name", None)
        holding = getattr(result, "holding", None)
        confirmed = (
            outcome == "succeeded" and getattr(result, "success", None) is True
            and isinstance(got_name, str) and got_name.strip().casefold() == class_name
            and isinstance(holding, str) and holding.strip().casefold() == class_name
        )
        if not confirmed:
            if isinstance(held, str) and held.strip():
                self._enter_manual_recovery(
                    "PickObject returned an item other than the requested class."
                )
            else:
                self.procedure.emergency_stop(
                    "The requested item was not confirmed in the gripper."
                )
                self._finish("failed")
            return
        # Record the *customer's* product, not the YOLO class, and just one
        # transported unit. 2-3 item orders need extra trips or a real tray.
        if not self.procedure.collection_finished([item]):
            self.procedure.emergency_stop("Couldn't record the collected item.")
            self._finish("failed")
            return
        self.expected_pick_item = None
        self.expected_pick_class = None
        if self.on_perception is not None:
            self.on_perception("Restaurant: PickObject Result confirmed one " + item +
                               " in the gripper; table return pending.")
        self.say("I've picked up the " + item + ". I'll take it to the customer's table.")
        # The navigation and handover are integrated in stage 7.

    def answer_received(self, text):
        """Process a reply only in the corresponding open dialogue window."""
        if not self.active or self.cancel_requested or not self.awaiting_response:
            return False
        state = self.procedure.state
        if state in ("asking_customer_name", "collecting_order", "delivering_order"):
            return self._hospitality_answer(text)
        if state not in ("listening_order", "confirming_order"):
            return False
        self.awaiting_response = False
        self.response_started_at = None
        self._listen(False)
        if state == "listening_order":
            order = parse_order(text, self.menu_items)
            if order is None:
                return self._retry("Sorry, I didn't understand that order. Please repeat it.")
            if not self.procedure.order_captured(order):
                self.procedure.emergency_stop("The order could not be validated.")
                self._finish("failed")
                return True
            self.response_attempts = 0
            if not self.procedure.confirmation_started():
                self.procedure.emergency_stop("Couldn't begin order confirmation.")
                self._finish("failed")
                return True
            if self.on_perception is not None:
                self.on_perception("Restaurant: customer requested " + ", ".join(order))
            self._ask(confirmation_question(order), "confirmation")
            return True
        confirmation = parse_confirmation(text)
        if confirmation is None:
            return self._retry("Please say yes or no. " +
                               confirmation_question(self.procedure.customer["order"]))
        if not self.procedure.confirmation_finished(confirmation):
            self.procedure.emergency_stop("Couldn't confirm the customer's order.")
            self._finish("failed")
            return True
        self.response_attempts = 0
        if confirmation:
            if self.on_perception is not None:
                self.on_perception("Restaurant: order confirmed for " +
                                   self.procedure.customer["table_location"])
            self._ask("Thank you. I'll get your order from the bar.",
                      "bar_departure")
            # Return to the bar only after this sentence has been spoken.
        else:
            self._start_order_dialogue("Okay. What would you like to order instead?")
        return True

    def _retry(self, question):
        self.response_attempts += 1
        if self.response_attempts >= self.max_response_attempts:
            self.procedure.emergency_stop("The customer's reply could not be understood.")
            self._finish("failed")
        else:
            self._ask(question, self.response_kind)
        return True

    def _start_order_dialogue(self, question):
        if not self.procedure.order_listening_started():
            self.procedure.emergency_stop("Couldn't open the order dialogue.")
            self._finish("failed")
            return
        self.response_attempts = 0
        self._ask(question, "order")

    def request_cancel(self):
        if not self.active or self.pick_result_unknown or self.tray_needs_manual_recovery:
            return False
        if self.search is not None and self.search.active:
            self.cancel_requested = True
            self._clear_dialogue()
            self.procedure.state = "cancelling"
            self.search.cancel()
            return True
        if self.assisted:
            return self._cancel_assisted()
        if ((self.tray_inventory is not None
             and self.tray_inventory.remaining_on_tray()) or self.tray_pending):
            self._tray_manual_recovery(
                "Cancellation while the robot may have products on its tray.")
            return False
        if (self.procedure.state == "ready_to_return_customer"
                and self.manipulation is not None
                and getattr(self.manipulation, "held_object_name", None)):
            # Don't clear the task lock while a load is still in the gripper.
            self._enter_manual_recovery("Cancellation requested while carrying a product.")
            return False
        vision_active = self.vision.is_active()
        navigation_active = self.navigation is not None and self.navigation.is_active()
        manipulation_active = self.manipulation is not None and self.manipulation.is_active()
        physical_active = vision_active or navigation_active or manipulation_active
        saving_table = self.procedure.state == "registering_table"
        if (self.bar_registrar is not None
                and self.procedure.state == "registering_bar"):
            self.bar_registrar.clear()
        if saving_table and self.table_registrar is not None:
            self.table_registrar.clear()
            self.pending_table_name = ""
        if not self.procedure.request_cancel():
            return False
        self._clear_dialogue()
        self.cancel_requested = True
        # The procedure is in waiting_for_customer until Vision detects a
        # person, but ApproachRaisedHand may already be moving the robot.
        if physical_active and self.procedure.state == "cancelled":
            self.procedure.state = "cancelling"
        if self.procedure.state == "cancelling":
            if not physical_active:
                # The map callback was invalidated, or this is pure dialogue.
                # No physical Action needs a terminal result at this point.
                self.procedure.cancellation_finished(True)
                self._finish("cancelled")
            else:
                # The Action result, not the cancel acknowledgement,
                # releases the lock while Vision may still be moving.
                if vision_active:
                    if self.registration_pending:
                        self.vision.cancel_register()
                    else:
                        self.vision.cancel_approach()
                if navigation_active:
                    self.navigation.cancel_current()
                if manipulation_active:
                    self.manipulation.cancel_current()
        elif self.procedure.state == "cancelled":
            self._finish("cancelled")
        return True

    def update(self):
        if not self.active or self.pick_result_unknown or self.tray_needs_manual_recovery:
            return
        self.procedure.update()
        if (self.search_waiting and not self.start_notice_finished
                and self.procedure.clock() - self.start_notice_started >= 50):
            self.search_waiting = False
            self.procedure.emergency_stop("The Restaurant start announcement did not finish.")
        if self.search is not None and self.search.active:
            if self.procedure.state in self.procedure.TERMINAL_STATES:
                self.search.cancel('timeout')
            else:
                self.search.update()
            return
        if self._hospitality_update():
            return
        if self.procedure.state not in self.procedure.TERMINAL_STATES:
            now = self.procedure.clock()
            if (self.awaiting_response and self.response_started_at is not None
                    and now - self.response_started_at >= self.response_timeout):
                self.awaiting_response = False
                self.response_started_at = None
                self._listen(False)
                question = ("Please say yes or no. " +
                            confirmation_question(self.procedure.customer["order"])
                            if self.procedure.state == "confirming_order" else
                            "Sorry, I didn't catch that. Could you repeat your order?")
                self._retry(question)
                return
            if (self.expected_speech and self.speech_requested_at is not None
                    and now - self.speech_requested_at >= 50.0):
                self.procedure.emergency_stop("TTS did not finish the Restaurant question.")
            else:
                return
        if self.bar_registrar is not None and self.bar_registrar.pending:
            self.bar_registrar.clear()
        if self.table_registrar is not None and self.table_registrar.pending:
            self.table_registrar.clear()
        self.pending_table_name = ""
        if self.vision.is_active():
            if not self.timeout_cancel_requested:
                self.timeout_cancel_requested = (self.vision.cancel_register() if self.registration_pending
                                                 else self.vision.cancel_approach())
            return
        if self.navigation is not None and self.navigation.is_active():
            if not self.timeout_cancel_requested:
                self.timeout_cancel_requested = self.navigation.cancel_current()
            # Never report termination or release another procedure until
            # NavigateToLocation delivers its terminal Action result.
            return
        if not self.assisted and self.manipulation is not None and self.manipulation.is_active():
            if not self.timeout_cancel_requested:
                self.timeout_cancel_requested = self.manipulation.cancel_current()
            # Never release the procedure before the final PickObject result.
            return
        if (self.tray_pending or (self.tray_inventory is not None
                                  and self.tray_inventory.remaining_on_tray())):
            if self.tray_transfer is not None and self.tray_transfer.is_active():
                self.tray_transfer.cancel_current()
            self._tray_manual_recovery("Timed out with possibly loaded tray.")
            return
        self._finish("failed")

    def _finish(self, status):
        if not self.active:
            return
        self.active = False
        self._clear_dialogue()
        if status == "failed":
            self.say(self.procedure.failure_reason or "The Restaurant task could not continue.")
        self.on_finished(status)
