import sys, time, resource
from pathlib import Path
import os
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
import numpy as np
import rclpy
from perception_node import RosiePerceptionNode
from rosie_vision_interfaces.action import FindObject
rclpy.init(args=['--ros-args','-p','model:=' + os.environ.get('ROSIE_YOLO_MODEL','yolo26l.pt'),'-p','device:=cpu','-p','half:=false','-p','enable_face:=false','-p','people_dir:=/tmp/rosie_perception_smoke_people','-p','tracker:=' + str(Path(__file__).resolve().parents[1] / 'config/botsort_rosie.yaml')])
n=RosiePerceptionNode()
try:
    assert len(n.detector.models) == 2, 'Expected both local YOLO models'
    assert 'monster' in n.detector.names.values(), 'Custom model classes missing'
    msg=n.bridge.cv2_to_imgmsg(np.zeros((480,640,3),dtype=np.uint8),'bgr8')
    published=[]
    original=n._publish_metadata
    def capture(*args):
        published.append(True)
        original(*args)
    n._publish_metadata=capture
    start=time.perf_counter();n.image_cb(msg)
    assert published, 'Frame pipeline failed before metadata publication'
    assert n.frame_no==1
    print('CPU synthetic frame latency seconds:',time.perf_counter()-start)
    print('Peak RSS KiB:',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    print('Services:',n.get_service_names_and_types())
    request=FindObject.Goal();request.query='garrafa'
    response=n._find_object_result(request,FindObject.Result())
    assert not response.found
    print('ROS synthetic smoke OK; detections:',len(n.latest_detections))
finally:
    n.disk_worker.shutdown(wait=True);n.destroy_node();rclpy.shutdown()
