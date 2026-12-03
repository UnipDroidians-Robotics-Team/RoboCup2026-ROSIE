"""Real SQLite/PDF lifecycle tests; ROS requesters are offline fakes."""
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rosie_interaction.reporting import ReportRecorder
from rosie_interaction.verbal_session import VerbalSession
import test_interaction_procedure_activation as harness_module


@pytest.fixture
def recorder(tmp_path):
    rec = ReportRecorder(tmp_path, session_id='automatic')
    yield rec
    rec.close()


@pytest.fixture
def node(recorder, monkeypatch):
    harness = harness_module.TestProcedureNode()
    harness.setUp()
    try:
        instance = harness.configured_node_for_announcements()
        instance.reporting = recorder
        monkeypatch.setitem(instance._answer_verbal_question.__func__.__globals__,
                            'responder_pergunta', lambda *args, **kwargs: 'Test answer.')
        yield instance
    finally:
        harness.doCleanups()


def pdf_text(path):
    if shutil.which('pdftotext') is None:
        pytest.skip('pdftotext not installed')
    return subprocess.check_output(['pdftotext', str(path), '-'], text=True)


def test_gpsr_plans_are_recorded_without_claiming_executed_actions(recorder):
    recorder.begin_procedure('gpsr', 'planning-only')
    assert recorder.record('gpsr_proposal_not_executed',
                           '{"command": "Go to the kitchen.", "answered": 1}')
    assert recorder.record('robot_speech', 'Step 1. Go to the kitchen.')
    assert recorder.record('gpsr_planning_finished', '{"physical_execution": false}')
    recorder.finish_procedure('gpsr', 'completed')
    paths = recorder.export_completed_reports()
    assert len(paths) == 1 and 'GPSRPlanning' in paths[0].name
    text = ' '.join(pdf_text(paths[0]).split())
    assert 'Go to the kitchen.' in text and 'Step 1. Go to the kitchen.' in text
    assert 'proposed and announced, not executed' in text
    assert '§5.3' in text
    assert 'Actions / perceptions 0' in text
    rows = recorder.database.execute('SELECT kind FROM events').fetchall()
    assert {row[0] for row in rows} == {
        'gpsr_proposal_not_executed', 'gpsr_planning_finished', 'robot_speech'}


def test_every_registered_procedure_has_a_pdf_renderer():
    from rosie_interaction.procedure_activation import PROCEDURES
    from rosie_interaction.task_report_pdf import TITLES
    assert set(PROCEDURES) <= set(TITLES)


@pytest.mark.parametrize('name', ['human', 'human_assisted'])
@pytest.mark.parametrize('delay_elapsed', [False, True])
def test_human_preparation_is_outside_official_report(node, recorder, tmp_path, name, delay_elapsed):
    node.handle_start_task(SimpleNamespace(data=name))
    flow = node.human_executor.procedure
    node._speech_finished(SimpleNamespace(data=flow.speech))
    assert not flow.answer('start')
    node.record_action_result('NavigateToLocation', 4,
                              SimpleNamespace(success=True, message='Preparation navigation only'))
    flow.complete(flow.pending['id'], True)
    node._speech_finished(SimpleNamespace(data=flow.speech))
    assert flow.state == 'start_delay'
    assert recorder.database.execute('SELECT COUNT(*) FROM procedure_reports').fetchone()[0] == 0
    if delay_elapsed:
        flow.clock = lambda: flow.since + 10
        flow.update()
        assert flow.official_started
        assert recorder.database.execute('SELECT COUNT(*) FROM procedure_reports').fetchone()[0] == 1
        flow.update()
        assert recorder.database.execute('SELECT COUNT(*) FROM procedure_reports').fetchone()[0] == 1
        node._speech_finished(SimpleNamespace(data=flow.speech))
        node.record_action_result('NavigateToLocation', 4,
                                  SimpleNamespace(success=True, message='Official reception arrival'))
    node._human_finished('cancelled')
    paths = list(tmp_path.rglob('*.pdf'))
    if not delay_elapsed:
        assert paths == []
    else:
        assert len(paths) == 1
        text = ' '.join(pdf_text(paths[0]).split())
        assert 'Preparation navigation only' not in text
        assert 'Official reception arrival' in text
        assert 'Please say Rosie, start.' not in text
        assert "I'm starting" in text and 'Partial' in text


@pytest.mark.parametrize('name', ['human', 'human_assisted', 'security_inspection', 'gpsr', 'laundry', 'pick_and_place'])
@pytest.mark.parametrize('result', ['completed', 'failed', 'cancelled'])
def test_button_tasks_export_official_pdf_after_terminal_callback(node, tmp_path, name, result):
    # The button's real subscription callback, real recorder and PDF renderer;
    # only robot action results and the terminal executor callback are simulated.
    node.handle_start_task(SimpleNamespace(data=name))
    assert node.procedures.active == name
    speech = node.speech_publisher.publish
    speech.assert_called_once()
    assert speech.call_args.args[0].data == harness_module.TestProcedureNode.start_announcement(name)
    if name in ('human', 'human_assisted'):
        flow = node.human_executor.procedure
        node._speech_finished(SimpleNamespace(data=flow.speech))
        flow.complete(flow.pending['id'], True)
        node._speech_finished(SimpleNamespace(data=flow.speech))
        flow.clock = lambda: flow.since + 10
        flow.update()
        node._speech_finished(SimpleNamespace(data=flow.speech))
    node.record_action_result('NavigateToLocation', 4,
                              SimpleNamespace(success=True, message='Simulated arrival'))
    assert list(tmp_path.rglob('*.pdf')) == []
    callback = '_human_finished' if name in ('human', 'human_assisted') else f'_{name}_finished'
    getattr(node, callback)(result)
    reports = list(tmp_path.rglob('*.pdf'))
    assert len(reports) == 1
    report = reports[0]
    assert report.is_relative_to(tmp_path / 'official')
    assert report.parent.parent.name == name
    text = ' '.join(pdf_text(report).split())
    assert name in text and 'Simulated arrival' in text
    assert ('Completed' if result == 'completed' else 'Partial') in text
    assert node.procedures.active is None
    # Re-export remains idempotent and cannot mix another task into this file.
    node.export_reports(None, SimpleNamespace())
    assert list(tmp_path.rglob('*.pdf')) == reports


def test_human_pdf_contains_guests_drinks_seats_host_and_bag(recorder, tmp_path):
    recorder.begin_procedure('human', 'human-contract-test')
    recorder.record('action', 'DropObject: SUCCEEDED; holding empty')
    recorder.record_task_summary('human', {
        'state': 'completed', 'bag': 'empty', 'continuous_gaze': False,
        'guests': [{'number': 1, 'name': 'Oliver', 'drink': 'milk', 'seat': 'S0'},
                   {'number': 2, 'name': 'Leon', 'drink': 'coffee', 'seat': 'S1'}],
        'host': {'name': 'James'}, 'pending': None,
    })
    recorder.finish_procedure('human', 'completed')
    paths = recorder.export_completed_reports()
    assert len(paths) == 1
    text = pdf_text(paths[0])
    for word in ('Oliver', 'Leon', 'James', 'milk', 'coffee', 'S0', 'S1', 'empty', '§5.1'):
        assert word in text
    assert 'continuous' in text.lower()
    assert 'HumanRobotInteraction' in str(paths[0])


def test_human_pdf_records_unregistered_host_and_hand_signal(recorder, tmp_path):
    recorder.begin_procedure('human', 'human-gesture-test')
    recorder.record('action', 'DropObject: SUCCEEDED; holding empty')
    recorder.record_task_summary('human', {
        'state': 'completed', 'bag': 'empty', 'guests': [],
        'host': {'name': '', 'track_id': 45, 'selection': 'nearest_sitting_to_standing',
                 'stop_signal': {'gesture': 'raised_hand', 'track_id': 99}},
    })
    recorder.finish_procedure('human', 'completed')
    paths = recorder.export_completed_reports()
    text = pdf_text(paths[0])
    assert 'Unregistered host (track 45)' in text
    assert 'Raised hand of followed track 99' in text
    assert 'no host registration' in ' '.join(text.split())
    assert 'Host gestures use Vision posture observations' in ' '.join(text.split())


def test_human_direct_reception_pdf_does_not_claim_doorbell_or_verified_seating(recorder):
    recorder.begin_procedure('human_assisted', 'direct-reception')
    recorder.record('action', 'NavigateToLocation: reached TvRoom')
    recorder.record_task_summary('human_assisted', {
        'arrival_trigger': 'direct', 'seating_mode': 'guest_choice',
        'guests': [{'number': 1, 'name': 'Parker', 'drink': 'milk', 'seat': None,
                    'seating_confirmation': 'unverified'}],
    })
    recorder.finish_procedure('human_assisted', 'cancelled')
    text = ' '.join(pdf_text(recorder.export_completed_reports()[0]).split())
    assert 'no doorbell detection was requested' in text
    assert 'seating unverified' in text
    assert 'SpotStatus remains in use for host selection' in text
    assert 'YAMNet' not in text


def test_idle_or_selected_without_activity_never_generates_pdf(node, tmp_path):
    node._finalize_report_on_shutdown()
    response = node.export_reports(None, SimpleNamespace())
    assert not response.success
    assert 'No finished procedure' in response.message
    assert node.start_procedure('verbal_interaction')[0]
    node.stop_procedure()
    assert not node.export_reports(None, SimpleNamespace()).success
    assert list(tmp_path.rglob('*.pdf')) == []
    assert (tmp_path / 'events.sqlite3').exists()


def test_six_questions_export_automatically_and_only_at_end(node, tmp_path):
    node.start_procedure('verbal_interaction')
    for i in range(5):
        node._answer_verbal_question(f'Test question {i}?')
    assert list(tmp_path.rglob('*.pdf')) == []
    assert not node.export_reports(None, SimpleNamespace()).success
    node._answer_verbal_question('Last question?')
    files = list(tmp_path.rglob('*.pdf'))
    assert files and all(path.read_bytes().startswith(b'%PDF-') for path in files)
    verbal = next(tmp_path.rglob('*VerbalInteraction*.pdf'))
    text = pdf_text(verbal)
    assert 'Completed' in text and 'six_questions' in text
    assert 'Last question?' in text
    assert not list(tmp_path.rglob('*Restaurant*.pdf'))
    assert not list(tmp_path.rglob('*SpeechRecognition*.pdf'))  # No transcript topic in fixture.
    before = set(tmp_path.rglob('*.pdf'))
    node._finish_verbal('six_questions')
    assert set(tmp_path.rglob('*.pdf')) == before


@pytest.mark.parametrize('name', ['personal_recognition', 'navigation_follow', 'security_inspection',
                                 'object_manipulation', 'restaurant', 'restaurant_assisted'])
@pytest.mark.parametrize('result', ['completed', 'failed', 'cancelled'])
def test_physical_procedure_exports_only_after_terminal_result(node, tmp_path, name, result):
    assert node.start_procedure(name)[0]
    node.record_action_result('NavigateToLocation', 4,
                              SimpleNamespace(success=True, message='Observed step'))
    assert not node.export_reports(None, SimpleNamespace()).success
    assert not list(tmp_path.rglob('*.pdf'))
    getattr(node, name + '_executor')._finish(result)
    suffix = {'personal_recognition': 'PersonalRecognition',
              'security_inspection': 'SafetyInspection',
              'navigation_follow': 'NavigationFollow',
              'object_manipulation': 'ObjectRecognition',
              'restaurant': 'Restaurant', 'restaurant_assisted': 'RestaurantAssisted'}[name]
    reports = list(tmp_path.rglob('*.pdf'))
    assert len(reports) == 1
    report = reports[0]
    assert suffix in report.name
    text = pdf_text(report)
    assert name in text
    assert ('Completed' if result == 'completed' else 'Partial') in text
    assert 'Observed step' in text
    assert not list(tmp_path.rglob('*VerbalInteraction*.pdf'))


def test_inspection_pdf_contains_permission_arrivals_and_no_committee_approval(node, tmp_path):
    assert node.start_procedure('security_inspection')[0]
    flow = node.security_inspection_executor
    node._speech_finished(SimpleNamespace(data=flow.pending_speech))
    for target in ('Entrance', 'Secure', 'Exit'):
        node.record_action_result('NavigateToLocation', 4,
                                  SimpleNamespace(success=True, message='Reached ' + target))
        node.navigation_requester.send_request.call_args.kwargs['on_finished'](True)
        assert not list(tmp_path.rglob('*.pdf'))
        node._speech_finished(SimpleNamespace(data=flow.pending_speech))
        if target == 'Secure':
            node.handle_text(SimpleNamespace(data='exit the arena'))
            node._speech_finished(SimpleNamespace(data=flow.pending_speech))
    reports = list(tmp_path.rglob('*.pdf'))
    assert len(reports) == 1 and 'SafetyInspection' in reports[0].name
    text = pdf_text(reports[0])
    for expected in ('Entrance', 'Secure', 'Exit', 'Permission', 'authorized',
                     'arrival confirmed', 'not_assessed', 'does not certify'):
        assert expected in text


@pytest.mark.parametrize('shutdown', [False, True])
def test_partial_verbal_run_records_interruption(node, tmp_path, shutdown):
    node.start_procedure('verbal_interaction')
    node._answer_verbal_question('One question?')
    if shutdown:
        node._finalize_report_on_shutdown()
    else:
        node.stop_procedure()
    text = pdf_text(next(tmp_path.rglob('*VerbalInteraction*.pdf')))
    assert 'Partial' in text and 'One question?' in text
    assert ('interrupted' if shutdown else 'stopped') in text


def test_failed_start_and_selected_personal_task_do_not_create_pdfs(node, tmp_path):
    node.navigation_requester.send_request.return_value = False
    accepted, notice = node.start_procedure('object_manipulation')
    assert accepted
    node._speech_finished(SimpleNamespace(data=notice))
    assert node.procedures.active is None
    assert not list(tmp_path.rglob('*.pdf'))
    assert node.start_procedure('personal_recognition')[0]
    node.stop_procedure()
    assert not list(tmp_path.rglob('*.pdf'))


def test_completed_reports_do_not_include_next_active_or_empty_run(node, tmp_path):
    node.start_procedure('verbal_interaction')
    node._answer_verbal_question('First execution?')
    node.stop_procedure()
    first = next(tmp_path.rglob('*VerbalInteraction*.pdf'))
    node.start_procedure('verbal_interaction')
    node._answer_verbal_question('Second execution?')
    response = node.export_reports(None, SimpleNamespace())
    assert response.success
    assert 'Second execution?' not in pdf_text(first)
    assert len(list(tmp_path.rglob('*VerbalInteraction*.pdf'))) == 1
    node.stop_procedure()
    assert len(list(tmp_path.rglob('*VerbalInteraction*.pdf'))) == 2
    assert 'Second execution?' not in pdf_text(first)
    node.start_procedure('verbal_interaction')
    node.stop_procedure()
    assert len(list(tmp_path.rglob('*VerbalInteraction*.pdf'))) == 2


def test_closed_scope_survives_reopening_and_export_failure(recorder, tmp_path, monkeypatch):
    recorder.begin_procedure('verbal_interaction', 'run1')
    session = VerbalSession()
    session.start()
    session.receive('Saved question?', lambda q: 'Saved answer.')
    session.finish('stopped')
    recorder.record_verbal_run(session.snapshot())
    assert recorder.finish_procedure('verbal_interaction', 'stopped') == 'run1'
    assert recorder.finish_procedure('verbal_interaction', 'stopped') is None
    with monkeypatch.context() as context:
        context.setattr(recorder, 'export_reports', Mock(side_effect=OSError('disk full')))
        with pytest.raises(OSError):
            recorder.export_completed_reports()
    reopened = ReportRecorder(tmp_path, session_id='automatic')
    try:
        assert reopened.export_completed_reports()
        text = pdf_text(next(tmp_path.rglob('*VerbalInteraction*.pdf')))
        assert 'Saved question?' in text and 'Partial' in text
    finally:
        reopened.close()


def test_nav2_result_qualifies_as_executed_activity(recorder):
    recorder.begin_procedure('navigation_follow', 'nav2')
    assert recorder.record_action_result('NavigateToPose', 4, SimpleNamespace())
    recorder.finish_procedure('navigation_follow', 'cancelled')
    text = pdf_text(recorder.export_completed_reports()[0])
    assert 'NavigateToPose' in text and 'confirmed_success: True' in ' '.join(text.split())
    assert 'Partial' in text


def test_late_evidence_link_is_refreshed_only_in_its_completed_run(recorder, tmp_path):
    import io
    from PIL import Image
    buffer = io.BytesIO()
    Image.new('RGB', (40, 40), 'white').save(buffer, format='JPEG')
    recorder.begin_procedure('personal_recognition', 'person1')
    recorder.add_evidence_bytes('person', buffer.getvalue(), 'First operator',
                               'photo1', annotated=True, capture_scope='person1')
    recorder.finish_procedure('personal_recognition', 'completed')
    first = recorder.export_completed_reports('person1')[0]
    assert 'Unassigned' in pdf_text(first)
    assert recorder.associate_evidence('photo1', 'person', 'personal_recognition', 'person1')
    recorder.export_completed_reports('person1')
    assert 'Accepted by personal_recognition' in pdf_text(first)
    recorder.begin_procedure('object_manipulation', 'objects2')
    recorder.add_evidence_bytes('object', buffer.getvalue(), 'Second collection',
                               'photo2', annotated=True, capture_scope='objects2')
    assert recorder.export_completed_reports() == [first]
    recorder.finish_procedure('object_manipulation', 'cancelled')
    second = recorder.export_completed_reports('objects2')[0]
    assert 'Second collection' in pdf_text(second)
    assert 'First operator' not in pdf_text(second)
    assert 'Second collection' not in pdf_text(first)
    assert len(list(tmp_path.rglob('*.pdf'))) == 2


@pytest.mark.parametrize('name', ['restaurant', 'restaurant_assisted'])
def test_restaurant_pdf_contains_customer_identity_and_associated_photo(node, recorder, tmp_path, name):
    import io
    from PIL import Image
    from test_interaction_restaurant_assisted import Run
    assert node.start_procedure(name)[0]
    r = Run(assisted=name == 'restaurant_assisted')
    node.restaurant_executor = r.e
    node.restaurant_assisted_executor = r.e
    r.vision.arrive(3); r.map.finish(); r.reply('Alex'); r.spoken()
    r.vision.register_result(person_id=103)
    request = r.photo(identifier='customer-alex')
    stream = io.BytesIO()
    Image.new('RGB', (40, 40), 'white').save(stream, format='JPEG')
    request.image.data = stream.getvalue()
    request.image.format = 'jpeg'
    request.label = 'Registered customer Alex'
    response = node.submit_evidence(request, SimpleNamespace())
    assert response.success, response.message
    r.e.update()
    assert r.e.procedure.state == 'listening_order'
    recorder.record_restaurant_run(r.e.procedure, 'interrupted')
    recorder.finish_procedure(name, 'interrupted')
    report = recorder.export_completed_reports()[0]
    text = ' '.join(pdf_text(report).split())
    assert 'Alex' in text and 'customer-alex' in text and 'restaurant_table_1' in text
    assert f'Accepted by {name}' in text
    assert 'Name / label' in text and 'person' in text
    assert ('Human-assisted loading' in text) == (name == 'restaurant_assisted')
    assert name in str(report)
    assert len(list(tmp_path.rglob('*.pdf'))) == 1


@pytest.mark.parametrize('raises', [False, True])
def test_customer_photo_link_failure_does_not_open_order(node, recorder, monkeypatch, raises):
    import io
    from PIL import Image
    from test_interaction_restaurant_assisted import Run
    assert node.start_procedure('restaurant_assisted')[0]
    r = Run()
    node.restaurant_executor = r.e
    r.vision.arrive(3); r.map.finish(); r.reply('Alex'); r.spoken()
    r.vision.register_result(person_id=103)
    request = r.photo(identifier='unlinked-customer')
    stream = io.BytesIO()
    Image.new('RGB', (40, 40), 'white').save(stream, format='JPEG')
    request.image.data = stream.getvalue()
    request.image.format = 'jpeg'
    request.label = 'Registered customer Alex'
    monkeypatch.setattr(recorder, 'associate_evidence',
                        Mock(side_effect=OSError('disk full')) if raises else Mock(return_value=False))
    node.submit_evidence(request, SimpleNamespace())
    r.e.update()
    assert r.e.procedure.state == 'awaiting_customer_photo'
    assert not r.e.procedure.customer.get('evidence_id')


@pytest.mark.parametrize('name', ['human', 'human_assisted'])
def test_human_completion_after_introductions_closes_pdf(node, recorder, tmp_path, name):
    node.handle_start_task(SimpleNamespace(data=name))
    flow = node.human_executor.procedure
    node._speech_finished(SimpleNamespace(data=flow.speech))
    flow.complete(flow.pending['id'], True)
    node._speech_finished(SimpleNamespace(data=flow.speech))
    flow.clock = lambda: flow.since + 10
    flow.update()
    # Finish the official run at the newly selected boundary, with recorded evidence.
    node.record_action_result('NavigateToLocation', 4,
                             SimpleNamespace(success=True, message='Arrived at TvRoom'))
    flow.guests = [{'number': 1, 'name': 'Oliver', 'drink': 'milk'},
                   {'number': 2, 'name': 'Leon', 'drink': 'coffee'}]
    flow._introductions_complete()
    assert not list(tmp_path.rglob('*.pdf'))
    node._speech_finished(SimpleNamespace(data=flow.speech))
    assert node.procedures.active is None
    paths = list(tmp_path.rglob('*.pdf'))
    assert len(paths) == 1
    text = ' '.join(pdf_text(paths[0]).split())
    assert 'Procedure ends after mutual guest introductions at TvRoom.' in text
    assert 'Bag receiving, host following and bag delivery are not executed.' in text
    assert 'SpotStatus remains in use' not in text
