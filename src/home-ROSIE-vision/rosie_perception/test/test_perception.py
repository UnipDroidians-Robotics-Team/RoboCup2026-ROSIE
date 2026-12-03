import sys
from pathlib import Path
import unittest
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from identity import RecognitionCycle, continuity_safe, overlapping, RegistryMixin, IdentityMixin
from helpers import unit, topk_similarity
from detection import CameraMixin
from objects import ObjectsMixin

class PerceptionTests(unittest.TestCase):
    def test_two_executions_even_if_lock_refuses(self):
        c = RecognitionCycle()
        for _ in range(RecognitionCycle.LIMIT):
            self.assertTrue(c.begin_execution())
            c.evidence(1)
            c.finish_execution(20)
        self.assertEqual((c.attempts,c.status), (RecognitionCycle.LIMIT,'exhausted'))
        for _ in range(100):
            self.assertFalse(c.begin_execution())
        self.assertEqual(c.attempts,RecognitionCycle.LIMIT)

    def test_reset_and_late_result(self):
        c=RecognitionCycle();old=c.generation
        c.begin_execution();c.evidence(1);c.finish_execution(1)
        c.reset()
        self.assertEqual((c.attempts,c.candidate,c.hits,c.status),(0,None,0,'active'))
        c.begin_execution()
        self.assertFalse(c.evidence(2,old))
        c.confirm()
        self.assertFalse(c.evidence(2)); self.assertFalse(c.begin_execution())

    def test_invalid_face_no_execution(self):
        c=RecognitionCycle()
        self.assertEqual(c.attempts,0)
        self.assertFalse(c.evidence(None))
        self.assertEqual(c.attempts,0)

    def test_conflicting_unknown_evidence(self):
        c=RecognitionCycle()
        for candidate in [1,2,None,1]:
            c.begin_execution();c.evidence(candidate);c.finish_execution(5)
        self.assertEqual(c.hits,1);self.assertEqual(c.status,'exhausted')

    def test_early_confirmation(self):
        c=RecognitionCycle();c.begin_execution();c.evidence(1);c.confirm()
        self.assertFalse(c.begin_execution());self.assertEqual(c.attempts,1)

    def test_face_similarity(self):
        a=unit(np.array([1,0]));b=unit(np.array([0,1]))
        self.assertAlmostEqual(topk_similarity(a,np.array([a,a])),1)
        self.assertAlmostEqual(topk_similarity(b,np.array([a,a])),0)
        self.assertIsNone(unit(np.array([float('nan'),0])))

    def test_motion_and_crossing(self):
        a=(0,0,100,200);b=(5,0,105,200)
        self.assertTrue(continuity_safe(a,b,(5,0),2,2.1)[0])
        self.assertFalse(continuity_safe(a,(300,0,400,200),(0,0),2,2)[0])
        self.assertFalse(continuity_safe(a,b,(0,0),2,4)[0])
        self.assertTrue(overlapping(a,b))
        self.assertFalse(overlapping(a,(200,0,300,200)))

    def test_depth_and_projection(self):
        depth=np.full((100,100),2000,dtype=np.uint16)
        self.assertEqual(CameraMixin._depth_m(depth,(0,0,100,100)),2)
        self.assertIsNone(CameraMixin._depth_m(None,(0,0,100,100)))
        self.assertIsNone(CameraMixin._depth_m(np.zeros_like(depth),(0,0,100,100)))
        node=CameraMixin();node.K=np.array([[100,0,50],[0,100,50],[0,0,1]])
        self.assertEqual(node._xyz(100,50,2),{'x':1.,'y':0.,'z':2})

    def test_object_lookup_independent(self):
        n=ObjectsMixin();n.conf=.5
        n.latest_objects=[{'class_name':'bottle','confidence':.9,'distance_m':None},
                          {'class_name':'cup','confidence':.8,'distance_m':1}]
        self.assertEqual(n._find_object('garrafa')[0]['class_name'],'bottle')
        self.assertIsNone(n._find_object('chair')[0])

    def test_object_lookup_respects_already_applied_custom_threshold(self):
        n = ObjectsMixin()
        n.conf = .5
        n.latest_objects = [dict(class_name='monster', confidence=.4, distance_m=None)]
        self.assertIsNotNone(n._find_object('monster')[0])
        self.assertIsNone(n._find_object('monster', min_confidence=.6)[0])


class Logger:
    def info(self,*a,**k):pass
    def warning(self,*a,**k):pass
    def error(self,*a,**k):pass

def harness():
    n=IdentityMixin()
    n.frame_no=0;n.tracks={};n.registration=None
    n.face_threshold=.6;n.identity_margin=.08;n.identity_confirmations=RecognitionCycle.LIMIT
    n.identity_handoff_frames=5;n.recognition_retry_frames=150
    n.face_revalidate_frames=150;n.face_interval=1;n.face_min_h=32
    n.face_max_per_frame=1;n.registration_min_face_size=40
    n.registration_timeout_seconds=60
    n.track_grace_frames=15;n.track_grace_seconds=1.0
    n.get_logger=lambda:Logger()
    n.people={1:{'name':'Ana','face':np.array([[1.,0.]])}}
    return n

class NodeBehaviorTests(unittest.TestCase):
    def test_identity_confirms_on_second_execution(self):
        n = harness()
        c = n._state(1)['cycle']
        self.assertEqual(RecognitionCycle.LIMIT, 2)
        c.begin_execution(); n._add_evidence(1, 1, .9, 'face')
        self.assertIsNone(n.tracks[1]['locked_pid'])
        self.assertEqual(c.attempts, 1)
        c.begin_execution(); n._add_evidence(1, 1, .9, 'face')
        self.assertEqual(n.tracks[1]['locked_pid'], 1)
        self.assertEqual((c.attempts, c.status), (2, 'confirmed'))
        self.assertFalse(c.begin_execution())

    def test_lock_refused_never_three(self):
        n=harness();n._lock_identity(1,1,1,'face')
        c=n._state(2)['cycle']
        for i in range(RecognitionCycle.LIMIT):
            n.frame_no=i+1;n._state(1)
            self.assertTrue(c.begin_execution());n._add_evidence(2,1,.9,'face')
        self.assertEqual(c.attempts,RecognitionCycle.LIMIT);self.assertEqual(c.status,'exhausted')
        n._add_evidence(2,1,.9,'face')
        self.assertEqual(c.hits,RecognitionCycle.LIMIT)
        self.assertIsNone(n.tracks[2]['locked_pid'])

    def test_no_id_transfer_and_crossing_uncertainty(self):
        n=harness();n._lock_identity(1,1,1,'face')
        persons=[{'track_id':1,'bbox_tuple':(0,0,100,200),'distance_m':2}]
        n._update_continuity(persons)
        n.frame_no+=1;n._update_continuity(persons)
        self.assertEqual(n.tracks[1]['locked_pid'],1)
        self.assertFalse(n.tracks[1]['uncertain'])
        persons.append({'track_id':2,'bbox_tuple':(20,0,120,200),'distance_m':2})
        n.frame_no+=1;n._update_continuity(persons)
        self.assertTrue(n.tracks[1]['uncertain'])
        self.assertIsNone(n.tracks[2]['locked_pid'])

    def test_known_unknown_and_ambiguous_match(self):
        n=harness()
        self.assertEqual(n._match_face(np.array([1.,0.]))[0],1)
        self.assertIsNone(n._match_face(np.array([0.,1.])))
        n.people[2]={'name':'B','face':np.array([[1.,0.]])}
        self.assertIsNone(n._match_face(np.array([1.,0.])))

    def test_real_pipeline_budget_and_cooldown(self):
        n=harness()
        class Face:
            enabled=True
            calls=0
            def detect_best(self,crop,on_recognition=None,**kwargs):
                if on_recognition and not on_recognition():return None
                self.calls+=1
                return np.array([0.,1.])
        n.face=Face()
        person={'track_id':1,'bbox_tuple':(0,0,100,200),'distance_m':None}
        frame=np.zeros((200,100,3),dtype=np.uint8)
        for i in range(100):
            n.frame_no=i;n._run_face_reid(frame,[person])
        self.assertEqual(n.face.calls,RecognitionCycle.LIMIT)
        self.assertEqual(n.tracks[1]['cycle'].attempts,RecognitionCycle.LIMIT)
        n.frame_no=153;n._run_face_reid(frame,[person])
        self.assertEqual(n.tracks[1]['cycle'].attempts,1)
        self.assertEqual(n.face.calls,RecognitionCycle.LIMIT+1)

class RegistryTests(unittest.TestCase):
    def test_persistence_and_reject_wrong_name(self):
        import tempfile
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            n=RegistryMixin();n.people={};n.people_dir=Path(directory)
            n.face=SimpleNamespace(model_name='buffalo_s');n.face_threshold=.6
            n.get_logger=lambda:Logger()
            n._save_person('Ana',[np.array([1.,0.])])
            with self.assertRaises(ValueError):n._save_person('Ana',[np.array([0.,1.])])
            with self.assertRaises(ValueError):n._save_person('Outra',[np.array([1.,0.])])
            n._load_people()
            self.assertEqual(len(n.people),1)
            self.assertEqual(n.people[1]['name'],'Ana')
            self.assertEqual(n.people[1]['face'].tolist(),[[1.,0.]])


class FaceQualityTests(unittest.TestCase):
    def test_quality_gate_before_embedding_and_budget(self):
        from types import SimpleNamespace, ModuleType
        from unittest.mock import patch
        from identity import LazyFaceEmbedder
        boxes=np.array([[20,10,80,70,.99]])
        landmarks=np.array([[[35,30],[65,30],[50,40],[40,60],[60,60]]])
        class Detector:
            def detect(self,*args,**kwargs):return boxes,landmarks
        class Recognition:
            calls=0
            def get(self,image,face):self.calls+=1;face.normed_embedding=np.array([1.,0.])
        recognition=Recognition()
        backend=LazyFaceEmbedder(Logger(),True,'buffalo_s')
        backend.app=SimpleNamespace(det_model=Detector(),models={'recognition':recognition})
        module=ModuleType('insightface.app.common');module.Face=lambda **kwargs:SimpleNamespace(**kwargs)
        cycle=RecognitionCycle()
        rng=np.random.default_rng(0)
        image=rng.integers(0,255,(120,100,3),dtype=np.uint8)
        with patch.dict(sys.modules, {'insightface.app.common':module}):
            self.assertIsNone(backend.detect_best(np.zeros_like(image),cycle.begin_execution))
            self.assertEqual(cycle.attempts,0)
            for _ in range(RecognitionCycle.LIMIT):
                self.assertIsNotNone(backend.detect_best(image,cycle.begin_execution))
                cycle.finish_execution(1)
            self.assertIsNone(backend.detect_best(image,cycle.begin_execution))
            self.assertEqual(recognition.calls,RecognitionCycle.LIMIT)
            boxes=np.concatenate([boxes,boxes])
            self.assertIsNone(backend.detect_best(image,cycle.begin_execution))
            self.assertEqual(recognition.calls,RecognitionCycle.LIMIT)


class DetectionPipelineTests(unittest.TestCase):
    def test_frame_pipeline_all_classes_and_depth(self):
        import ast,time
        from types import SimpleNamespace, MethodType
        from helpers import stamp_seconds
        source=Path(__file__).resolve().parents[1]/'rosie_perception/perception_node.py'
        tree=ast.parse(source.read_text())
        cls=next(x for x in tree.body if isinstance(x,ast.ClassDef))
        method=next(x for x in cls.body if isinstance(x,ast.FunctionDef) and x.name=='image_cb')
        method.returns=None
        for arg in method.args.args:arg.annotation=None
        namespace={'time':time,'stamp_seconds':stamp_seconds}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[method],type_ignores=[])),str(source),'exec'),namespace)
        from detection import DetectionMixin
        class Detector:
            calls = 0
            def detect(self, frame):
                self.calls += 1
                found = [dict(track_id=cid+1, class_id=cid, class_name=name,
                              confidence=.9, bbox_tuple=(0,0,50,100))
                         for cid, name in enumerate(('person', 'bottle', 'cup'))]
                found[0]['_appearance'] = np.array([1., 0.], dtype=np.float32)
                return found
        n=harness();n.detector=Detector();n.max_processing_hz=15;n.last_processing_time=0
        n.last_frame_completed=None
        n._detect=MethodType(DetectionMixin._detect,n)
        n.K=None;n.info_size=None;n.info_frame_id=None
        n.bridge=SimpleNamespace(imgmsg_to_cv2=lambda *a,**k:np.zeros((100,100,3),dtype=np.uint8))
        n._valid_depth=lambda stamp:None;n._depth_m=CameraMixin._depth_m
        n._person_depth_sample=CameraMixin._person_depth_sample
        n._xyz=MethodType(CameraMixin._xyz,n)
        n.face=SimpleNamespace(enabled=False)
        n.pose=None
        from objects import ObjectCatalog
        n.object_catalog = ObjectCatalog(session_id='test')
        n.evidence_recorder = None
        n.evidence_max_age = 2.
        n.last_evidence_stamp = None
        n.get_clock = lambda: SimpleNamespace(now=lambda: SimpleNamespace(nanoseconds=1_000_000_000))
        n.conf=.5;n.iou=.5;n.imgsz=640;n.device='cpu';n.half=False;n.tracker='bytetrack.yaml'
        n.publish_image=False;n._cleanup_tracks=lambda:None
        n._publish_metadata=lambda *a:None
        n.image_cb=MethodType(namespace['image_cb'],n)
        msg=SimpleNamespace(header=SimpleNamespace(stamp=SimpleNamespace(sec=1,nanosec=0),frame_id='camera_color_optical_frame'))
        n.image_cb(msg)
        self.assertEqual(n.detector.calls,1)
        self.assertEqual([x['class_name'] for x in n.latest_objects],['bottle','cup'])
        self.assertTrue(all(x['name'] == x['class_name'] and x['object_id'] for x in n.latest_objects))
        self.assertEqual(len(n.latest_persons),1)
        # Internal ReID vectors never reach the published JSON.
        self.assertNotIn('_appearance', n.latest_persons[0])
        self.assertIn('target_similarity', n.latest_persons[0])
        self.assertTrue(all(x['xyz'] is None for x in n.latest_detections))
        self.assertEqual(n.frame_idle_seconds, 0.0)
        self.assertIsNotNone(n.last_frame_completed)
        # Large person box: center pixel sees the wall, body is off-center.
        depth = np.full((100,100),4000,dtype=np.uint16)
        depth[20:65,10:20] = 700
        n._valid_depth = lambda stamp: depth
        n.K = np.array([[100,0,50],[0,100,50],[0,0,1]])
        n.info_size = (100,100)
        n.info_frame_id = 'camera_color_optical_frame'
        n.last_processing_time = 0
        n.last_frame_completed = time.monotonic() - 2.0
        n.image_cb(msg)
        self.assertGreaterEqual(n.frame_idle_seconds, 2.0)
        person = n.latest_persons[0]
        self.assertAlmostEqual(person['distance_m'], .7, places=3)
        self.assertEqual(person['center'], {'x':25, 'y':50})
        pixel = person['depth_pixel']
        self.assertEqual(depth[pixel['y'],pixel['x']],700)
        self.assertAlmostEqual(person['xyz']['x'], (pixel['x']-50)*.7/100, places=5)
        # A failed optional pose inference must not suppress tracking/depth output.
        def fail_pose(*args):
            raise RuntimeError('pose unavailable')
        n.pose = SimpleNamespace(update=fail_pose)
        n.latest_persons = []
        n.last_processing_time = 0
        n.image_cb(msg)
        self.assertEqual(len(n.latest_persons), 1)
        self.assertAlmostEqual(n.latest_persons[0]['distance_m'], .7, places=3)



class ContinuityIdentityTests(unittest.TestCase):
    def test_absent_face_keeps_trusted_identity(self):
        from types import SimpleNamespace
        n=harness();n.face=SimpleNamespace(enabled=True,detect_best=lambda *a, **k:None)
        n._lock_identity(1,1,1,'face');n.tracks[1]['last_face_frame']=0
        person={'track_id':1,'bbox_tuple':(0,0,100,200),'distance_m':2}
        for frame in range(1,160):
            n.frame_no=frame;n._update_continuity([person])
            n._run_face_reid(np.zeros((200,100,3),dtype=np.uint8),[person])
        self.assertEqual(n.tracks[1]['locked_pid'],1)
        self.assertFalse(n.tracks[1]['uncertain'])
        self.assertEqual(n.tracks[1]['cycle'].attempts,0)

    def test_facial_confirmation_can_correct_uncertain_claim(self):
        n=harness();n._lock_identity(1,1,1,'face')
        n.tracks[1]['uncertain']=True
        c=n._state(2)['cycle']
        for frame in range(RecognitionCycle.LIMIT):
            n.frame_no=frame;n._state(1)
            c.begin_execution();n._add_evidence(2,1,1,'face')
        self.assertEqual(n.tracks[2]['locked_pid'],1)
        self.assertIsNone(n.tracks[1]['locked_pid'])


class IdleTimeoutTests(unittest.TestCase):
    def test_partial_cycle_restarts_without_leaving_camera(self):
        from unittest.mock import patch
        n=harness();n.recognition_idle_timeout=3.0
        state=n._state(1);c=state['cycle']
        with patch('identity.time.monotonic',return_value=10.0):
            for _ in range(RecognitionCycle.LIMIT-1):
                c.begin_execution();n._add_evidence(1,1,1,'face')
        old_generation=c.generation
        state['face_history'].append(np.array([1.,0.]))
        with patch('identity.time.monotonic',return_value=12.99):
            n._expire_recognition_cycles()
        self.assertEqual((c.attempts,c.hits),(RecognitionCycle.LIMIT-1,RecognitionCycle.LIMIT-1))
        with patch('identity.time.monotonic',return_value=13.01):
            n._expire_recognition_cycles()
        self.assertEqual((c.attempts,c.hits,c.candidate),(0,0,None))
        self.assertFalse(state['face_history'])
        with patch('identity.time.monotonic',return_value=14.0):
            self.assertTrue(c.begin_execution())
            self.assertFalse(c.evidence(1,old_generation))
            n._add_evidence(1,1,1,'face')
        self.assertEqual((c.attempts,c.hits),(1,1))

    def test_timeout_preserves_confirmed_exhausted_and_inflight(self):
        c=RecognitionCycle();c.begin_execution()
        self.assertFalse(c.expire_idle(3,now=c.last_execution_time+100))
        c.confirm()
        self.assertFalse(c.expire_idle(3,now=1e12))
        self.assertEqual(c.status,'confirmed')
        c.reset()
        for _ in range(RecognitionCycle.LIMIT):c.begin_execution();c.finish_execution(1)
        self.assertFalse(c.expire_idle(3,now=1e12))
        self.assertEqual((c.attempts,c.status),(RecognitionCycle.LIMIT,'exhausted'))

    def test_valid_progress_refreshes_three_second_deadline(self):
        from unittest.mock import patch
        c=RecognitionCycle()
        with patch('identity.time.monotonic',return_value=10):
            c.begin_execution()
        with patch('identity.time.monotonic',return_value=12):
            c.finish_execution(1)
        self.assertFalse(c.expire_idle(3,now=14))
        self.assertTrue(c.expire_idle(3,now=15.01))

if __name__=='__main__':unittest.main()
