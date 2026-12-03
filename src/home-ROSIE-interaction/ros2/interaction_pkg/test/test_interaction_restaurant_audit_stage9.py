"""Restaurant audit: only already-confirmed FSM results, no fabricated evidence."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Box

from rosie_interaction.reporting import ReportRecorder
from rosie_interaction.restaurant_reporting import restaurant_snapshot


HAS_REPORTLAB = importlib.util.find_spec('reportlab') is not None
HAS_PYPDF = importlib.util.find_spec('pypdf') is not None


def completed_procedure():
    return Box(
        state='completed', bar_location='bar', failure_reason='', delivered_count=3,
        customers=[
            dict(id='track:7', reached=True, table_location='restaurant_table_1',
                 status='served', order=['bottle', 'bottle'],
                 collected=['bottle', 'bottle'], delivered=['bottle', 'bottle']),
            dict(id='track:12', reached=True, table_location='restaurant_table_2',
                 status='served', order=['apple'], collected=['apple'],
                 delivered=['apple']),
        ],
    )


class TestRestaurantAuditStage9(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)
        self.recorder = ReportRecorder(self.path, session_id='restaurant_01')
        self.addCleanup(self.recorder.close)

    def test_snapshot_includes_actual_duplicate_units(self):
        data = restaurant_snapshot(completed_procedure(), 'completed')
        self.assertEqual(data['confirmed_delivered_units'], 3)
        self.assertEqual(data['customers'][0]['delivered'], ['bottle', 'bottle'])
        self.assertTrue(data['snapshot_consistent'])

    def test_failure_before_customer_has_no_invented_delivery(self):
        procedure = Box(state='failed', bar_location='bar',
                        failure_reason='Navigation aborted', delivered_count=0,
                        customers=[])
        data = restaurant_snapshot(procedure, 'failed')
        self.assertEqual(data['customers'], [])
        self.assertEqual(data['confirmed_delivered_units'], 0)
        self.assertEqual(data['failure_reason'], 'Navigation aborted')

    def test_cancelled_while_customer_in_progress_does_not_mark_served(self):
        procedure = completed_procedure()
        procedure.state = 'cancelled'
        procedure.customers[1]['status'] = 'detected'
        procedure.customers[1]['delivered'] = []
        procedure.delivered_count = 2
        data = restaurant_snapshot(procedure, 'cancelled')
        self.assertEqual(data['customers'][1]['delivered'], [])
        self.assertEqual(data['customers'][1]['status'], 'detected')
        self.assertTrue(data['snapshot_consistent'])

    def test_result_and_fsm_state_are_not_silently_conflated(self):
        procedure = completed_procedure()
        procedure.state = 'collecting_order'
        data = restaurant_snapshot(procedure, 'failed')
        self.assertEqual(data['terminal_result'], 'failed')
        self.assertEqual(data['fsm_state'], 'collecting_order')

    def test_inconsistent_counts_are_explicitly_flagged(self):
        procedure = completed_procedure()
        procedure.delivered_count = 99
        data = restaurant_snapshot(procedure, 'completed')
        self.assertFalse(data['snapshot_consistent'])
        self.assertEqual(data['confirmed_delivered_units'], 99)

    def test_unconfirmed_item_cannot_be_marked_consistent(self):
        procedure = completed_procedure()
        procedure.customers[0]['collected'] = []
        data = restaurant_snapshot(procedure, 'completed')
        self.assertFalse(data['snapshot_consistent'])

    def test_unknown_result_rejected(self):
        self.assertIsNone(restaurant_snapshot(completed_procedure(), 'succeeded'))
        self.assertIsNone(restaurant_snapshot(None, 'completed'))

    def test_invalid_customers_rejected(self):
        procedure = completed_procedure()
        procedure.customers = [object()]
        self.assertIsNone(restaurant_snapshot(procedure, 'completed'))

    def test_invalid_count_rejected(self):
        procedure = completed_procedure()
        procedure.delivered_count = True
        self.assertIsNone(restaurant_snapshot(procedure, 'completed'))

    def test_summary_persists_as_immutable_snapshot(self):
        procedure = completed_procedure()
        self.assertTrue(self.recorder.record_restaurant_run(procedure, 'completed'))
        procedure.customers[0]['delivered'].clear()
        saved = self.recorder.restaurant_runs()[0][1]
        self.assertEqual(saved['customers'][0]['delivered'], ['bottle', 'bottle'])

    def test_reports_are_separated_by_session_id(self):
        self.recorder.record_restaurant_run(completed_procedure(), 'completed')
        another = ReportRecorder(self.path, session_id='restaurant_02')
        try:
            self.assertEqual(another.restaurant_runs(), [])
        finally:
            another.close()

    def test_multiple_restaurant_runs_stored_without_overwrite(self):
        procedure = completed_procedure()
        self.recorder.record_restaurant_run(procedure, 'completed')
        procedure.state = 'failed'
        self.recorder.record_restaurant_run(procedure, 'failed')
        runs = self.recorder.restaurant_runs()
        self.assertEqual([r[1]['terminal_result'] for r in runs],
                         ['completed', 'failed'])

    def test_no_restaurant_report_without_real_run(self):
        self.assertEqual(self.recorder.restaurant_runs(), [])
        if HAS_REPORTLAB:
            paths = self.recorder.export_reports()
            self.assertEqual(len(paths), 0)
            self.assertFalse(any('_Restaurant_' in p.name for p in paths))

    @unittest.skipUnless(HAS_REPORTLAB, 'ReportLab required')
    def test_report_created_after_recorded_run(self):
        self.recorder.record_restaurant_run(completed_procedure(), 'completed')
        paths = self.recorder.export_reports()
        restaurant = [p for p in paths if '_Restaurant_' in p.name]
        self.assertEqual(len(restaurant), 1)
        self.assertGreater(restaurant[0].stat().st_size, 500)

    @unittest.skipUnless(HAS_REPORTLAB and HAS_PYPDF, 'ReportLab+pypdf required')
    def test_pdf_text_lists_deliveries_and_customers(self):
        from pypdf import PdfReader
        self.recorder.record_restaurant_run(completed_procedure(), 'completed')
        target = next(p for p in self.recorder.export_reports() if '_Restaurant_' in p.name)
        content = '\n'.join(p.extract_text() for p in PdfReader(target).pages)
        self.assertIn('restaurant_table_1', content)
        self.assertIn('track:12', content)
        self.assertIn('Delivered on table (FSM): bottle, bottle', content)
        self.assertIn('FSM registered deliveries: 3', content)

    @unittest.skipUnless(HAS_REPORTLAB and HAS_PYPDF, 'ReportLab+pypdf required')
    def test_pdf_does_not_claim_delivery_when_no_items_confirmed(self):
        from pypdf import PdfReader
        procedure = Box(state='failed', bar_location='bar', failure_reason='Cancelled',
                        delivered_count=0, customers=[dict(
                            id='track:1', reached=True, status='detected',
                            order=['bottle'], collected=[], delivered=[],
                            table_location='restaurant_table_1')])
        self.recorder.record_restaurant_run(procedure, 'failed')
        target = next(p for p in self.recorder.export_reports() if '_Restaurant_' in p.name)
        content = '\n'.join(p.extract_text() for p in PdfReader(target).pages)
        self.assertIn('Delivered on table (FSM): none confirmed', content)
        self.assertIn('failure reason: Cancelled', content)

    @unittest.skipUnless(HAS_REPORTLAB, 'ReportLab required')
    def test_customer_input_is_escaped_in_pdf(self):
        procedure = completed_procedure()
        procedure.customers[0]['id'] = '<b>unknown & unsafe</b>'
        self.recorder.record_restaurant_run(procedure, 'completed')
        paths = self.recorder.export_reports()
        self.assertTrue(any('_Restaurant_' in p.name for p in paths))


if __name__ == '__main__':
    unittest.main()
