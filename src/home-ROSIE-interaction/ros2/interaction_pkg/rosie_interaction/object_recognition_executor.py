"""Recognition-only alternative: approach, annotated evidence and spoken labels.

No manipulation requester, human handover or transfer authorization exists in
this executor. Completion refers only to recognition, never to the full test.
"""
from .object_manipulation_executor import ObjectManipulationExecutor
from .object_catalog import CatalogObjects
from .trial_callbacks import trial_callback


class ObjectRecognitionExecutor(ObjectManipulationExecutor):
    def __init__(self, navigation, say, on_finished, on_perception=None,
                 clock=None, vision=None, objects=None, search=None, catalog=None):
        super().__init__(navigation, say, on_finished, on_perception=on_perception,
                         clock=clock, vision=vision, objects=objects)
        self.search, self.catalog = search, catalog
        if catalog is not None and objects is not None:
            self.objects = CatalogObjects(objects, catalog)
        self.search_started = False
        self.expected_speech = ''
        self.speech_started = None
        self.announcements = []
        self.announcement_index = 0
        self.start_notice = "Sure, I'm starting the Object Recognition Only task."
        self.start_notice_finished = False

    def start(self):
        if self.active or self.search is None or self.catalog is None or self.search.active:
            return False
        self.expected_speech = ''
        self.speech_started = None
        self.announcements = []
        self.announcement_index = 0
        self.start_notice_finished = False
        self.notice_requested_at = self.procedure.clock()
        self.search_started = False
        self.procedure.reset()
        if not self.procedure.start() or not self.procedure.approach_started():
            return False
        self.active = True
        self._trial_generation += 1
        self.cancel_requested = self.timeout_cancel_requested = False
        self.procedure.recognition_only = True
        self.procedure.expected_deliveries = 0
        self.procedure.announced_objects = []
        self.procedure.collection_location = 'Camera/depth search (no saved waypoint)'
        self.procedure.catalog_status = self.catalog.status
        self.procedure.catalog_source = self.catalog.source
        return True

    def _approach_finished(self, success):
        if not self.active:
            return
        if self.cancel_requested or self.procedure.state == 'failed' or success is not True:
            super()._approach_finished(success)
            return
        if not self.procedure.approach_finished(True):
            self._finish('failed')

    def _begin_scan(self):
        if not self.procedure.scan_started():
            return
        self.scan_objects = {}
        self.scan_classes = []
        self.scan_evidence = {}
        self.scan_pending = False
        self.scan_requested_classes = set()
        self.scan_frame = self.objects.frame_number if self.objects is not None else None
        self._speak("I've reached the collection area. I'm checking the objects.")

    def _update_scan(self):
        # Do not let an immediate Vision response queue speech over the arrival line.
        if self.expected_speech:
            return
        super()._update_scan()

    def _scan_ready(self, count):
        self.procedure.expected_deliveries = 0
        for identifier, obj in self.procedure.objects.items():
            entry = self.catalog.lookup(obj['class'])
            if entry is None:
                self.procedure.emergency_stop('An object is not in the permitted catalogue.')
                self._finish('failed')
                return
            obj['category'], obj['catalog_name'] = entry['category'], entry['name']
        self.procedure.state = 'announcing_objects'
        self.announcements = []
        for index, (identifier, obj) in enumerate(self.procedure.objects.items(), 1):
            text = f"Object {index}. Name: {obj['catalog_name']}. Class: {obj['category']}."
            self.announcements.append((identifier, text))
        if self.on_perception:
            self.on_perception(f'Object recognition only: {count} objects with annotated evidence; no transfers requested.')
        # update() starts announcements after evidence has been linked to the report.

    def evidence_received(self, request):
        # Only the live scene path can match each image to a requested object/class.
        if self.objects is None or self.vision is None:
            return False
        return super().evidence_received(request)

    def reject_evidence(self, evidence_id):
        self.scan_evidence.pop(evidence_id, None)

    def authorize_transfer(self):
        return False

    def _start_transfer(self):
        return False

    def _speak(self, text):
        self.expected_speech = text
        self.speech_started = self.procedure.clock()
        self.say(text)

    def speech_finished(self, text):
        if self.active and text == self.start_notice and not self.start_notice_finished:
            self.start_notice_finished = True
            return True
        if not self.active or not self.expected_speech or text != self.expected_speech:
            return False
        self.expected_speech = ''
        self.speech_started = None
        if self.procedure.state == 'announcing_objects':
            identifier = self.announcements[self.announcement_index][0]
            self.procedure.announced_objects.append(identifier)
            self.announcement_index += 1
        elif self.procedure.state == 'announcing_completion':
            self.procedure.state = 'completed'
            self._finish('completed')
        return True

    def request_cancel(self):
        if self.search is not None and self.active and self.procedure.state == 'approaching':
            self.cancel_requested = True
            self.procedure.request_cancel()
            if self.search.active:
                self.search.cancel()
            else:
                self.procedure.cancellation_finished(True)
                self._finish('cancelled')
            return True
        return super().request_cancel()

    def update(self):
        if self.search is not None and self.active:
            self.procedure.update()
            if self.search.active:
                if self.procedure.state == 'failed':
                    self.search.cancel('timeout')
                else:
                    self.search.update()
                return
            if self.procedure.state == 'approaching' and not self.search_started:
                if not self.start_notice_finished:
                    if self.procedure.clock() - self.notice_requested_at >= 50:
                        self.procedure.emergency_stop('Object recognition start announcement did not finish.')
                        self._finish('failed')
                    return
                self.search_started = True
                if not self.search.start(trial_callback(self, self._approach_finished)):
                    self.procedure.emergency_stop('Visual object search is unavailable.')
                    self._finish('failed')
                return
        super().update()
        if not self.active or self.cancel_requested:
            return
        if self.procedure.state == 'ready_to_scan':
            if self.start_notice_finished:
                self._begin_scan()
            elif self.procedure.clock() - self.notice_requested_at >= 50:
                self.procedure.emergency_stop('Object recognition start announcement did not finish.')
                self._finish('failed')
            return
        if self.expected_speech:
            if self.procedure.clock() - self.speech_started >= 50:
                self.procedure.emergency_stop('Object recognition speech did not finish.')
                self._finish('failed')
            return
        if self.procedure.state == 'announcing_objects':
            if self.announcement_index < len(self.announcements):
                self._speak(self.announcements[self.announcement_index][1])
            else:
                self.procedure.state = 'announcing_completion'
                count = len(self.procedure.objects)
                self._speak(f'Object recognition is complete. I identified {count} objects. No objects were moved.')

    def _finish(self, status):
        if not self.active:
            return
        self.active = False
        self.expected_speech = ''
        if status == 'failed':
            self.say(self.procedure.failure_reason or 'Object recognition could not continue.')
        self.on_finished(status)
