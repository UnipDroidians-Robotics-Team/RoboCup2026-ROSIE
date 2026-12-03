"""Recognition-only execution and actual PDF export, with no hardware or arm."""
import io
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock
from pathlib import Path
from rosie_interaction.object_catalog import ObjectCatalog, CatalogObjects

import pytest
from PIL import Image

from rosie_interaction.object_recognition_executor import ObjectRecognitionExecutor
from rosie_interaction.procedure_activation import parse_procedure_command
from rosie_interaction.vision_objects import VisionObjects
from test_interaction_object_execution_stage2 import FakeNavigation
from test_interaction_automatic_reports import node, recorder, pdf_text


def observations(count=2, confidence=.9):
    return {'count': count, 'frame_id': 'camera', 'width': 640, 'height': 480,
            'objects': [dict(object_id=f'vision:{i}', name='cup', category='Tableware',
                             track_id=i+1, class_name='cup', confidence=confidence,
                             bbox=dict(x1=10+i*20, y1=10, x2=25+i*20, y2=40))
                        for i in range(count)]}


def evidence(count=2, identifier='photo', **kwargs):
    buffer = io.BytesIO()
    Image.new('RGB', (640, 480), 'white').save(buffer, format='JPEG')
    data = dict(kind='object', annotated=True, evidence_id=identifier,
                label='SYNTHETIC TEST: recognized objects', names=['cup']*count,
                classes=['cup']*count, ids=[f'vision:{i}' for i in range(count)],
                image=NS(data=buffer.getvalue(), format='jpeg'))
    data.update(kwargs)
    return NS(**data)


class Vision:
    def __init__(self):
        self.calls = []
        self.active = False

    def send_count_object_request(self, query, on_finished):
        self.calls.append(query)
        self.done = on_finished
        self.active = True
        return True

    def finish(self, success=True, count=2):
        self.active = False
        self.done(success, count)


class FakeSearch:
    def __init__(self, navigation):
        self.active = False
        self.nav = navigation

    def start(self, on_finished):
        self.active = self.nav.busy = True
        def finish(success):
            self.active = False
            on_finished(success)
        self.nav.callback = finish
        return True

    def update(self):
        pass

    def cancel(self, reason='cancelled'):
        self.nav.cancel_current()
        return True


def load_catalog():
    return ObjectCatalog.load(Path(__file__).parents[1] / 'config/object_recognition_catalog.yaml')


class Run:
    def __init__(self, count=2):
        self.now = 100.
        self.nav, self.vision = FakeNavigation(), Vision()
        self.objects = VisionObjects(clock=lambda: self.now)
        self.say, self.finished, self.note = Mock(), Mock(), Mock()
        self.e = ObjectRecognitionExecutor(self.nav, self.say, self.finished,
                                           vision=self.vision, objects=self.objects,
                                           clock=lambda: self.now, on_perception=self.note,
                                           search=FakeSearch(self.nav), catalog=load_catalog())
        self.count = count
        assert self.e.start()
        self.e.speech_finished(self.e.start_notice)
        self.e.update()

    def arrival(self):
        self.nav.finish(True)
        self.e.update()
        self.e.speech_finished(self.say.call_args.args[0])
        self.objects.receive(json.dumps(observations(self.count)))
        self.e.update()

    def scanned(self):
        self.arrival()
        self.vision.finish(count=self.count)
        assert self.e.evidence_received(evidence(self.count))
        self.e.update()


@pytest.mark.parametrize('count', [1, 5, 10])
def test_all_objects_are_spoken_sequentially_after_evidence_without_arm(count):
    r = Run(count); r.scanned()
    assert r.e.manipulation is None
    assert not r.e.authorize_transfer() and not r.e._start_transfer()
    for i in range(count):
        line = r.say.call_args.args[0]
        assert line == f'Object {i+1}. Name: cup. Class: Tableware.'
        before = r.say.call_count
        r.e.update(); r.e.update()
        assert r.say.call_count == before
        assert not r.e.speech_finished('Unrelated speech.')
        assert r.e.speech_finished(line)
        assert not r.e.speech_finished(line)
        r.e.update()
    assert r.say.call_args.args[0] == f'Object recognition is complete. I identified {count} objects. No objects were moved.'
    r.finished.assert_not_called()
    r.e.speech_finished(r.say.call_args.args[0])
    r.finished.assert_called_once_with('completed')
    assert r.e.procedure.recognition_only
    assert r.e.procedure.delivered == r.e.procedure.expected_deliveries == 0
    assert len(r.e.procedure.announced_objects) == count
    assert r.vision.calls == ['cup']


@pytest.mark.parametrize('bad', [dict(annotated=False), dict(ids=['other', 'vision:1']),
    dict(names=['wrong', 'cup']), dict(classes=['fork', 'cup']), dict(kind='person')])
def test_wrong_or_unannotated_photo_cannot_authorize_announcements(bad):
    r = Run(); r.arrival(); r.vision.finish()
    assert not r.e.evidence_received(evidence(**bad))
    r.e.update()
    assert r.e.procedure.state == 'scanning'
    assert r.say.call_count == 1


def test_partial_evidence_waits_for_every_object_and_retransmission_does_not_duplicate():
    r = Run(); r.arrival(); r.vision.finish()
    assert r.e.evidence_received(evidence(1))
    assert not r.e.evidence_received(evidence(1))
    r.e.update(); assert r.e.procedure.state == 'scanning'
    assert r.e.evidence_received(evidence(1, identifier='second', ids=['vision:1']))
    r.e.update(); assert r.e.procedure.state == 'announcing_objects'


def test_unlinked_image_does_not_finish_scan():
    r = Run(); r.arrival(); r.vision.finish()
    assert r.e.evidence_received(evidence())
    r.e.reject_evidence('photo')
    r.e.update()
    assert r.e.procedure.state == 'scanning'
    r.finished.assert_not_called()


def test_arrival_announcement_must_finish_before_counting_or_speaking_labels():
    r = Run(); r.nav.finish(True); r.e.update()
    r.objects.receive(json.dumps(observations()))
    r.e.update()
    assert r.vision.calls == []
    r.now += 51; r.e.update()
    r.finished.assert_called_once_with('failed')
    assert not r.e.active


def test_navigation_failure_never_starts_scan():
    r = Run(); r.nav.finish(False)
    r.finished.assert_called_once_with('failed')
    assert r.vision.calls == []


@pytest.mark.parametrize('phase', ['navigation', 'capture', 'announcements'])
def test_stop_does_not_produce_more_announcements_or_transfers(phase):
    r = Run()
    if phase == 'capture':
        r.arrival()
    elif phase == 'announcements':
        r.scanned()
    assert r.e.request_cancel()
    if phase in ('navigation', 'capture'):
        r.finished.assert_not_called()
        if phase == 'navigation':
            r.nav.finish(False)
        else:
            r.vision.finish()
    r.finished.assert_called_once_with('cancelled')
    before = r.say.call_count
    r.e.speech_finished('Late speech.'); r.e.update()
    assert r.say.call_count == before
    assert not r.e.authorize_transfer()


def test_deadline_preserves_saved_evidence_and_waits_for_capture_result():
    r = Run(); r.arrival()
    assert r.e.evidence_received(evidence(1))
    r.now += 301; r.e.update()
    r.finished.assert_not_called()
    r.vision.finish()
    r.finished.assert_called_once_with('failed')
    assert 'photo' in r.e.scan_evidence
    assert r.e.procedure.delivered == 0


def test_stale_scene_cannot_start_capture():
    r = Run(); r.nav.finish(True); r.e.update(); r.e.speech_finished(r.say.call_args.args[0])
    r.objects.receive(json.dumps(observations()))
    r.now += 3; r.e.update()
    assert not r.vision.calls


def test_original_and_recognition_only_voice_routes_remain_distinct():
    assert parse_procedure_command('Rosie, start objects') == ('start', 'object_manipulation')
    assert parse_procedure_command('Rosie, start object recognition') == ('start', 'object_recognition')
    assert parse_procedure_command('Rosie, stop object recognition') == ('stop', 'object_recognition')
    assert parse_procedure_command('Rosie, start object recognition and manipulation') == ('start', 'object_manipulation')


def prepare_node(n, monkeypatch):
    nav, vision, objects = FakeNavigation(), Vision(), VisionObjects()
    e = n.object_recognition_executor
    e.navigation, e.vision, e.objects = nav, vision, objects
    n.task_controller.navigation, n.task_controller.vision = nav, NS(is_active=lambda: vision.active,
                                                                    cancel_current=lambda: False)
    n.vision_requester.count_pending = False
    e.search = FakeSearch(nav)
    e.catalog = load_catalog()
    e.objects = CatalogObjects(objects, e.catalog)
    assert n.start_procedure('object_recognition')[0]
    n._speech_finished(NS(data=e.start_notice))
    e.update()
    nav.finish(True); e.update()
    n._speech_finished(NS(data=e.expected_speech))
    objects.receive(json.dumps(observations()))
    e.update(); vision.finish()
    return e


def test_real_pdf_keeps_scoped_images_and_never_claims_manipulation(node, recorder, tmp_path, monkeypatch):
    e = prepare_node(node, monkeypatch)
    response = node.submit_evidence(evidence(), NS())
    assert response.success, response.message
    e.update()
    while e.active:
        assert e.expected_speech
        node._speech_finished(NS(data=e.expected_speech))
        e.update()
    assert node.procedures.active is None
    pdfs = list(tmp_path.rglob('*.pdf'))
    assert len(pdfs) == 1 and 'ObjectRecognitionOnly' in pdfs[0].name
    text = ' '.join(pdf_text(pdfs[0]).split())
    assert 'RECOGNITION ONLY' in text
    assert 'No grasping, transport, placement or human handover was requested.' in text
    assert 'Accepted by object_recognition' in text
    assert 'cup' in text and 'Tableware' in text and 'vision:0' in text
    assert 'REQUIRED VISUAL EVIDENCE MISSING' not in text
    node.manipulation_requester.send_pick_and_place_many_request.assert_not_called()
    assert not node.authorize_object_transfer_service(None, NS()).success


@pytest.mark.parametrize('throws', [False, True])
def test_pdf_link_failure_does_not_authorize_announcements(node, recorder, monkeypatch, throws):
    e = prepare_node(node, monkeypatch)
    def fail(*args):
        if throws:
            raise OSError('link failed')
        return False
    monkeypatch.setattr(recorder, 'associate_evidence', fail)
    node.submit_evidence(evidence(), NS())
    e.update()
    assert e.procedure.state == 'scanning'
    assert e.expected_speech == ''
    assert e.scan_evidence == {}


def test_fast_arrival_waits_for_start_notice_instead_of_queuing_speech():
    r = Run(); r.e.start_notice_finished = False
    r.nav.finish(True); r.e.update()
    r.say.assert_not_called()
    assert not r.vision.calls
    assert r.e.speech_finished(r.e.start_notice)
    r.e.update()
    assert r.say.call_count == 1
    assert r.e.expected_speech.startswith("I've reached")


def test_missing_start_notice_completion_does_not_start_capture():
    r = Run(); r.e.start_notice_finished = False
    r.nav.finish(True); r.now += 51; r.e.update()
    r.finished.assert_called_once_with('failed')
    assert not r.vision.calls
