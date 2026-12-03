#!/usr/bin/env python3
"""
arm_sequence
------------
Sequencias fixas de angulos dos bracos (graus do MOTOR, como no Monitor Serial), pedidas
pela interacao. Pedido do Joao em 2026-11-28 (a cesta com os dois bracos); desde
2026-11-29 uma action para cada passo da cesta (antes era uma so, a ArmSequence, com o nome):

  /rosie/manipulation/pick_basket     (PickBasket)     abre os bracos e pede a cesta
  /rosie/manipulation/close_basket    (CloseBasket)    fecha os bracos em volta da cesta
  /rosie/manipulation/release_basket  (ReleaseBasket)  solta a cesta
    goal      vazio (cada action roda a sequencia de mesmo nome do config/arm_sequences.yaml)
    feedback  step "3/6", command (o passo), message
    result    success, error_code ("" | busy | bridge_not_running | shoulders_locked |
              canceled), message
    cancelar  para o braco onde ele esta (/rosie/arm/hold)
    as tres dividem o braco: com uma rodando, um goal de qualquer uma e recusado

Os comandos sao SEGUIDOS COMO ESTAO: vao direto para o Arduino pela ponte (/rosie/arm/raw),
sem MoveIt, sem conferir colisao e sem os limites do modelo do braco. So vale o limite do
proprio firmware (min/max do yaml da ponte = LIM - 1: passar do LIM trava a junta). Cada
passo espera os motores chegarem; se um nao chegar (bateu, pesado), espera parar e segue
para o proximo passo mesmo assim (so avisa no log e no feedback).

  ros2 launch rosie_arm_bridge basket.launch.py     # ponte + arm_sequence (sem MoveIt)
  ros2 action send_goal -f /rosie/manipulation/pick_basket \\
      rosie_manipulation_interfaces/action/PickBasket "{}"

Parametros: config (both_arms), sequences (vazio = config/arm_sequences.yaml do pacote),
say_topic (/rosie/interaction/say), say_seconds_per_char (0.07: tempo estimado da fala, usado
so para um "say" esperar o anterior; a sequencia nao espera a ultima fala acabar), auto_enable (true: com os
ombros travados, o pedido libera sozinho, como o arm_jog enable; o Arduino SUPOE os ombros
no home, entao eles precisam estar la ao mandar o primeiro pedido).
"""
import os
import re
import threading
import time

import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger

from rosie_arm_bridge import protocol
from rosie_manipulation_interfaces.action import CloseBasket, PickBasket, ReleaseBasket

# action /rosie/manipulation/<nome> -> tipo; o nome e tambem o da sequencia no yaml
ACTIONS = {'pick_basket': PickBasket, 'close_basket': CloseBasket, 'release_basket': ReleaseBasket}

ITEM = re.compile(r'^j([de][1-8]):([av])(-?\d+(?:\.\d+)?)$', re.I)


class Failed(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def share(name):
    return os.path.join(get_package_share_directory('rosie_arm_bridge'), 'config', name)


class ArmSequenceNode(Node):
    def __init__(self):
        super().__init__('arm_sequence')
        self.declare_parameter('config', 'both_arms')
        self.declare_parameter('sequences', '')
        self.declare_parameter('say_topic', '/rosie/interaction/say')
        self.declare_parameter('say_seconds_per_char', 0.07)
        # ombros travados (sem ARM) no comeco de um pedido: libera sozinho, sem o arm_jog enable
        self.declare_parameter('auto_enable', True)

        path = self.get_parameter('config').value
        if os.sep not in path and not path.endswith('.yaml'):
            path = share(path + '.yaml')
        self.cfg = protocol.load(path)
        # "D2" -> (nome da junta no /joint_states, Motor)
        self.by_id = {m.id.upper(): (name, m) for name, m in self.cfg.motors.items()}
        for g in self.cfg.grippers:
            self.by_id[g.motor.id.upper()] = (g.joints[0], g.motor)

        seq_path = self.get_parameter('sequences').value or share('arm_sequences.yaml')
        with open(seq_path, encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
        self.speed = float(data.get('speed', 30.0))
        self.tolerance = float(data.get('tolerance', 3.0))
        self.sequences = {str(k): [str(s) for s in v] for k, v in (data.get('sequences') or {}).items()}
        for steps in self.sequences.values():
            for step in steps:
                self.parse(step)        # erro de digitacao aparece ja ao ligar
        missing = [n for n in ACTIONS if n not in self.sequences]
        if missing:
            raise ValueError(f'{seq_path}: faltam as sequencias ' + ', '.join(missing))

        cb = ReentrantCallbackGroup()
        self.positions = {}
        self.plock = threading.Lock()
        self.create_subscription(JointState, '/joint_states', self.on_states, 20, callback_group=cb)
        self.raw = self.create_publisher(String, '/rosie/arm/raw', 10)
        self.say_pub = self.create_publisher(String, self.get_parameter('say_topic').value, 10)
        self.status_cli = self.create_client(Trigger, '/rosie/arm/status', callback_group=cb)
        self.hold_cli = self.create_client(Trigger, '/rosie/arm/hold', callback_group=cb)
        self.enable_cli = self.create_client(Trigger, '/rosie/arm/enable', callback_group=cb)
        self.busy = threading.Lock()
        self.cancel_flag = threading.Event()
        self.feedback = None
        self.servers = [ActionServer(
            self, kind, '/rosie/manipulation/' + name,
            execute_callback=lambda gh, n=name, k=kind: self.execute(gh, n, k),
            goal_callback=lambda _g, n=name: self.on_goal(n),
            cancel_callback=lambda _r: CancelResponse.ACCEPT, callback_group=cb)
            for name, kind in ACTIONS.items()]
        self.get_logger().info('pronto: ' + ', '.join(
            f'/rosie/manipulation/{n} ({len(self.sequences[n])} passos)' for n in ACTIONS))

    # ---------- leitura ----------
    def on_states(self, msg):
        with self.plock:
            for n, p in zip(msg.name, msg.position):
                self.positions[n] = p

    def motor_now(self, i):
        name, motor = self.by_id[i]
        with self.plock:
            rad = self.positions.get(name)
        return None if rad is None else motor.to_motor(rad)

    # ---------- passos ----------
    def parse(self, step):
        """Texto de um passo -> partes: ('home',), ('wait', s), ('say', t), ('move', [(id, op, valor)])."""
        text = step.strip()
        low = text.lower()
        if low == 'home':
            return [('home',)]
        if low.startswith('say:'):
            return [('say', text[4:].strip())]
        m = re.match(r'^wait\s+(\d+(?:\.\d+)?)$', low)
        if m:
            return [('wait', float(m.group(1)))]
        parts, group = [], []
        for item in re.split(r'[;,]', text):
            item = item.strip().replace(' ', '')
            if not item:
                continue
            if item.lower() == 'wait':
                if group:
                    parts.append(('move', group))
                group = []
                continue
            m = ITEM.match(item)
            if not m or m.group(1).upper() not in self.by_id:
                raise ValueError(f'passo "{step}": nao entendi "{item}"')
            group.append((m.group(1).upper(), m.group(2).lower(), float(m.group(3))))
        if group:
            parts.append(('move', group))
        if not parts:
            raise ValueError(f'passo vazio: "{step}"')
        return parts

    def used(self, steps):
        ids = set()
        for step in steps:
            for part in self.parse(step):
                if part[0] == 'home':
                    ids |= {m.id.upper() for m in self.cfg.motors.values()}
                elif part[0] == 'move':
                    ids |= {i for i, _op, _v in part[1]}
        return ids

    def check_bridge(self, steps):
        """Antes de mexer: a ponte ligada e os ombros liberados (sem isso nada se mexe)."""
        if self.raw.get_subscription_count() == 0 or not self.status_cli.wait_for_service(timeout_sec=2.0):
            raise Failed('bridge_not_running', 'a ponte do braco (arm_bridge) nao esta rodando')
        used = self.used(steps)
        status = self.call(self.status_cli, 8.0)
        text = status.message if status else ''
        if {i.upper() for i in self.cfg.needs_enable} & used and 'liberados: NAO' in text:
            if not self.get_parameter('auto_enable').value:
                raise Failed('shoulders_locked', 'ombros sem ARM: confira a posicao inicial e rode '
                             '"ros2 run rosie_arm_bridge arm_jog --config both_arms enable"')
            # o Arduino passa a SUPOR os ombros no home: fora dele, eles pulam para la
            self.note('ombros travados: liberando sozinho (o Arduino supoe os ombros no home)')
            res = self.call(self.enable_cli, 15.0)
            if res is None or not res.success:
                raise Failed('shoulders_locked', 'nao consegui liberar os ombros: '
                             + (res.message if res else 'a ponte nao respondeu'))
        m = re.search(r'sem posicao[^:]*: (.*)', text)
        lost = {s.strip()[1:].upper() for s in m.group(1).split(',')} & used if m else set()
        if lost:
            self.note('sem posicao de ' + ', '.join(f'J{i}' for i in sorted(lost)) +
                      ': o Arduino recusa mexer esses motores; seguindo com os outros')

    def call(self, cli, timeout):
        future = cli.call_async(Trigger.Request())
        end = time.time() + timeout
        while not future.done() and time.time() < end:
            time.sleep(0.05)
        return future.result() if future.done() else None

    def note(self, text):
        self.get_logger().warn(text)
        if self.feedback:
            self.feedback(None, None, text)

    def send(self, targets):
        """targets {id: (graus, graus/s)} -> linhas "JD2:V30.0,JD2:A40.0,..." no /rosie/arm/raw."""
        items = []
        for i, (deg, speed) in targets.items():
            _name, motor = self.by_id[i]
            if motor.clamp(deg) != deg:
                self.note(f'J{i}:A{deg:g} passa do limite do Arduino ({motor.min:g} a {motor.max:g}): '
                          f'mandando {motor.clamp(deg):g}')
                deg = motor.clamp(deg)
            speed = min(max(speed, self.cfg.min_speed), self.cfg.max_speed)
            items.append(f'J{i}:V{speed:.1f},J{i}:A{deg:.1f}')
            targets[i] = (deg, speed)
        room = (self.cfg.max_line or 110) - len(self.cfg.ack_tail())
        line = ''
        for item in items:
            if line and len(line) + 1 + len(item) > room:
                self.raw.publish(String(data=line))
                line = ''
            line = f'{line},{item}' if line else item
        if line:
            self.raw.publish(String(data=line))

    def move(self, targets):
        """Manda e espera chegar; se algum parar antes, segue mesmo assim (so avisa)."""
        start = {i: self.motor_now(i) for i in targets}
        self.send(targets)
        dist = [abs(deg - start[i]) / speed for i, (deg, speed) in targets.items() if start[i] is not None]
        deadline = time.time() + (max(dist) if dist else 0.0) + 8.0
        best = {i: float('inf') for i in targets}
        progress = time.time()
        while True:
            self.check_cancel()
            err = {}
            for i, (deg, _s) in targets.items():
                now = self.motor_now(i)
                if now is None:
                    continue
                err[i] = abs(deg - now)
                if err[i] < best[i] - 0.3:
                    best[i], progress = err[i], time.time()
            late = {i: e for i, e in err.items() if e > self.tolerance}
            if not late:
                return
            if time.time() - progress > 2.0 or time.time() > deadline:
                self.note('seguindo sem chegar: ' + ', '.join(f'J{i} faltou {e:.1f} graus' for i, e in late.items()))
                return
            time.sleep(0.05)

    def check_cancel(self):
        if self.cancel_flag.is_set():
            raise Failed('canceled', 'cancelado')

    def sleep(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.check_cancel()
            time.sleep(0.05)

    def run(self, name):
        steps = self.sequences[name]
        self.check_bridge(steps)
        speeds = {}
        speech_end = 0.0      # quando a ultima fala deve acabar (so outro "say" espera por ela)
        for n, step in enumerate(steps, 1):
            self.get_logger().info(f'{name} {n}/{len(steps)}: {step}')
            if self.feedback:
                self.feedback(f'{n}/{len(steps)}', step, '')
            for part in self.parse(step):
                self.check_cancel()
                if part[0] == 'home':
                    self.move({m.id.upper(): (m.zero, speeds.get(m.id.upper(), self.speed))
                               for m in self.cfg.motors.values()})
                elif part[0] == 'wait':
                    self.sleep(part[1])
                elif part[0] == 'say':
                    # espera so a fala anterior (para nao falar por cima); a ultima nao segura o fim
                    self.sleep(speech_end - time.time())
                    self.say_pub.publish(String(data=part[1]))
                    speech_end = time.time() + 1.0 + len(part[1]) * self.get_parameter('say_seconds_per_char').value
                else:
                    targets = {}
                    for i, op, value in part[1]:
                        if op == 'v':
                            speeds[i] = value
                        else:
                            targets[i] = (value, speeds.get(i, self.speed))
                    if targets:
                        self.move(targets)

    # ---------- action ----------
    def on_goal(self, name):
        if self.busy.locked():
            self.get_logger().warn(f'pedido "{name}" recusado: outra sequencia esta rodando')
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def execute(self, gh, name, kind):
        result = kind.Result()
        if not self.busy.acquire(blocking=False):
            result.error_code, result.message = 'busy', 'outra sequencia esta rodando'
            gh.abort()
            return result
        self.cancel_flag.clear()
        done = threading.Event()

        def watch():        # cancelamento pedido pelo cliente
            while not done.is_set():
                if gh.is_cancel_requested:
                    self.cancel_flag.set()
                    return
                time.sleep(0.05)
        threading.Thread(target=watch, daemon=True).start()
        last = {'step': '', 'command': ''}

        def feedback(step, command, message):
            if step is not None:
                last['step'], last['command'] = step, command
            fb = kind.Feedback()
            fb.step, fb.command, fb.message = last['step'], last['command'], message
            gh.publish_feedback(fb)
        self.feedback = feedback
        try:
            self.run(name)
            result.success, result.message = True, f'{name}: concluida'
        except Failed as e:
            result.error_code, result.message = e.code, f'{name}: {e}'
        finally:
            done.set()
            self.feedback = None
            if result.error_code == 'canceled' and self.hold_cli.service_is_ready():
                self.call(self.hold_cli, 3.0)       # para onde esta
            self.busy.release()
        self.get_logger().info(result.message if result.success
                               else f'falhou ({result.error_code}): {result.message}')
        if result.error_code == 'canceled':
            gh.canceled()
        elif result.success:
            gh.succeed()
        else:
            gh.abort()
        return result


def main():
    rclpy.init()
    node = ArmSequenceNode()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
