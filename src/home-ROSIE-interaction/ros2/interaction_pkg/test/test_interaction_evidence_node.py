"""Check that Interaction exposes the remote evidence Service when installed."""

import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image as PILImage

from rosie_interaction.reporting import ReportRecorder


class FakeNode:
    def __init__(self, name):
        self.services = {}

    def create_publisher(self, *args):
        return Mock()

    def create_subscription(self, *args):
        return Mock()

    def create_service(self, service_type, name, callback):
        self.services[name] = callback
        return Mock()

    def get_logger(self):
        return Mock()


class TestEvidenceNode(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.recorder = ReportRecorder(self.tmp.name, session_id='ros_service_test')
        self.addCleanup(self.recorder.close)

        rclpy = ModuleType('rclpy')
        node_mod = ModuleType('rclpy.node')
        node_mod.Node = FakeNode
        msgs = ModuleType('std_msgs.msg')
        msgs.String = type('String', (), {'data': ''})
        service_pkg = ModuleType('std_srvs.srv')
        service_pkg.Trigger = SimpleNamespace
        iface_pkg = ModuleType('rosie_evidence_interfaces')
        iface_service = ModuleType('rosie_evidence_interfaces.srv')
        iface_service.SubmitEvidence = type('SubmitEvidence', (), {})
        fake_modules = {
            'rclpy': rclpy, 'rclpy.node': node_mod,
            'std_msgs': ModuleType('std_msgs'), 'std_msgs.msg': msgs,
            'std_srvs': ModuleType('std_srvs'), 'std_srvs.srv': service_pkg,
            'rosie_evidence_interfaces': iface_pkg,
            'rosie_evidence_interfaces.srv': iface_service,
        }
        for package, name in (('navigation_request', 'NavigationRequester'),
                              ('vision_request', 'VisionRequester'),
                              ('manipulation_request', 'ManipulationRequester')):
            mod = ModuleType('rosie_interaction.' + package)
            setattr(mod, name, Mock(return_value=Mock(is_active=lambda: False)))
            fake_modules['rosie_interaction.' + package] = mod
        pipeline = ModuleType('rosie_interaction.interaction_pipeline')
        pipeline.processar_texto = Mock(return_value=None)
        fake_modules['rosie_interaction.interaction_pipeline'] = pipeline
        reporting = ModuleType('rosie_interaction.reporting')
        reporting.ReportRecorder = Mock(return_value=self.recorder)
        fake_modules['rosie_interaction.reporting'] = reporting

        modules = patch.dict(sys.modules, fake_modules)
        modules.start()
        self.addCleanup(modules.stop)

        path = Path(__file__).resolve().parents[1] / 'rosie_interaction' / 'interaction_node.py'
        spec = importlib.util.spec_from_file_location('rosie_interaction.evidence_node_test', path)
        node_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(node_module)
        self.node = node_module.InteractionNode()

    def test_evidence_service_registered(self):
        self.assertIn('/rosie/interaction/submit_evidence', self.node.services)

    def test_evidence_service_saves_bytes_and_returns_success(self):
        stream = io.BytesIO()
        PILImage.new('RGB', (32, 32)).save(stream, format='JPEG')
        request = SimpleNamespace(
            evidence_id='cam_123', kind='object', label='Bottle on table',
            annotated=True, names=['Bottle'], classes=['Beverage'], ids=['7'],
            image=SimpleNamespace(format='jpeg', data=stream.getvalue())
        )
        callback = self.node.services['/rosie/interaction/submit_evidence']
        response = callback(request, SimpleNamespace())
        self.assertTrue(response.success, response.message)
        self.assertEqual(len(self.recorder.evidence('object')), 1)

    def test_valid_person_image_informs_active_procedure_after_storage(self):
        stream = io.BytesIO()
        PILImage.new('RGB', (32, 32)).save(stream, format='JPEG')
        self.node.procedures.active = 'personal_recognition'
        self.node.personal_recognition_executor.evidence_received = Mock()
        request = SimpleNamespace(
            evidence_id='personal_recognition_01', kind='person',
            label='Personal Recognition: crowd', annotated=True,
            names=['Alice'], classes=['person'], ids=['7'],
            image=SimpleNamespace(format='jpeg', data=stream.getvalue())
        )
        callback = self.node.services['/rosie/interaction/submit_evidence']
        response = callback(request, SimpleNamespace())
        self.assertTrue(response.success)
        self.assertEqual(len(self.recorder.evidence('person')), 1)
        self.node.personal_recognition_executor.evidence_received.assert_called_once_with(request)

    def test_rejected_photo_never_notifies_active_procedure(self):
        self.node.procedures.active = 'personal_recognition'
        self.node.personal_recognition_executor.evidence_received = Mock()
        request = SimpleNamespace(
            evidence_id='bad_personal_photo', kind='person',
            label='Personal Recognition: crowd', annotated=True,
            names=['Alice'], classes=['person'], ids=['7'],
            image=SimpleNamespace(format='jpeg', data=b'not a jpeg')
        )
        callback = self.node.services['/rosie/interaction/submit_evidence']
        response = callback(request, SimpleNamespace())
        self.assertFalse(response.success)
        self.node.personal_recognition_executor.evidence_received.assert_not_called()

    def test_person_photo_does_not_advance_unrelated_procedure(self):
        stream = io.BytesIO()
        PILImage.new('RGB', (32, 32)).save(stream, format='JPEG')
        self.node.procedures.active = 'restaurant'
        self.node.personal_recognition_executor.evidence_received = Mock()
        request = SimpleNamespace(
            evidence_id='restaurant_photo', kind='person',
            label='Personal Recognition: crowd', annotated=True,
            names=['Alice'], classes=['person'], ids=['7'],
            image=SimpleNamespace(format='jpeg', data=stream.getvalue())
        )
        callback = self.node.services['/rosie/interaction/submit_evidence']
        response = callback(request, SimpleNamespace())
        self.assertTrue(response.success)
        self.node.personal_recognition_executor.evidence_received.assert_not_called()

    def test_evidence_service_rejects_bad_jpeg(self):
        request = SimpleNamespace(
            evidence_id='bad_123', kind='person', label='Visitor',
            annotated=True, names=[], classes=[], ids=[],
            image=SimpleNamespace(format='jpeg', data=b'broken')
        )
        callback = self.node.services['/rosie/interaction/submit_evidence']
        response = callback(request, SimpleNamespace())
        self.assertFalse(response.success)
        self.assertFalse(self.recorder.evidence('person'))


    def test_photo_only_associates_if_executor_accepts_it(self):
        stream = io.BytesIO()
        PILImage.new('RGB', (32, 32), 'white').save(stream, format='JPEG')
        self.node.procedures.active = 'personal_recognition'
        self.node._evidence_run_procedure = 'personal_recognition'
        self.node._evidence_run_id = 'proof_run_abc'
        self.node.personal_recognition_executor.evidence_received = Mock(return_value=False)
        request = SimpleNamespace(
            evidence_id='unaccepted_person_photo', kind='person',
            label='Personal Recognition: crowd', annotated=True,
            names=['Alice'], classes=['person'], ids=['7'],
            image=SimpleNamespace(format='jpeg', data=stream.getvalue()))
        callback = self.node.services['/rosie/interaction/submit_evidence']
        response = callback(request, SimpleNamespace())
        self.assertTrue(response.success)
        self.assertEqual(self.recorder.evidence_details('person')[0][3:], ('', ''))

    def test_valid_accepted_photo_links_to_active_trial(self):
        stream = io.BytesIO()
        PILImage.new('RGB', (32, 32), 'white').save(stream, format='JPEG')
        self.node.procedures.active = 'object_manipulation'
        self.node._evidence_run_procedure = 'object_manipulation'
        self.node._evidence_run_id = 'obj_run_123'
        self.node.object_manipulation_executor.evidence_received = Mock(return_value=True)
        request = SimpleNamespace(
            evidence_id='accepted_obj', kind='object',
            label='Object Recognition: collection', annotated=True,
            names=['Bottle'], classes=['bottle'], ids=['42'],
            image=SimpleNamespace(format='jpeg', data=stream.getvalue()))
        response = self.node.services['/rosie/interaction/submit_evidence'](
            request, SimpleNamespace())
        self.assertTrue(response.success)
        self.node.object_manipulation_executor.evidence_received.assert_called_once_with(request)
        self.assertEqual(self.recorder.evidence_details('object')[0][3:],
                         ('object_manipulation', 'obj_run_123'))

    @unittest.skipUnless(importlib.util.find_spec('reportlab') and
                         importlib.util.find_spec('pypdf'),
                         'ReportLab and pypdf required for PDF text assertion')
    def test_completion_inside_evidence_callback_refreshes_pdf_after_link(self):
        from pypdf import PdfReader
        stream = io.BytesIO()
        PILImage.new('RGB', (32, 32), 'white').save(stream, format='JPEG')
        self.node.procedures.active = 'personal_recognition'
        self.node._evidence_run_procedure = 'personal_recognition'
        self.node._evidence_run_id = 'completed_run'
        executor = self.node.personal_recognition_executor
        executor.active = True

        def complete_inside_receipt(request):
            executor.active = False
            self.node._personal_recognition_finished('completed')
            return True

        executor.evidence_received = Mock(side_effect=complete_inside_receipt)
        request = SimpleNamespace(
            evidence_id='last_frame', kind='person',
            label='Personal Recognition: crowd', annotated=True,
            names=['Alice'], classes=['person'], ids=['7'],
            image=SimpleNamespace(format='jpeg', data=stream.getvalue()))
        response = self.node.services['/rosie/interaction/submit_evidence'](
            request, SimpleNamespace())
        self.assertTrue(response.success)
        pdf = next(Path(self.tmp.name).glob('*_PersonalRecognition_*.pdf'))
        output = '\n'.join(page.extract_text() for page in PdfReader(str(pdf)).pages)
        self.assertIn('Accepted by personal_recognition', ' '.join(output.split()))
        self.assertIn('completed_run', output)

    def test_unrelated_person_photo_never_associated_to_object_trial(self):
        stream = io.BytesIO()
        PILImage.new('RGB', (32, 32), 'white').save(stream, format='JPEG')
        self.node.procedures.active = 'object_manipulation'
        self.node._evidence_run_procedure = 'object_manipulation'
        self.node._evidence_run_id = 'obj_run_123'
        self.node.object_manipulation_executor.evidence_received = Mock(return_value=True)
        request = SimpleNamespace(
            evidence_id='wrong_kind', kind='person',
            label='Personal Recognition: unrelated', annotated=True,
            names=['Alice'], classes=['person'], ids=['7'],
            image=SimpleNamespace(format='jpeg', data=stream.getvalue()))
        response = self.node.services['/rosie/interaction/submit_evidence'](
            request, SimpleNamespace())
        self.assertTrue(response.success)
        self.node.object_manipulation_executor.evidence_received.assert_not_called()
        self.assertEqual(self.recorder.evidence_details('person')[0][3:], ('', ''))


if __name__ == '__main__':
    unittest.main()
