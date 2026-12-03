"""Near alignment via standard Nav2, isolated from robot domain."""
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
from geometry_msgs.msg import PointStamped, TransformStamped, PoseStamped, Twist
from nav2_msgs.action import NavigateToPose
from follow_person_node import FollowPersonNode

rclpy.init()
node=FollowPersonNode()
node.set_parameters([Parameter('navigation_enabled',value=True)])
server=Node('bt_navigator')
controller=Node('controller_server')
idle_pub=controller.create_publisher(Twist, '/cmd_vel', 10)
commands=[]
controller.create_subscription(Twist, '/cmd_vel', commands.append, 10)
received_goals=[]
updates=[]
cancels=[]
finite=False
server.create_subscription(PoseStamped,'/rosie/navigation/approach_goal',updates.append,10)
def execute(handle):
    received_goals.append(handle.request)
    index=len(received_goals)
    start=time.monotonic()
    while rclpy.ok():
        if handle.is_cancel_requested:
            time.sleep(.3)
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
for n in (node,server,controller):executor.add_node(n)
thread=threading.Thread(target=executor.spin,daemon=True)
thread.start()
tf=TransformStamped()
tf.header.frame_id='map';tf.child_frame_id='base_link';tf.transform.rotation.w=1.
node.tf_buffer.set_transform_static(tf,'probe')
# Exercise actual selection -> TF -> navigation, not just the backend.
position=[3.0,0.0]
feed=[True]
identity=[1, True]
node.follow(FollowPerson.Request(name='Ricardo'), FollowPerson.Response())
def observe():
    stamp=node.get_clock().now().to_msg()
    people=[dict(track_id=identity[0], name='Ricardo', identified=identity[1],
                 center=dict(x=550), distance_m=position[0], xyz=dict(x=position[0], y=position[1], z=1.))] if feed[0] else []
    node.observe(String(data=json.dumps(dict(width=640, frame_id='map',
        stamp=dict(sec=stamp.sec,nanosec=stamp.nanosec), persons=people))))
node.create_timer(.1,observe)
def wait(predicate,timeout=6):
    end=time.monotonic()+timeout
    while not predicate() and time.monotonic()<end:time.sleep(.02)
    assert predicate(),(node.navigation.state,node.navigation.fault)
try:
    wait(lambda:len(received_goals)==1)
    position[:]=[.5,.5]
    wait(lambda:node.navigation.filter.near and len(received_goals)>1)
    wait(lambda:received_goals[-1].pose.pose.orientation.z > .2)
    goal=received_goals[-1].pose.pose
    assert goal.position.x == 0 and goal.position.y == 0
    assert not commands and not cancels, 'Near alignment must use Nav2 only'
    # Simulate reaching the yaw goal. Moving sideways must send another yaw goal.
    finite=True
    wait(lambda:node.navigation.handle is None)
    count=len(received_goals)
    position[:]=[0.,.8]
    wait(lambda:len(received_goals)>count)
    wait(lambda:received_goals[-1].pose.pose.orientation.z > .6)
    goal=received_goals[-1].pose.pose
    assert goal.position.x == 0 and goal.position.y == 0
    assert not commands and not cancels
    position[:]=[1.2,0.]
    time.sleep(.4)
    assert node.navigation.filter.near
    position[:]=[2.,0.]
    wait(lambda:not node.navigation.filter.near and received_goals[-1].pose.pose.position.x > .5)
    assert not commands
    node.stop_following(StopFollowing.Request(), StopFollowing.Response())
    wait(lambda:not node.navigation.canceling and node.navigation.handle is None)
    count=len(received_goals)
    time.sleep(.4)
    assert len(received_goals)==count
    print('PASS: far approach, near goal at base XY, lateral yaw updates after success, hysteresis, return far, no direct cmd_vel, stop.')

finally:
    feed[0]=False
    node.navigation.stop()
    time.sleep(.2)
    executor.shutdown(timeout_sec=2)
    for n in (node,server,controller):n.destroy_node()
    rclpy.shutdown()
    thread.join(timeout=2)
