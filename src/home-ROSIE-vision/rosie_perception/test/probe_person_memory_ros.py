"""Real depth publisher + memory, synthetic RGB metadata/depth/TF, NO hardware.

Run with ROS_DOMAIN_ID=89 ROS_LOCALHOST_ONLY=1 and the workspace sourced.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import numpy as np
import rclpy
from ament_index_python.packages import get_package_prefix
from geometry_msgs.msg import TransformStamped
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import CameraInfo, Image, PointCloud2
from std_msgs.msg import String
from tf2_ros import StaticTransformBroadcaster


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '89'
    assert os.environ.get('ROS_LOCALHOST_ONLY') == '1'
    rclpy.init()
    node = Node('person_memory_probe')
    depth_pub = node.create_publisher(Image, '/camera/camera/aligned_depth_to_color/image_raw', qos_profile_sensor_data)
    info_pub = node.create_publisher(CameraInfo, '/camera/camera/color/camera_info', qos_profile_sensor_data)
    persons_pub = node.create_publisher(String, '/rosie/vision/persons', 2)
    states, clouds, labels = [], [], []
    node.create_subscription(String, '/rosie/navigation/depth/memory_status',
                             lambda msg: states.append(json.loads(msg.data)), 1)
    node.create_subscription(PointCloud2, '/rosie/navigation/depth/classified', labels.append, 2)
    node.create_subscription(PointCloud2, '/rosie/navigation/depth/memory', clouds.append,
                             QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    tf = StaticTransformBroadcaster(node)
    base = TransformStamped()
    base.header.frame_id, base.child_frame_id = 'odom', 'base_footprint'
    base.transform.rotation.w = 1.
    camera = TransformStamped()
    camera.header.frame_id, camera.child_frame_id = 'base_footprint', 'probe_optical'
    camera.transform.translation.z = 1.
    q = camera.transform.rotation
    q.x, q.y, q.z, q.w = -.5, .5, -.5, .5
    tf.sendTransform([base,camera])
    mode, pending = ['person'], []

    def emit():
        now = node.get_clock().now().to_msg()
        info = CameraInfo()
        info.header.frame_id, info.header.stamp = 'probe_optical', now
        info.width, info.height = 100, 100
        info.k = [100.,0.,50.,0.,100.,50.,0.,0.,1.]
        info_pub.publish(info)
        depth = np.full((100,100), 4000, np.uint16)  # Outside 3 m memory.
        people = []
        if mode[0] in ('person','unknown'):
            depth[10:90,20:60] = 2000
            people = [dict(bbox=dict(x1=20,y1=10,x2=60,y2=90))]
        elif mode[0] == 'blind':
            # Include a few pixels beyond the old surfaces: adjacent background
            # rays can traverse a 5 cm edge cell and legitimately clear it.
            depth[2:98,12:68] = 0
        if mode[0] != 'blind':
            depth[30:70,80:96] = 1500  # Table near the person, a different depth.
        else:
            depth[22:78,72:100] = 0
        image = Image()
        image.header = info.header
        image.width, image.height, image.step = 100, 100, 200
        image.encoding, image.data = '16UC1', depth.tobytes()
        depth_pub.publish(image)
        if mode[0] != 'unknown':
            metadata = dict(frame_id='probe_optical', width=100, height=100,
                            stamp=dict(sec=now.sec,nanosec=now.nanosec), persons=people)
            pending.append((time.monotonic()+.3, String(data=json.dumps(metadata))))
        while pending and pending[0][0] <= time.monotonic():
            persons_pub.publish(pending.pop(0)[1])

    node.create_timer(.1, emit)

    def spin(seconds):
        end = time.monotonic()+seconds
        while time.monotonic()<end:
            rclpy.spin_once(node,timeout_sec=.02)

    def wait(check, timeout=12.):
        end = time.monotonic()+timeout
        while not check() and time.monotonic()<end:
            rclpy.spin_once(node,timeout_sec=.02)
        assert check(), states[-1] if states else 'no memory status'

    def counts():
        if not clouds:
            return 0,0
        xyz = np.frombuffer(clouds[-1].data,dtype='<f4').reshape(-1,3)
        return (int(np.sum(np.abs(xyz[:,0]-2.)<.06)),
                int(np.sum(np.abs(xyz[:,0]-1.5)<.06)))

    processes = []
    try:
        memory = Path(get_package_prefix('launch_rosie'))/'lib/launch_rosie/depth_memory'
        publisher = Path(get_package_prefix('rosie_perception'))/'lib/rosie_perception/depth_obstacles_node'
        for name, command in (
                ('publisher',[sys.executable,str(publisher)]),
                ('memory',[str(memory),'--ros-args','-p','use_ground_filter:=false'])):
            with Path('/tmp/rosie_person_'+name+'.log').open('w') as log:
                processes.append(subprocess.Popen(command,stdout=log,stderr=log))
        wait(lambda: states and states[-1]['confirmed_cells']>10 and counts()[0]>10)
        spin(3.)
        people, table = counts()
        assert states[-1]['confirmed_cells']==table, (states[-1],counts())
        assert people>10 and states[-1]['temporary_cells']>=people
        assert labels and states[-1]['classification_state']=='CLASSIFIED'
        print('PASS: actual publisher synchronizes delayed detections; person stays temporary, table confirms.',flush=True)
        mode[0] = 'blind'
        spin(4.5)
        assert counts()==(0,table), (states[-1],counts())
        print('PASS: person disappears from memory without free rays; blind table remains.',flush=True)
        mode[0] = 'unknown'
        spin(5.)
        assert counts()[0]>10 and states[-1]['confirmed_cells']==table
        assert states[-1]['classification_state']=='STALE_CLASSIFICATION'
        mode[0] = 'blind'
        pending.clear()
        spin(4.5)
        assert counts()==(0,table), (states[-1],counts())
        print('PASS: detector outage does not promote people or erase existing furniture.',flush=True)
        assert all(p.poll() is None for p in processes)
    finally:
        for p in reversed(processes):
            p.send_signal(signal.SIGINT)
            try:
                p.wait(timeout=5.)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=5.)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
