#!/usr/bin/env python3
"""Live motion test: approach -> fictitious order -> return to initial map pose.

Does not use speech recognition/LLM or create real restaurant orders.
"""
import argparse
import copy
from datetime import datetime, timezone
import fcntl
import json
import math
import os
from pathlib import Path
import signal
import sys
import time
import uuid

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions
from rclpy.time import Time
from rclpy.utilities import remove_ros_args
from action_msgs.msg import GoalStatus
from geometry_msgs.msg import PoseStamped
from nav2_msgs.action import NavigateToPose
from rosie_vision_interfaces.action import ApproachRaisedHand
from tf2_ros import Buffer, TransformListener, TransformException


class TestStopped(Exception):
    pass


class ActionFailed(RuntimeError):
    def __init__(self, name, result):
        self.code = getattr(result.result, 'code', str(result.status))
        self.selected_id = getattr(result.result, 'selected_id', -1)
        super().__init__(f'{name} falhou: {self.code}: {getattr(result.result, "message", "")}')


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clients', type=int, default=0, help='0 = sem limite (padrão); positivo = teste finito.')
    parser.add_argument('--order-seconds', type=float, default=5., help='Tempo para simular a anotação.')
    parser.add_argument('--approach-timeout', type=float, default=120.)
    parser.add_argument('--return-timeout', type=float, default=120.)
    parser.add_argument('--startup-timeout', type=float, default=60.)
    parser.add_argument('--distance', type=float, default=1.)
    parser.add_argument('--global-frame', default='map')
    parser.add_argument('--base-frame', default='base_link')
    parser.add_argument('--log-dir', type=Path,
                        default=Path.home()/'.local/share/rosie_restaurant_test')
    args = parser.parse_args(argv)
    if not 0 <= args.clients <= 100:
        parser.error('--clients deve estar entre 0 (sem limite) e 100.')
    if not math.isfinite(args.order_seconds) or not 0 <= args.order_seconds <= 300:
        parser.error('--order-seconds deve estar entre 0 e 300.')
    if not all(math.isfinite(v) and 0 < v <= 3600 for v in
               (args.approach_timeout, args.return_timeout, args.startup_timeout)):
        parser.error('Timeouts devem ser positivos e de no máximo 3600 s.')
    if not math.isfinite(args.distance) or not .3 <= args.distance <= 5:
        parser.error('--distance deve estar entre 0.3 e 5 m.')
    if not args.global_frame.strip() or not args.base_frame.strip():
        parser.error('Frames não podem ser vazios.')
    return args


def initial_pose(transform, frame, now_seconds, max_age=3.):
    stamp = transform.header.stamp.sec + transform.header.stamp.nanosec/1e9
    if stamp and not -.1 <= now_seconds-stamp <= max_age:
        raise ValueError('TF da base desatualizado.')
    t, q = transform.transform.translation, transform.transform.rotation
    values = (t.x, t.y, t.z, q.x, q.y, q.z, q.w)
    if not all(math.isfinite(v) for v in values):
        raise ValueError('TF da base contém valores inválidos.')
    norm = math.sqrt(q.x*q.x+q.y*q.y+q.z*q.z+q.w*q.w)
    if abs(norm-1.) > .01:
        raise ValueError('Orientação inicial inválida.')
    yaw = math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
    pose = PoseStamped()
    pose.header.frame_id = frame
    pose.pose.position.x, pose.pose.position.y = t.x, t.y
    pose.pose.orientation.z, pose.pose.orientation.w = math.sin(yaw/2), math.cos(yaw/2)
    return pose


def pose_record(pose):
    p, q = pose.pose.position, pose.pose.orientation
    return dict(frame=pose.header.frame_id, x=p.x, y=p.y, qz=q.z, qw=q.w)


class RestaurantTest(Node):
    def __init__(self, args, journal):
        super().__init__('restaurant_test')
        self.args, self.journal = args, journal
        self.cancel_requested = False
        self.active = None
        self.stop_unconfirmed = False
        self.last_feedback = None
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.approach = ActionClient(self, ApproachRaisedHand, '/rosie/vision/approach_raised_hand')
        self.return_client = ActionClient(self, NavigateToPose, '/navigate_to_pose')

    def record(self, event, **data):
        self.journal.write(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(),
            event=event, simulated_order=True, **data), ensure_ascii=False, allow_nan=False)+'\n')
        self.journal.flush()
        os.fsync(self.journal.fileno())

    def spin(self):
        rclpy.spin_once(self, timeout_sec=.05)

    def check_stop(self):
        if self.cancel_requested or not rclpy.ok():
            raise TestStopped('Teste interrompido pelo operador.')

    def wait(self, future, seconds, *, interruptible=True):
        deadline = time.monotonic()+seconds
        while not future.done():
            if interruptible:
                self.check_stop()
            if time.monotonic() >= deadline:
                raise TimeoutError('Tempo esgotado aguardando resposta da action.')
            self.spin()
        if interruptible:
            self.check_stop()
        return future.result()

    def wait_server(self, client, name):
        deadline = time.monotonic()+self.args.startup_timeout
        while not client.server_is_ready():
            self.check_stop()
            if time.monotonic() >= deadline:
                raise RuntimeError(f'Action {name} indisponível. Confira percepção, Nav2 e ROS_DOMAIN_ID.')
            self.spin()

    def capture_start(self):
        deadline = time.monotonic()+self.args.startup_timeout
        error = 'TF ausente'
        while time.monotonic() < deadline:
            self.check_stop()
            try:
                transform = self.tf_buffer.lookup_transform(self.args.global_frame, self.args.base_frame, Time())
                return initial_pose(transform, self.args.global_frame, self.get_clock().now().nanoseconds/1e9)
            except (TransformException, ValueError) as exc:
                error = str(exc)
            self.spin()
        raise RuntimeError(f'Não foi possível guardar o ponto inicial: {error}')

    def feedback(self, msg):
        data = msg.feedback
        state = (data.state, data.selected_id)
        if state != self.last_feedback:
            self.get_logger().info(f'{data.state}: ID {data.selected_id}; {data.message}')
            self.last_feedback = state

    def run_goal(self, client, goal, name, seconds, *, approach=False):
        self.check_stop()
        self.wait_server(client, name)
        self.last_feedback = None
        self.active = dict(name=name, acceptance=None, handle=None, result=None)
        future = client.send_goal_async(goal, feedback_callback=self.feedback if approach else None)
        self.active['acceptance'] = future
        handle = self.wait(future, 10.)
        self.active['handle'] = handle
        if not handle.accepted:
            self.active = None
            raise RuntimeError(f'{name} recusada. Verifique se existe outra tarefa ativa e a configuração do launch.')
        self.active['result'] = handle.get_result_async()
        result = self.wait(self.active['result'], seconds+10. if approach else seconds)
        self.active = None  # A terminal result arrived; no other goal is silently started on failure.
        if result.status != GoalStatus.STATUS_SUCCEEDED or (approach and not result.result.success):
            code = getattr(result.result, 'code', str(result.status))
            self.stop_unconfirmed = code == 'STOP_UNCONFIRMED'
            raise ActionFailed(name, result)
        return result.result

    def cancel_active(self):
        """Wait for late acceptance, cancel only our goal, then await its terminal result."""
        active = self.active
        if active is None:
            return not self.stop_unconfirmed
        try:
            handle = active['handle']
            if handle is None:
                if active['acceptance'] is None:
                    return False  # Send failed with unknown transport outcome.
                handle = self.wait(active['acceptance'], 10., interruptible=False)
            if not handle.accepted:
                self.active = None
                return True
            result_future = active['result'] or handle.get_result_async()
            if not result_future.done():
                cancel = handle.cancel_goal_async()
                # A refusal can race completion: the terminal result is authoritative.
                self.wait(cancel, 5., interruptible=False)
            result = self.wait(result_future, 10., interruptible=False)
            confirmed = (result.status in (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED,
                                           GoalStatus.STATUS_ABORTED)
                         and getattr(result.result, 'code', '') != 'STOP_UNCONFIRMED')
            if confirmed:
                self.active = None
            return confirmed
        except Exception as exc:
            self.get_logger().error(f'Não foi possível confirmar o cancelamento: {exc}')
            return False

    def simulate_order(self, visit, result):
        self.get_logger().info(f'Cliente {visit}: simulando anotação por {self.args.order_seconds:g} s.')
        deadline = time.monotonic()+self.args.order_seconds
        while time.monotonic() < deadline:
            self.check_stop()
            self.spin()
        self.check_stop()
        # Explicitly fictional: never calls the real order service/LLM or speaks for a client.
        items = [dict(item='água', quantity=1), dict(item='sanduíche', quantity=1)]
        self.record('order_simulated', visit=visit, track_id=result.selected_id, items=items)
        self.get_logger().info(f'Pedido FICTÍCIO {visit} salvo: 1 água e 1 sanduíche.')

    def run(self):
        self.wait_server(self.approach, 'ApproachRaisedHand')
        self.wait_server(self.return_client, 'NavigateToPose')
        start = self.capture_start()
        self.record('test_started', clients=self.args.clients, start_pose=pose_record(start))
        self.get_logger().info(f'Ponto de retorno guardado: {pose_record(start)}')
        visit = 1
        while self.args.clients == 0 or visit <= self.args.clients:
            self.check_stop()
            total = str(self.args.clients) if self.args.clients else 'sem limite'
            self.get_logger().info(f'Atendimento {visit}/{total}: próximo cliente pode levantar a mão.')
            self.record('waiting_client', visit=visit)
            try:
                result = self.run_goal(self.approach, ApproachRaisedHand.Goal(
                    timeout_seconds=self.args.approach_timeout, distance=self.args.distance),
                    'ApproachRaisedHand', self.args.approach_timeout, approach=True)
            except ActionFailed as exc:
                if self.args.clients == 0 and exc.code == 'TIMEOUT' and exc.selected_id < 0:
                    self.record('waiting_client_renewed', visit=visit)
                    continue  # An empty restaurant is not a failed attendance.
                raise
            self.record('client_reached', visit=visit, track_id=result.selected_id,
                        distance=result.final_distance)
            self.simulate_order(visit, result)
            self.check_stop()
            self.get_logger().info(f'Atendimento {visit}: voltando ao ponto inicial.')
            goal = NavigateToPose.Goal()
            goal.pose = copy.deepcopy(start)
            goal.pose.header.stamp = self.get_clock().now().to_msg()
            self.record('return_started', visit=visit)
            self.run_goal(self.return_client, goal, 'Retorno à base', self.args.return_timeout)
            self.record('returned_to_start', visit=visit)
            visit += 1
        self.record('test_completed', clients=self.args.clients)
        self.get_logger().info('Teste concluído. Rosie no ponto inicial; nenhum novo atendimento armado.')


def main(argv=None):
    raw = sys.argv if argv is None else [sys.argv[0], *argv]
    args = options(remove_ros_args(args=raw)[1:])
    # Prevent two copies on this host from preempting each other's return goals.
    lock = open(f'/tmp/rosie_restaurant_test_{os.environ.get("ROS_DOMAIN_ID", "0")}.lock', 'a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        print('Já existe um restaurant_test neste computador/domínio.', file=sys.stderr)
        return 1
    args.log_dir.mkdir(parents=True, exist_ok=True)
    path = args.log_dir / (datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8]+'.jsonl')
    node = None
    rclpy.init(args=raw, signal_handler_options=SignalHandlerOptions.NO)
    previous_signals = {}
    with path.open('x', encoding='utf-8') as journal:
        try:
            node = RestaurantTest(args, journal)
            for signum in (signal.SIGINT, signal.SIGTERM):
                previous_signals[signum] = signal.signal(
                    signum, lambda *_: setattr(node, 'cancel_requested', True))
            node.get_logger().info(f'Pedidos fictícios e progresso: {path}')
            node.run()
            return 0
        except Exception as exc:
            if node is not None:
                if node.active is not None:
                    node.get_logger().info('Interrompendo teste; aguardando encerramento da action ativa.')
                confirmed = node.cancel_active()
                node.get_logger().error(str(exc))
                if not confirmed:
                    node.get_logger().error('PARADA NÃO CONFIRMADA. Verifique o robô; não inicie outro ciclo.')
                try:
                    node.record('test_stopped' if isinstance(exc, TestStopped) else 'test_failed',
                                reason=str(exc), cancellation_confirmed=confirmed)
                except OSError:
                    pass
            else:
                print(str(exc), file=sys.stderr)
            return 130 if isinstance(exc, TestStopped) else 1
        finally:
            for signum, handler in previous_signals.items():
                signal.signal(signum, handler)
            if node is not None:
                node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()
            lock.close()


if __name__ == '__main__':
    raise SystemExit(main())
