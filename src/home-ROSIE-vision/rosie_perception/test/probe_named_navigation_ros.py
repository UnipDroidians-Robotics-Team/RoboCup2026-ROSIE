"""ROS action test with simulated Nav2, isolated from robot domain."""
import os
if os.environ.get('ROS_DOMAIN_ID') != '89' or os.environ.get('ROS_LOCALHOST_ONLY') != '1':
    raise RuntimeError('Use isolated domain 89 and localhost only')
import sys,time,threading,json
from std_msgs.msg import String
from rosie_vision_interfaces.srv import FollowPerson, StopFollowing
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rosie_perception'))
import rclpy
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.action import ActionServer, CancelResponse
from rclpy.executors import MultiThreadedExecutor
from rclpy.callback_groups import ReentrantCallbackGroup
from geometry_msgs.msg import PointStamped, TransformStamped, PoseStamped
from nav2_msgs.action import NavigateToPose
from follow_person_node import FollowPersonNode

rclpy.init()
node=FollowPersonNode()
node.set_parameters([Parameter('navigation_enabled',value=True)])
server=Node('bt_navigator')
received_goals=[]
updates=[]
cancels=[]
eyes=[]
finite=False
server.create_subscription(PoseStamped,'/rosie/navigation/approach_goal',updates.append,10)
server.create_subscription(String,'/rosie/vision/eyes_target',
                           lambda msg: eyes.append(json.loads(msg.data)),10)
people_pub=server.create_publisher(String,'/rosie/vision/persons',10)
follow_client=server.create_client(FollowPerson,'/rosie/vision/follow_person')
stop_client=server.create_client(StopFollowing,'/rosie/vision/stop_following')
def execute(handle):
    received_goals.append(handle.request)
    index=len(received_goals)
    start=time.monotonic()
    while rclpy.ok():
        if handle.is_cancel_requested:
            cancels.append(1)
            handle.canceled()
            return NavigateToPose.Result()
        if index < len(received_goals):
            handle.abort()
            return NavigateToPose.Result()
        if finite and time.monotonic()-start>.3:
            handle.succeed()
            return NavigateToPose.Result()
        time.sleep(.01)
def cancel(handle):return CancelResponse.ACCEPT
act=ActionServer(server,NavigateToPose,'/navigate_to_pose',execute_callback=execute,
                 cancel_callback=cancel,callback_group=ReentrantCallbackGroup())
executor=MultiThreadedExecutor(num_threads=4)
for n in (node,server):executor.add_node(n)
thread=threading.Thread(target=executor.spin,daemon=True)
thread.start()
tf=TransformStamped()
tf.header.frame_id='map';tf.child_frame_id='base_link';tf.transform.rotation.w=1.
node.tf_buffer.set_transform_static(tf,'probe')
# Exercise actual selection -> TF -> navigation, not just the backend.
position=[3.0,0.0]
feed=[True]
identity=[72, True]
identity_state=['confirmed']
malformed=[False]
publish_frames=[True]
image_age=[0]
valid_depth=[True]
depth_status=['valid']
tracking_reacquired=[False]
def observe():
    if not publish_frames[0]:
        return
    stamp=node.get_clock().now().to_msg()
    stamp.sec-=image_age[0]
    face=dict(frame_id='map', stamp=dict(sec=stamp.sec,nanosec=stamp.nanosec),
              width=640,height=480,pixel=dict(x=320.,y=100.),
              depth_m=2.,xyz=dict(x=0.,y=-.3,z=2.)) if identity[1] else None
    people=[dict(track_id=identity[0], name='Caio' if identity[1] else None, identified=identity[1],
                 identity_state=identity_state[0],
                 tracking_state='stable', tracking_reacquired=tracking_reacquired[0],
                 depth_status=depth_status[0],
                 face=face, distance_m=position[0],
                 xyz=dict(x=position[0], y=position[1], z=1.) if valid_depth[0] else None)] if feed[0] else []
    people_pub.publish(String(data='{' if malformed[0] else json.dumps(dict(frame_id='map',
        stamp=dict(sec=stamp.sec,nanosec=stamp.nanosec), persons=people))))
server.create_timer(.1,observe)
def wait(predicate,timeout=6):
    end=time.monotonic()+timeout
    while not predicate() and time.monotonic()<end:time.sleep(.02)
    assert predicate(),(node.navigation.state,node.navigation.fault)
try:
    assert follow_client.wait_for_service(timeout_sec=5.)
    future=follow_client.call_async(FollowPerson.Request(name='Caio'))
    wait(future.done)
    assert future.result().success
    wait(lambda:len(received_goals)==1)
    wait(lambda:eyes and eyes[-1]['valid'] and eyes[-1]['track_id']==72)
    assert eyes[-1]['position_valid'] and eyes[-1]['pixel']==dict(x=320.,y=100.)
    position[0]=4.
    wait(lambda:any(p.pose.position.x>2.5 for p in updates))
    wait(lambda:len(received_goals)>1)
    assert not cancels, 'Updating goals must not explicitly cancel'
    assert all(g.behavior_tree == '' for g in received_goals)
    time.sleep(.6)
    count=len(received_goals)
    time.sleep(.5)
    assert len(received_goals)==count, 'Stationary target must not resend goals'
    assert not node.navigation.fault, 'Preempted result must not fault new goal'
    # Face may vanish while the body ID remains visible: keep the action.
    identity[1]=False
    time.sleep(.5)
    assert node.selection.usable_id == 72 and not cancels
    assert node.navigation.handle is not None
    wait(lambda:not eyes[-1]['valid'])
    # A verified short body gap resumes on the same ID without another face.
    feed[0]=False
    wait(lambda:node.selection.usable_id == -1)
    tracking_reacquired[0]=True
    feed[0]=True
    wait(lambda:node.selection.usable_id == 72 and node.navigation.point is not None)
    tracking_reacquired[0]=False
    assert not identity[1] and not eyes[-1]['valid'] and not cancels
    # A rejected depth keeps selection but cannot become a new Nav2 position.
    depth_status[0]='depth_jump'
    wait(lambda:node.navigation.point is None)
    assert node.selection.usable_id == 72
    depth_status[0]='valid'
    wait(lambda:node.navigation.point is not None)
    # Crossing: same numeric ID stays visible but perception distrusts identity.
    identity_state[0]='uncertain'
    wait(lambda:node.navigation.state=='GOING_TO_LAST_GOAL' and node.selection.usable_id == -1)
    assert not cancels
    count=len(received_goals)
    identity[1]=True  # Even a contradictory old name must not bypass uncertainty.
    time.sleep(.5)
    assert len(received_goals)==count and node.selection.usable_id == -1
    assert not eyes[-1]['valid']
    identity_state[0]='confirmed'
    position[0]=5.
    wait(lambda:len(received_goals)>count and node.selection.usable_id == 72)
    feed[0]=False
    wait(lambda:node.navigation.state=='GOING_TO_LAST_GOAL')
    assert node.navigation.point is None
    assert not cancels
    finite=True
    wait(lambda:node.navigation.state=='WAITING_REACQUISITION')
    count=len(received_goals)
    time.sleep(.4)
    assert len(received_goals)==count
    finite=False
    identity[:]=[91, False]
    feed[0]=True
    time.sleep(.5)
    assert len(received_goals)==count and node.selection.usable_id == -1
    identity[1]=True
    position[0]=6.
    wait(lambda:node.selection.selected_id == 91 and len(received_goals)>count)
    wait(lambda:eyes[-1]['valid'] and eyes[-1]['track_id']==91)
    assert not node.navigation.fault
    # Invalid input/depth/image and a stopped stream freeze updates, never cancel.
    for flag, value in ((malformed,True), (valid_depth,False), (image_age,3), (publish_frames,False)):
        flag[0]=value
        wait(lambda:node.navigation.state=='GOING_TO_LAST_GOAL')
        frozen=node.navigation.last_sent
        count=len(received_goals)
        time.sleep(.3)
        assert not cancels and len(received_goals)==count and node.navigation.last_sent==frozen
        if flag is not valid_depth:
            wait(lambda:not eyes[-1]['valid'])
        flag[0]=not value if isinstance(value,bool) else 0
        wait(lambda:node.navigation.point is not None)
    # Static TF caches may survive clear(); request a genuinely missing frame.
    saved_base=node.navigation.base_frame
    node.navigation.base_frame='missing_base_for_probe'
    wait(lambda:node.navigation.state=='GOING_TO_LAST_GOAL')
    frozen=node.navigation.last_sent
    count=len(received_goals)
    time.sleep(.3)
    assert not cancels and len(received_goals)==count and node.navigation.last_sent==frozen
    node.navigation.base_frame=saved_base
    wait(lambda:node.navigation.point is not None)
    publish_frames[0]=False
    wait(lambda:node.navigation.state=='GOING_TO_LAST_GOAL')
    future=stop_client.call_async(StopFollowing.Request())
    wait(future.done)
    assert future.result().success
    wait(lambda:not node.navigation.canceling and node.navigation.handle is None)
    assert cancels and not eyes[-1]['valid']
    count=len(received_goals)
    publish_frames[0]=True
    time.sleep(.4)
    assert len(received_goals)==count and node.selection.usable_id == -1
    print('PASS: ROS services/topics; same ID resumes after short gap without face; depth rejection preserves selection; crossing requires confirmation; new named ID resumes; malformed/stale inputs hold goal; StopFollowing cancels.')

finally:
    feed[0]=False
    publish_frames[0]=False
    node.navigation.stop()
    time.sleep(.2)
    executor.shutdown(timeout_sec=2)
    for n in (node,server):n.destroy_node()
    rclpy.shutdown()
    thread.join(timeout=2)
