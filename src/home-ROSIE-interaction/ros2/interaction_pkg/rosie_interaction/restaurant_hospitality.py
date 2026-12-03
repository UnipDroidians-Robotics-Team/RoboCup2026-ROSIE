"""Shared customer registration, human handover and return-to-bar stages.

Human confirmations are recorded as such, never as manipulation Action results.
Only Restaurant uses these stages; Personal Recognition keeps its own dialogue.
"""
import math
import time

from .personal_recognition_executor import parse_name_answer, name_was_declined
from .vision_persons import name_key
from .restaurant_order import parse_confirmation, order_summary, is_order_repeat_request
from .trial_callbacks import trial_callback


class RestaurantHospitality:
    def repeat_order(self, text):
        if not is_order_repeat_request(text):
            return False
        if not self.active or self.cancel_requested or self.order_repeat_pending:
            return True
        customer = self.procedure.customer
        if (customer is None or self.procedure.state not in ('ready_to_collect', 'collecting_order')
                or not customer.get('order')):
            self.say("I can repeat the order when I'm at the bar.")
            return True
        self.order_repeat_pending = 'The customer ordered ' + order_summary(customer['order']) + '.'
        self.order_repeat_resume = self.awaiting_response
        self.awaiting_response = False
        self._listen(False)
        self.order_repeat_started = self.procedure.clock()
        self.say(self.order_repeat_pending)
        return True

    def _order_repeat_finished(self):
        self.order_repeat_pending = ''
        if self.order_repeat_resume:
            self.order_repeat_resume = False
            self.awaiting_response = True
            self.response_started_at = self.procedure.clock()
            self._listen(True)
        elif (not self.assisted and self.procedure.state == 'collecting_order'
              and self.tray_inventory is not None and not self.tray_pending):
            self._request_next_tray_item()

    def _hospitality_speech_finished(self, state):
        kind = self.response_kind
        if kind == 'customer_registration' and state == 'registering_customer':
            self.expected_speech = ''
            self.speech_requested_at = None
            self.response_kind = ''
            self._register_customer()
            return True
        if kind in ('manual_load', 'manual_unload') and state in ('collecting_order', 'delivering_order'):
            self.expected_speech = ''
            self.speech_requested_at = None
            self.awaiting_response = True
            self.response_started_at = self.procedure.clock()
            self._listen(True)
            return True
        if kind == 'bar_reset' and state == 'ready_to_return_bar':
            self.expected_speech = ''
            self.speech_requested_at = None
            self.response_kind = ''
            self._return_to_bar_after_delivery()
            return True
        if kind == 'service_complete' and state == 'completed':
            self.expected_speech = ''
            self.speech_requested_at = None
            self._finish('completed')
            return True
        return False

    def _hospitality_answer(self, text):
        state = self.procedure.state
        self.awaiting_response = False
        self.response_started_at = None
        self._listen(False)
        if state == 'asking_customer_name':
            name = None if name_was_declined(text) else parse_name_answer(text)
            if not name:
                self._ask("Sorry, could you tell me your name again?", 'customer_name')
                return True
            self.procedure.customer['name'] = name
            self.procedure.state = 'registering_customer'
            self._ask(f"Nice to meet you, {name}. Please look at me while I register you.",
                      'customer_registration')
            return True
        if not self.assisted:
            return False
        confirmed = parse_confirmation(text)
        if confirmed is not True:
            prefix = ('Okay. ' if confirmed is False else 'Please answer yes or no. ')
            self._ask(prefix + self._handover_question(), self.response_kind)
            return True
        customer = self.procedure.customer
        if state == 'collecting_order' and self.response_kind == 'manual_load':
            customer['loading_confirmation'] = text.strip()
            customer['collection_method'] = 'human_confirmed'
            self.manual_loaded = True
            if not self.procedure.collection_finished(list(customer['order'])):
                return self._hospitality_fail('Could not record the manually loaded order.')
            self._note('Restaurant Assisted: barman confirmed all ordered items on the tray.')
            self._ask("Thank you. I'll bring your order to the table now.", 'tray_departure')
        elif state == 'delivering_order' and self.response_kind == 'manual_unload':
            customer['delivery_confirmation'] = text.strip()
            customer['delivery_method'] = 'human_confirmed_on_table'
            if not self.procedure.delivery_finished(list(customer['collected'])):
                return self._hospitality_fail('Could not record the customer handover.')
            self.manual_loaded = False
            self._note('Restaurant Assisted: customer confirmed all items removed and placed on the table.')
            self._announce_bar_reset()
        else:
            return False
        return True

    def _register_customer(self):
        customer = self.procedure.customer
        # Register the actual approached track, never the nearest bystander.
        track = customer.get('track_id')
        if track is None and customer['id'].startswith('track:'):
            track = int(customer['id'].split(':', 1)[1])
        if type(track) is not int or track <= 0:
            return self._hospitality_fail('The customer track cannot be targeted for registration.')
        customer.pop('evidence_id', None)
        self.registration_started_stamp = (self.evidence_clock or time.time)()
        self.registration_pending = True
        self.photo_wait_started = None
        if not self.vision.send_register_request(
                customer['name'], track_id=track, announce=False,
                on_finished=trial_callback(self, self._customer_registered)):
            self.registration_pending = False
            self._hospitality_fail('Customer registration is unavailable. Please try the task again.')

    def _customer_registered(self, success, person_id):
        self.registration_pending = False
        if not self.active:
            return
        if self.cancel_requested:
            self.procedure.cancellation_finished(True)
            self._finish('cancelled')
            return
        if self.procedure.state != 'registering_customer':
            return
        if success is not True:
            self._ask("I couldn't register you. Please look at me while I try again.",
                      'customer_registration')
            return
        self.procedure.customer['person_id'] = (person_id if type(person_id) is int and person_id >= 0 else None)
        self.procedure.state = 'awaiting_customer_photo'
        self.photo_wait_started = self.procedure.clock()
        self._note('Restaurant: registered customer ' + self.procedure.customer['name'])
        # update() waits for locally persisted and associated photo evidence.

    def evidence_received(self, request):
        customer = self.procedure.customer
        if (not self.active or self.cancel_requested or customer is None
                or self.procedure.state not in ('registering_customer', 'awaiting_customer_photo')
                or self.registration_started_stamp is None
                or getattr(request, 'kind', '') != 'person'
                or getattr(request, 'annotated', False) is not True):
            return False
        image = getattr(request, 'image', None)
        stamp = getattr(getattr(image, 'header', None), 'stamp', None)
        try:
            captured = float(stamp.sec) + float(stamp.nanosec) / 1e9
        except (AttributeError, TypeError, ValueError):
            return False
        now = (self.evidence_clock or time.time)()
        if not math.isfinite(captured) or not self.registration_started_stamp <= captured <= now + 0.5:
            return False
        names, classes, ids = (getattr(request, key, []) for key in ('names', 'classes', 'ids'))
        if not len(names) == len(classes) == len(ids) or len(ids) > 30:
            return False
        expected_name = name_key(customer.get('name'))
        matches = sum(bool(expected_name) and name_key(name) == expected_name and cls == 'person'
                      for name, cls in zip(names, classes))
        match = matches == 1
        identifier = getattr(request, 'evidence_id', '')
        if not match or not identifier:
            return False
        customer['evidence_id'] = identifier
        return True

    def _note(self, message):
        if self.on_perception is not None:
            self.on_perception(message)

    def _hospitality_fail(self, reason):
        self.procedure.emergency_stop(reason)
        self._finish('failed')
        return False

    def _handover_question(self):
        if self.procedure.state == 'collecting_order':
            return 'Are all the ordered items securely on my tray?'
        return 'Have you taken all your items and placed them on your table?'

    def _start_manual_collection(self):
        if not self.assisted or not self.procedure.collection_started():
            return False
        self._ask('Please place ' + order_summary(self.procedure.customer['order']) +
                  ' securely on my tray. ' + self._handover_question() +
                  ' You can say: Yes, Rosie.', 'manual_load')
        return True

    def _manual_customer_return(self):
        if not self.active or self.cancel_requested or not self.manual_loaded:
            return False
        if not self.procedure.customer_navigation_started():
            return False
        table = self.procedure.customer['table_location']
        if not table or self.navigation is None or not self.navigation.send_request(
                table, on_finished=trial_callback(self, self._customer_return_finished)):
            if self.active and self.procedure.state == 'returning_to_customer':
                self._hospitality_fail('Could not return to the customer. Please inspect the loaded tray.')
            return False
        return True

    def _manual_customer_arrived(self, success):
        if not self.active:
            return
        if self.cancel_requested:
            self.procedure.cancellation_finished(True)
            self._finish('cancelled')
            return
        if self.procedure.state != 'returning_to_customer':
            return
        if not self.procedure.customer_navigation_finished(success is True):
            self._finish('failed')
            return
        self.procedure.delivery_started()
        self._ask('Here is your order. Please take all your items from my tray and place them on your table. '
                  + self._handover_question() + ' You can say: Yes, Rosie.', 'manual_unload')

    def _announce_bar_reset(self):
        if self.procedure.state != 'ready_to_return_bar':
            return self._hospitality_fail('The return-to-bar stage is not ready.')
        self._ask("Thank you. Enjoy your order. I'll return to the bar now.", 'bar_reset')
        return True

    def _return_to_bar_after_delivery(self):
        if not self.procedure.bar_reset_started():
            return False
        if self.navigation is None or not self.navigation.send_request(
                self.procedure.bar_location, on_finished=trial_callback(self, self._bar_reset_finished)):
            if self.active and self.procedure.state == 'returning_to_bar_after_delivery':
                self._hospitality_fail('Could not request the return to the bar.')
            return False
        return True

    def _bar_reset_finished(self, success):
        if not self.active:
            return
        if self.cancel_requested:
            self.procedure.cancellation_finished(True)
            self._finish('cancelled')
            return
        if not self.procedure.bar_reset_finished(success is True):
            self._finish('failed')
            return
        self._note('Restaurant: returned to the bar after the delivery.')
        if self.procedure.state == 'completed':
            title = 'Restaurant Assisted' if self.assisted else 'Restaurant'
            self._ask(f'Both orders have been delivered. I am back at the bar. {title} is complete.',
                      'service_complete')
        else:
            self._ask("I'm ready for the next customer.", 'next_customer')

    def _cancel_assisted(self):
        self.cancel_requested = True
        self._clear_dialogue()
        self.procedure.request_cancel()
        if self.navigation is not None and self.navigation.is_active():
            self.procedure.state = 'cancelling'
            self.navigation.cancel_current()
        elif self.vision.is_active():
            self.procedure.state = 'cancelling'
            if self.registration_pending:
                self.vision.cancel_register()
            else:
                self.vision.cancel_approach()
        else:
            for registrar in (self.bar_registrar, self.table_registrar):
                if registrar is not None:
                    registrar.clear()
            self.procedure.state = 'cancelled'
            self._finish('cancelled')
        return True

    def _hospitality_update(self):
        state = self.procedure.state
        if self.order_repeat_pending and state not in self.procedure.TERMINAL_STATES:
            if self.procedure.clock() - self.order_repeat_started >= 50:
                self.order_repeat_pending = ''
                self.procedure.emergency_stop("The order repetition did not finish.")
                return False  # The executor cancels any in-flight Action before closing.
            return True
        if state == 'awaiting_customer_photo':
            if self.procedure.customer.get('evidence_id'):
                self.procedure.state = 'ready_to_listen'
                self._start_order_dialogue('Thank you. What would you like to order?')
            elif self.procedure.clock() - self.photo_wait_started >= 30:
                self._hospitality_fail("I couldn't save your customer photo. Please check the vision service.")
            return True
        if state == 'completed' and self.expected_speech and self.response_kind == 'service_complete':
            if self.procedure.clock() - self.speech_requested_at >= 50:
                self._note('Restaurant: final announcement did not finish; deliveries and return were confirmed.')
                self._finish('completed')
            return True
        if state in ('asking_customer_name', 'collecting_order', 'delivering_order') and self.awaiting_response:
            if self.procedure.clock() - self.response_started_at >= self.response_timeout:
                prompt = ("Sorry, could you tell me your name again?" if state == 'asking_customer_name'
                          else self._handover_question() + ' Please answer yes or no.')
                self._ask(prompt, self.response_kind)
            return True
        return False
