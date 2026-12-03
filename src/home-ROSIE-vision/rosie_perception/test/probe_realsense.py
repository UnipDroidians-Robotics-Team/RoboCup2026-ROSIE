#!/usr/bin/env python3
"""Read-only RGB/aligned-depth/CameraInfo validation. No model or disk writes."""
import argparse
import json
import sys
import time
from pathlib import Path
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image, CameraInfo
from cv_bridge import CvBridge
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from detection import CameraMixin
from helpers import stamp_seconds

class Probe(CameraMixin, Node):
    def __init__(self):
        super().__init__('rosie_realsense_validation')
        self.bridge=CvBridge();self.K=None
        self.info_size=None;self.info_frame_id=None
        self.latest_depth=None;self.latest_depth_stamp=None;self.depth_max_age=.25
        self.report={'rgb_frames':0,'aligned_depth_pairs':0,'valid_distance_pairs':0}
        self.create_subscription(Image,'/camera/camera/aligned_depth_to_color/image_raw',self.depth_cb,qos_profile_sensor_data)
        self.create_subscription(CameraInfo,'/camera/camera/color/camera_info',self.info_cb,qos_profile_sensor_data)
        self.create_subscription(Image,'/camera/camera/color/image_raw',self.rgb,qos_profile_sensor_data)

    def rgb(self,msg):
        self.report['rgb_frames']+=1
        self.report['rgb_size']=[msg.width,msg.height]
        self.report['rgb_frame_id']=msg.header.frame_id
        depth=self._valid_depth(stamp_seconds(msg))
        if depth is None or depth.shape[:2] != (msg.height,msg.width):return
        self.report['aligned_depth_pairs']+=1
        distance=self._depth_m(depth,(0,0,msg.width,msg.height))
        if distance is not None:
            self.report['valid_distance_pairs']+=1
            self.report['last_distance_m']=distance

parser=argparse.ArgumentParser();parser.add_argument('--seconds',type=float,default=30)
args=parser.parse_args()
rclpy.init();node=Probe()
try:
    deadline=time.monotonic()+max(1,args.seconds)
    while rclpy.ok() and time.monotonic()<deadline:
        rclpy.spin_once(node,timeout_sec=.1)
    node.report['camera_info_valid']=bool(node.K is not None and np.isfinite(node.K).all() and node.K[0,0]>0 and node.K[1,1]>0 and list(node.info_size or [])==node.report.get('rgb_size'))
    node.report['camera_info_frame_id']=node.info_frame_id
    print(json.dumps(node.report,ensure_ascii=False,indent=2))
    success=node.report['aligned_depth_pairs']>0 and node.report['camera_info_valid']
finally:
    node.destroy_node();rclpy.shutdown()
sys.exit(0 if success else 1)
