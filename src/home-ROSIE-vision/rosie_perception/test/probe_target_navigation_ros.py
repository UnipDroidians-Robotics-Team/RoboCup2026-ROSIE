"""ROS action test with simulated Nav2, isolated from robot domain."""
import os
if os.environ.get('ROS_DOMAIN_ID') != '89' or os.environ.get('ROS_LOCALHOST_ONLY') != '1':
    raise RuntimeError('Use isolated domain 89 and localhost only')
import sys,time,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rosie_perception'))
import rclpy
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.action import ActionServer, CancelResponse, GoalResponse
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
finite=False
accept_delay=[0.]
awaiting_acceptance=threading.Event()
server.create_subscription(PoseStamped,'/rosie/navigation/approach_goal',updates.append,10)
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
def accept(request):
    if accept_delay[0]:
        awaiting_acceptance.set()
        time.sleep(accept_delay[0])
    return GoalResponse.ACCEPT
act=ActionServer(server,NavigateToPose,'/navigate_to_pose',execute_callback=execute,
                 cancel_callback=cancel,goal_callback=accept,callback_group=ReentrantCallbackGroup())
executor=MultiThreadedExecutor(num_threads=4)
for n in (node,server):executor.add_node(n)
thread=threading.Thread(target=executor.spin,daemon=True)
thread.start()
tf=TransformStamped()
tf.header.frame_id='map';tf.child_frame_id='base_link';tf.transform.rotation.w=1.
node.tf_buffer.set_transform_static(tf,'probe')
# Drive the backend on the node's own executor to avoid cross-thread mutation.
position=[3.0,0.0]
feed=[True]
def observe():
    if feed[0]:
        p=PointStamped();p.header.frame_id='map';p.header.stamp=node.get_clock().now().to_msg()
        p.point.x,p.point.y=position
        node.navigation.update(p,p.header.stamp)
node.create_timer(.1,observe)
# Isolate backend: the person-position timer would otherwise clear this synthetic target.
node.update_position=lambda:None
# The existing bound timer must be canceled (first timer created in constructor).
node.timers.__iter__().__next__().cancel()
def wait(predicate,timeout=6):
    end=time.monotonic()+timeout
    while not predicate() and time.monotonic()<end:time.sleep(.02)
    assert predicate(),(node.navigation.state,node.navigation.fault)
try:
    wait(lambda:len(received_goals)==1)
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
    feed[0]=False
    frozen=node.navigation.last_sent
    wait(lambda:node.navigation.state=='GOING_TO_LAST_GOAL')
    assert node.navigation.point is None
    assert not cancels and node.navigation.last_sent==frozen
    # Even a moving base cannot recompute the frozen stand-off destination.
    tf.transform.translation.x=1.
    node.tf_buffer.set_transform_static(tf,'probe')
    time.sleep(.4)
    assert len(received_goals)==count and not cancels
    assert node.navigation.last_sent==frozen
    finite=True
    wait(lambda:node.navigation.state=='WAITING_REACQUISITION')
    time.sleep(.4)
    assert len(received_goals)==count and not cancels
    # Reacquisition updates again; explicit stop still cancels.
    finite=False
    position[0]=5.
    feed[0]=True
    wait(lambda:len(received_goals)>count)
    feed[0]=False
    node.navigation.stop()
    wait(lambda:len(cancels)==1 and not node.navigation.canceling)
    # Finite approach for an object is reusable through the same backend.
    finite=True
    node.navigation.reset(tracking=False)
    feed[0]=True
    wait(lambda:node.navigation.completed)
    count=len(received_goals)
    time.sleep(.4)
    assert len(received_goals)==count
    # A disappearance while Nav2 is still accepting must keep that pending goal.
    finite=False
    accept_delay[0]=.5
    node.navigation.reset()
    position[0]=6.
    feed[0]=True
    wait(awaiting_acceptance.is_set)
    feed[0]=False
    node.navigation.lose_target()
    wait(lambda:node.navigation.pending is None and node.navigation.handle is not None)
    assert len(cancels)==1
    node.navigation.stop()
    wait(lambda:len(cancels)==2 and not node.navigation.canceling)
    # Conversely an explicit stop during acceptance must cancel on acceptance.
    awaiting_acceptance.clear()
    node.navigation.reset()
    position[0]=7.
    feed[0]=True
    wait(awaiting_acceptance.is_set)
    feed[0]=False
    node.navigation.stop()
    wait(lambda:len(cancels)==3 and not node.navigation.canceling)
    assert node.navigation.handle is None and node.navigation.last_sent is None
    print('PASS: Nav2 preemption, jitter, old-result isolation, lost target retains exact goal, arrival waits, reacquisition, explicit stop (including pending acceptance), finite approach.')
finally:
    feed[0]=False
    node.navigation.stop()
    time.sleep(.2)
    executor.shutdown(timeout_sec=2)
    for n in (node,server):n.destroy_node()
    rclpy.shutdown()
    thread.join(timeout=2)
