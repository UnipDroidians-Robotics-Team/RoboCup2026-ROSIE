#!/usr/bin/env python3
"""
arm_bridge
----------
Ponte entre o ROS 2 e o Arduino do braco direito real (firmware Braco8J_V3:
J1/J2 servos por PWM, sem leitura de posicao; J3..J8 servos Hiwonder, com
leitura; J8 e a mao).

  MoveIt --> /openarm_right_arm_controller/follow_joint_trajectory (acao)
         --> "J3:V10.0,J3:A115.0,...,J1:POS" na serial, uma linha por vez
  manipulation_server --> /openarm_right_gripper_controller/commands
         (forca em cada dedo, como no Gazebo) --> angulo do motor da mao
  Arduino --> posicao de cada motor ("J3: 115.0 graus ...") --> /joint_states

Usa os mesmos nomes do Gazebo: o MoveIt e o manipulation_server nao mudam.
O formato das linhas, os IDs e a conversao de angulo ficam no
config/right_arm.yaml (veja protocol.py).

Conversa em turnos (protocol.ack): o firmware perde caracteres do USB
enquanto fala com os servos, por isso uma linha so sai depois da resposta da
anterior. Uma thread (worker) cuida da serial: manda os comandos pendentes
(o mais novo de cada motor), pergunta as posicoes (poll_rate) e, sem a mao,
pergunta de vez em quando se ela foi montada (gripper.present: auto).

Para testes e calibracao:
  /rosie/arm/jog    (sensor_msgs/JointState): leva juntas (rad) ate o angulo; velocity (rad/s,
                    opcional) e a velocidade de cada uma; sem ela, motion.first_speed
  /rosie/arm/raw    (std_msgs/String): manda a linha como esta para o Arduino (sem limites!)
  /rosie/arm/hold   (std_srvs/Trigger): para o braco onde ele esta
  /rosie/arm/enable (std_srvs/Trigger): libera J1/J2 (manda protocol.enable; confira antes!)
  /rosie/arm/status (std_srvs/Trigger): STATUS do Arduino + resumo da ponte

Dois bracos no mesmo Arduino (config/both_arms.yaml, 2026-11-25): desde a
tarde de 2026-11-25 os dois se mexem (pedido do Joao). O esquerdo tem a acao
/openarm_left_arm_controller/follow_joint_trajectory (MoveIt, grupo left_arm)
e a garra em /openarm_left_gripper_controller/commands; jog, hold, correcao do
peso e leitura valem para os dois. Durante uma trajetoria so os motores dela
sao lidos (o outro braco espera). Uma trajetoria nova que usa juntas de outra
em andamento substitui a antiga; sem juntas em comum, as duas andam juntas.
Motor que nao responde (braco sem energia) so e perguntado de novo a cada
motion.unknown_poll_period segundos. A secao `passive` do yaml (braco so
lido, sem movimento) continua valendo para quem quiser usar.
"""
import collections
import math
import os
import re
import termios
import threading
import time

import numpy as np
import rclpy
import serial
from ament_index_python.packages import get_package_share_directory, PackageNotFoundError
from control_msgs.action import FollowJointTrajectory
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import Float64MultiArray, String
from std_srvs.srv import Trigger
from trajectory_msgs.msg import JointTrajectoryPoint

from rosie_arm_bridge import protocol


# rad: junta ate isso fora do limite no comeco de uma trajetoria (o MoveIt aceita
# ate 0,1 rad no start_state_max_bounds_error)
START_SLACK = 0.1


class MotorState:
    """Onde um motor esta (graus do motor) e o ultimo comando mandado."""

    def __init__(self, motor, start_rad, lo, hi):
        self.motor = motor
        self.lo, self.hi = sorted((motor.to_motor(lo), motor.to_motor(hi)))
        self.est = motor.to_motor(start_rad)   # posicao estimada (ou medida)
        self.target = self.est
        self.speed = 0.0
        self.sent = None                        # ultimo angulo mandado
        self.goal = None                        # ultimo angulo pedido (sem a correcao do peso)
        self.goal_at = 0.0
        self.bias = 0.0                         # graus mandados a mais para o motor chegar no pedido
        self.bias_at = 0.0
        self.still_ref = self.est               # para saber se o motor esta parado
        self.still_at = 0.0
        self.measured = None
        self.measured_at = 0.0
        self.measured_vel = 0.0                 # graus/s, pelas posicoes recebidas
        self.vel = 0.0                          # graus/s
        self.unknown = False                    # o Arduino disse que nao sabe onde ele esta

    def clamp(self, deg):
        return min(max(deg, self.lo), self.hi)


class GripState:
    """Uma garra (direita ou esquerda): o motor e o que ela esta fazendo."""

    def __init__(self, cfg, state):
        self.cfg = cfg               # protocol.Gripper
        self.s = state               # MotorState do motor da garra
        self.present = None          # None = ainda nao sei (present: auto)
        self.mode = 'rest'           # open | close | rest
        self.effort = 0.0
        self.contact = None          # onde o dedo parou no objeto (rad), com retorno de posicao
        self.still_since = None
        self.close_at = 0.0
        self.close_from = 0.0        # onde o dedo estava quando o fechar comecou (rad)
        self.next_probe = 0.0

    @property
    def name(self):
        return f'mao ({self.s.motor.id})'


class Job:
    """Linhas para o Arduino e as respostas (conversa em turnos)."""

    def __init__(self, lines, check=False, acks=None):
        self.lines = lines
        self.check = check      # conferir o angulo que o firmware entendeu
        self.acks = acks        # resposta que encerra cada linha (None = o ack do protocolo)
        self.reply = []
        self.done = threading.Event()


class ArmBridge(Node):
    def __init__(self):
        super().__init__('arm_bridge')
        self.declare_parameter('config', '')
        self.declare_parameter('port', '')            # vazio = o do yaml
        self.declare_parameter('dry_run', False)      # true = nao abre a serial (so mostra)
        self.declare_parameter('echo', False)         # mostra no log cada linha mandada e recebida
        self.declare_parameter('urdf', '')            # vazio = urdf/rosie_full.urdf do rosie_moveit_config
        self.declare_parameter('controller', 'openarm_right_arm_controller')
        self.declare_parameter('left_controller', 'openarm_left_arm_controller')
        self.declare_parameter('gripper_controller', '')   # vazio = o do yaml (gripper.controller)
        self.declare_parameter('publish_rate', 50.0)

        path = self.get_parameter('config').value or 'right_arm'
        if os.sep not in path and not path.endswith('.yaml'):
            # so o nome (right_arm, both_arms): o yaml do pacote
            path = os.path.join(get_package_share_directory('rosie_arm_bridge'), 'config', path + '.yaml')
        self.cfg = protocol.load(path)
        self.config_name = os.path.splitext(os.path.basename(path))[0]   # right_arm, both_arms...
        self.echo = self.get_parameter('echo').value
        limits = protocol.joint_limits(self.cfg, self.read_urdf_limits())

        start = self.cfg.initial
        self.motors = {}
        for name, motor in self.cfg.motors.items():
            lo, hi, _ = limits[name]
            self.motors[name] = MotorState(motor, start.get(name, 0.0), lo, hi)
        # garras: a do direito (gripper) e, com os dois bracos, a do esquerdo (left_gripper)
        self.grips = []
        for g in self.cfg.grippers:
            lo, hi, _ = limits[g.motor.name]
            self.grips.append(GripState(g, MotorState(g.motor, start.get(g.motor.name, g.closed), lo, hi)))
        # braco passivo (o esquerdo, desde 2026-11-25): so leitura, fora de self.motors.
        # Nada do que mexe o braco direito (trajetoria, hold, correcao do peso, jog) olha para ele.
        self.passive = {}
        if self.cfg.passive:
            for name, motor in self.cfg.passive.motors.items():
                lo, hi = motor.joint_limits()
                s = MotorState(motor, 0.0, lo, hi)
                s.next_poll = 0.0
                self.passive[name] = s
        self.by_id = {s.motor.id: s for s in self.all_states() + list(self.passive.values())}
        for s in self.by_id.values():
            s.next_probe = 0.0       # motor sem resposta: quando perguntar de novo

        self.lock = threading.Lock()   # estado dos motores
        self.qlock = threading.Lock()  # fila da serial (conversa em turnos)
        self.pending = {}              # id do motor -> (comando mais novo, angulo)
        self.in_flight = {}            # id do motor -> angulo da linha que esta na serial
        self.checking = False          # a linha na serial saiu de send() (nao e raw)
        self.jobs = collections.deque()
        self.wake = threading.Event()
        self.poll_now = False
        self.poll_queue = collections.deque()   # poll_each: motores esperando a vez de serem lidos
        self.stopping = False
        self.started = False
        self.active = {}               # goals em execucao: id -> nomes das juntas
        self.idle_since = 0.0          # quando a ultima trajetoria terminou
        self.ser = None
        self.buf = b''
        self.unknown_lines = 0
        self.errors = []               # (hora, linha) das recusas do Arduino
        self.resets = 0
        self.enabled = not self.cfg.needs_enable   # J1/J2 liberados (ARM)

        port = self.get_parameter('port').value or self.cfg.port
        if self.get_parameter('dry_run').value or not port:
            self.get_logger().warn('dry_run: a serial nao foi aberta, os comandos so aparecem no log')
            self.echo = True
            self.enabled = True
        else:
            self.ser = serial.Serial(port, self.cfg.baudrate, timeout=0.01 if self.cfg.handshake else 0)
            if self.cfg.keep_dtr:
                self.keep_dtr()
            if not self.cfg.handshake:
                # o Arduino reinicia quando a porta abre
                time.sleep(self.cfg.open_delay)
                self.ser.reset_input_buffer()
            self.get_logger().info(f'serial {port} a {self.cfg.baudrate}')
        self.handshake = self.cfg.handshake and self.ser is not None

        self.feedback = self.cfg.feedback is not None and self.ser is not None
        if not self.feedback:
            self.get_logger().warn(
                'sem retorno de posicao: /joint_states mostra o comandado, nao o real')
        # garra: com a conversa em turnos e present auto, so vale depois que a mao responder
        for g in self.grips:
            present = g.cfg.present
            g.present = (None if present == 'auto' else present == 'true') if self.handshake \
                else present != 'false'

        cb = ReentrantCallbackGroup()
        timers = MutuallyExclusiveCallbackGroup()
        # uma acao de trajetoria por braco (o MoveIt manda cada grupo para o seu controlador);
        # as duas aceitam qualquer junta da ponte
        controllers = [self.get_parameter('controller').value]
        if any(n.startswith('openarm_left_joint') for n in self.motors):
            controllers.append(self.get_parameter('left_controller').value)
        self.servers = [ActionServer(
            self, FollowJointTrajectory, f'{controller}/follow_joint_trajectory',
            execute_callback=self.execute, goal_callback=self.on_goal,
            cancel_callback=lambda _: CancelResponse.ACCEPT, callback_group=cb) for controller in controllers]
        for i, g in enumerate(self.grips):
            topic = (self.get_parameter('gripper_controller').value or g.cfg.controller) if i == 0 else g.cfg.controller
            self.create_subscription(Float64MultiArray, f'{topic}/commands',
                                     lambda msg, g=g: self.on_gripper(g, msg), 10, callback_group=cb)
        self.create_subscription(JointState, '/rosie/arm/jog', self.on_jog, 10, callback_group=cb)
        self.create_subscription(String, '/rosie/arm/raw', self.on_raw, 10, callback_group=cb)
        self.create_service(Trigger, '/rosie/arm/hold', self.on_hold, callback_group=cb)
        self.create_service(Trigger, '/rosie/arm/enable', self.on_enable, callback_group=cb)
        self.create_service(Trigger, '/rosie/arm/status', self.on_status, callback_group=cb)
        self.pub = self.create_publisher(JointState, '/joint_states', 10)
        self.last_update = time.monotonic()
        self.create_timer(1.0 / self.get_parameter('publish_rate').value, self.update, callback_group=timers)
        if not self.handshake:
            for line in self.cfg.on_start:
                self.write(line + self.cfg.line_ending)
            self.create_timer(0.005, self.read, callback_group=timers)   # 200 Hz: bombeia a leitura
            if self.feedback and self.cfg.poll:
                self.create_timer(1.0 / self.cfg.poll_rate, self.poll, callback_group=timers)

        self.start(start)
        self.worker_thread = None
        if self.handshake:
            self.worker_thread = threading.Thread(target=self.worker, daemon=True)
            self.worker_thread.start()
        self.started = True
        left = f' + {len(self.passive)} do braco esquerdo (so leitura)' if self.passive else ''
        grips = f' + {len(self.grips)} garra' + ('s' if len(self.grips) > 1 else '') if self.grips else ''
        self.get_logger().info(
            f'arm_bridge ok: {len(self.motors)} juntas{grips}{left}, ate {self.cfg.max_speed:.0f} graus/s '
            f'(acoes: {", ".join(controllers)})')

    # ---------- configuracao ----------
    def read_urdf_limits(self):
        path = self.get_parameter('urdf').value
        if not path:
            try:
                path = os.path.join(get_package_share_directory('rosie_moveit_config'),
                                    'urdf', 'rosie_full.urdf')
            except PackageNotFoundError:
                self.get_logger().warn('rosie_moveit_config nao encontrado: so os limites do yaml')
                return {}
        with open(path, encoding='utf-8') as f:
            return protocol.urdf_limits(f.read())

    def keep_dtr(self):
        """Fechar a porta nao derruba o DTR: da proxima vez, abrir nao reinicia o Arduino."""
        try:
            attrs = termios.tcgetattr(self.ser.fileno())
            attrs[2] &= ~termios.HUPCL
            termios.tcsetattr(self.ser.fileno(), termios.TCSANOW, attrs)
        except (termios.error, OSError, ValueError) as e:
            self.get_logger().warn(f'keep_dtr nao funcionou: {e}')

    def start(self, start):
        """Com retorno, espera as posicoes; sem, vai devagar para a inicial (go_initial)."""
        if self.handshake:
            self.boot()
            for line in self.cfg.on_start:
                self.exchange(line + self.cfg.ack_tail())
            self.report_state()
            return
        if self.feedback:
            deadline = time.monotonic() + 3.0
            states = self.all_states()
            while time.monotonic() < deadline and any(s.measured is None for s in states):
                self.poll()
                time.sleep(0.05)
                self.read()
            missing = [s.motor.id for s in states if s.measured is None]
            if missing:
                self.get_logger().error(f'sem posicao dos motores {", ".join(missing)}')
            return
        if self.cfg.go_initial:
            self.get_logger().info(
                f'indo para a posicao inicial a {self.cfg.first_speed:.0f} graus/s')
            with self.lock:
                cmds = [(s, s.est, self.cfg.first_speed) for s in self.all_states()]
                self.send(cmds)

    def boot(self):
        """Le o que o Arduino manda ao ligar (ele reinicia quando a porta abre e faz um
        STATUS sozinho). Se ele nao reiniciou, pede o STATUS."""
        t0 = time.monotonic()
        resets = self.resets
        while True:
            for line in self.read_lines():
                self.on_line(line)
                # o STATUS do inicio termina com "PWM habilitado: ..."
                if self.resets > resets and self.state_line(line):
                    return
            waited = time.monotonic() - t0
            if (self.resets == resets and waited > self.cfg.open_delay + 0.5) or waited > self.cfg.open_delay + 4.0:
                break
        if self.cfg.status:
            self.exchange(self.cfg.status + self.cfg.ack_tail())

    def state_line(self, line):
        return any(rx and rx.search(line) and not (self.cfg.reset and self.cfg.reset.search(line))
                   for rx in (self.cfg.enabled_reply, self.cfg.disabled_reply))

    def report_state(self):
        """Resumo no log depois de ligar: o que falta para o braco andar."""
        missing = [f'J{s.motor.id}' for s in self.motors.values()
                   if s.measured is None and s.motor.id not in self.cfg.needs_enable]
        if missing:
            self.get_logger().error(
                f'sem posicao de {", ".join(missing)}: confira cabo, alimentacao e IDs '
                '(ros2 run rosie_arm_bridge arm_jog status)')
        if not self.enabled:
            self.get_logger().warn(self.locked_message())
        for g in self.grips:
            self.get_logger().info(f'{g.name}: ' + ('montada' if g.present else 'sem resposta, garra desligada'))
        if self.passive:
            self.get_logger().info('braco esquerdo (so leitura, nao se mexe): ' + self.passive_summary())

    def passive_summary(self):
        """Onde cada motor do braco esquerdo esta (graus do motor) ou '?' sem leitura."""
        parts = [f'J{s.motor.id} ' + (f'{s.measured:.1f}' if s.measured is not None else '?')
                 for s in self.passive.values()]
        shown = 'publicado no /joint_states' if self.cfg.passive.publish else 'publicado em 0 (publish: false)'
        return ', '.join(parts) + f' ({shown})'

    def is_passive(self, s):
        return self.passive.get(s.motor.name) is s

    def locked_message(self):
        # o ARM do firmware dos dois bracos liga tambem o ombro esquerdo (passive)
        shoulders = [s for s in list(self.motors.values()) + list(self.passive.values())
                     if s.motor.id in self.cfg.needs_enable]
        where = ', '.join(f'J{s.motor.id} em {s.motor.zero:.0f}' for s in shoulders)
        return (f'J{"/J".join(self.cfg.needs_enable)} sem ARM: confira com os olhos {where} graus '
                '(posicao inicial) e rode "ros2 run rosie_arm_bridge arm_jog '
                + (f'--config {self.config_name} ' if self.config_name != 'right_arm' else '') + 'enable"')

    def all_states(self):
        return list(self.motors.values()) + [g.s for g in self.grips]

    def grip_of(self, s):
        """A garra deste motor (GripState) ou None."""
        return next((g for g in self.grips if g.s is s), None)

    # ---------- serial ----------
    def write(self, text):
        if self.echo:
            for line in text.splitlines():
                self.get_logger().info(f'-> {line}')
        if self.ser is None:
            return
        try:
            self.ser.write(text.encode())
        except (serial.SerialException, OSError) as e:
            self.lost_usb(e)

    def lost_usb(self, error):
        """A USB do Arduino caiu (cabo, ou queda de energia com os servos puxando corrente)."""
        self.get_logger().error(
            f'perdi a USB do Arduino do braco ({error}). O braco fica no ultimo comando e '
            'a posicao publicada para de valer: feche a ponte, confira o cabo e a fonte e ligue de novo.',
            throttle_duration_sec=10.0)

    def read_lines(self):
        """Linhas completas que chegaram (com a conversa em turnos, espera ate 10 ms)."""
        if self.ser is None:
            return []
        try:
            data = self.ser.read(self.ser.in_waiting or (1 if self.handshake else 0))
        except (serial.SerialException, OSError) as e:
            self.lost_usb(e)
            time.sleep(0.5)
            return []
        if not data:
            return []
        parts = (self.buf + data).split(b'\n')
        self.buf = parts[-1]          # guarda o pedaco incompleto
        return [t for t in (p.decode(errors='ignore').strip() for p in parts[:-1]) if t]

    def read(self):
        for line in self.read_lines():
            self.on_line(line)

    def on_line(self, line):
        """Uma linha do Arduino: posicao, motor sem posicao, recusa, reinicio..."""
        cfg = self.cfg
        if self.echo:
            self.get_logger().info(f'<- {line}')
        if cfg.reset and cfg.reset.search(line):
            self.resets += 1
            if self.started:
                self.get_logger().error(
                    'o Arduino do braco reiniciou: J1/J2 ficam sem PWM (sem forca) ate o enable')
        if cfg.enabled_reply and cfg.enabled_reply.search(line):
            if not self.enabled and self.started:
                self.get_logger().info(f'J{"/J".join(cfg.needs_enable)} liberados (ARM)')
            self.enabled = True
        elif cfg.disabled_reply and cfg.disabled_reply.search(line):
            self.enabled = False
        got = cfg.parse(line)
        if got and got[0] in self.by_id:
            self.measure(self.by_id[got[0]], got[1])
            return
        mid = cfg.unknown_id(line)
        if mid is not None and mid in self.by_id:
            s = self.by_id[mid]
            with self.lock:
                s.measured, s.unknown = None, True
                # sem energia ou cabo solto: nao fica perguntando sem parar (unknown_poll_period)
                s.next_probe = time.monotonic() + cfg.unknown_poll_period
            g = self.grip_of(s)
            if g:
                self.set_grip_present(g, False)
            return
        if cfg.errors and cfg.errors.search(line):
            with self.lock:
                self.errors.append((time.monotonic(), line))
            self.get_logger().error(f'Arduino: {line}')
            return
        self.check_moved(line)
        if cfg.routine and cfg.routine.search(line):
            return
        if not self.echo and (self.unknown_lines < 200 or not self.started):
            # o que o firmware escreve (mensagens de inicio, HOME concluido...)
            self.unknown_lines += 1
            self.get_logger().info(f'Arduino: {line}')

    def check_moved(self, line):
        """Confere o angulo que o firmware entendeu (ele nao confere o que recebe)."""
        m = self.cfg.moved.search(line) if self.cfg.moved and self.checking else None
        sent = self.in_flight.get(m.group('id')) if m else None
        if sent is None or abs(float(m.group('angle')) - sent) <= 0.11:
            return
        text = f'o Arduino entendeu "{line}", mas mandei {sent:.1f} graus: parando o braco'
        with self.lock:
            self.errors.append((time.monotonic(), text))
        self.get_logger().error(text)
        self.hold()

    def measure(self, s, deg):
        now = time.monotonic()
        with self.lock:
            if s.measured is not None and now - s.measured_at > 1e-3:
                rate = (deg - s.measured) / (now - s.measured_at)
                s.measured_vel = 0.5 * s.measured_vel + 0.5 * rate
            s.measured, s.measured_at, s.unknown = deg, now, False
            if self.is_passive(s):
                s.next_poll = now + 1.0 / self.cfg.passive.poll_rate
        g = self.grip_of(s)
        if g:
            self.set_grip_present(g, True)

    def poll(self):
        """Sem a conversa em turnos: manda o pedido de posicao (timer)."""
        cmds = self.cfg.poll_commands([s.motor for s in self.all_states()])
        if cmds:
            with self.lock:
                self.write(self.cfg.lines(cmds))

    def queue(self, lines):
        """Linhas que precisam de resposta (enable, status, raw). Devolve o Job."""
        job = Job(lines)
        if not self.handshake:
            for line in lines:
                self.write(line + self.cfg.line_ending)
            job.done.set()
            return job
        with self.qlock:
            self.jobs.append(job)
        self.wake.set()
        return job

    def worker(self):
        """Conversa em turnos: uma linha por vez, sempre esperando a resposta."""
        next_poll = 0.0
        for g in self.grips:
            g.next_probe = time.monotonic() + g.cfg.probe_period
        while rclpy.ok() and not self.stopping:
            job = None
            with self.qlock:
                if self.jobs:
                    job = self.jobs.popleft()
                elif self.pending:
                    job = Job(self.cfg.pack([cmd for cmd, _ in self.pending.values()]), check=True)
                    self.in_flight.update({mid: deg for mid, (_, deg) in self.pending.items()})
                    self.pending.clear()
            now = time.monotonic()
            if job is None and self.feedback and (now >= next_poll or self.poll_now):
                forced = self.poll_now
                next_poll, self.poll_now = now + 1.0 / self.cfg.poll_rate, False
                # durante uma trajetoria, so os motores dela (o outro braco espera): com os
                # dois bracos, ler os 14 motores a cada volta deixava a leitura do que anda
                # com o dobro do atraso
                moving = set().union(*list(self.active.values())) if self.active else None
                states = [s for n, s in self.motors.items() if moving is None or n in moving]
                # motor que nao respondeu: so de vez em quando (o poll_now da trajetoria forca)
                polled = [s.motor for s in states if forced or not s.unknown or now >= s.next_probe]
                polled += [g.s.motor for g in self.grips if g.present is not False]
                if self.cfg.poll_each:
                    # firmware v7: um motor por linha; os comandos de movimento passam na frente
                    self.poll_queue.extend(m for m in polled if m not in self.poll_queue)
                else:
                    job = Job(self.cfg.pack(self.cfg.poll_commands(polled)) or [self.cfg.ack])
            if job is None and self.poll_queue:
                job = self.poll_job([self.poll_queue.popleft()])
            for g in self.grips:
                if (job is None and g.present is False and g.cfg.present == 'auto'
                        and not self.active and now >= g.next_probe):
                    # sem a mao: pergunta de vez em quando se ela foi montada (so com o braco parado,
                    # porque cada pergunta sem resposta prende a serial por 250 ms)
                    g.next_probe = now + g.cfg.probe_period
                    job = self.poll_job([g.s.motor])
            if job is None and self.passive and self.feedback and not self.active:
                # braco esquerdo: um motor por vez e so com o direito parado (um servo
                # sem resposta prende a serial 250 ms; no meio de uma trajetoria o
                # direito ficaria para tras do caminho)
                s = min(self.passive.values(), key=lambda p: p.next_poll)
                if now >= s.next_poll:
                    s.next_poll = now + self.cfg.passive.probe_period   # measure() adianta se responder
                    job = self.poll_job([s.motor])
            if job is None:
                for line in self.read_lines():    # mensagens soltas (ex.: "HOME concluido")
                    self.on_line(line)
                self.wake.wait(0.02)
                self.wake.clear()
                continue
            self.checking = job.check
            for i, line in enumerate(job.lines):
                self.exchange(line, job.reply, job.acks[i] if job.acks else None)
            job.done.set()

    def poll_job(self, motors):
        """Pedido de posicao dos motores: numa linha so com o ack no fim, ou (poll_each) uma
        linha por motor, encerrada pela resposta dele."""
        if self.cfg.poll_each:
            return Job([self.cfg.poll.format(id=m.id) for m in motors],
                       acks=[self.cfg.poll_ack(m) for m in motors])
        return Job(self.cfg.pack(self.cfg.poll_commands(motors)))

    def exchange(self, line, reply=None, ack=None):
        """Manda uma linha e espera a resposta do ack, mais ack_quiet sem nada chegando.
        Com `ack` (poll_each), espera a linha que casa com ele e volta na hora."""
        self.write(line + self.cfg.line_ending)
        if self.ser is None:
            return True
        start = last = time.monotonic()
        acked = False
        while True:
            for text in self.read_lines():
                last = time.monotonic()
                if reply is not None:
                    reply.append(text)
                self.on_line(text)
                acked = acked or bool((ack or self.cfg.ack_reply).search(text))
            now = time.monotonic()
            if acked and (ack is not None or now - last >= self.cfg.ack_quiet):
                return True
            if now - start > self.cfg.ack_timeout:
                self.get_logger().error(f'o Arduino nao respondeu a tempo a: {line}')
                return False

    def locked(self, s):
        """J1/J2 antes do ARM: o firmware recusa qualquer movimento."""
        return not self.enabled and s.motor.id in self.cfg.needs_enable

    def compensated(self, s):
        """Motor do braco com leitura de posicao: a ponte corrige o que ele cede com o peso."""
        return (self.feedback and self.cfg.hold_gain > 0 and self.grip_of(s) is None
                and s.motor.id not in self.cfg.needs_enable)

    def hold_correct(self, now):
        """Motor parado longe do pedido (o peso do braco) -> manda um pouco alem.

        O servo so faz forca proporcional ao erro: com o antebraco deitado, o
        cotovelo parava 4 a 5 graus abaixo do pedido (braco real, 2026-11-16) e a
        garra chegava baixa. Com o motor parado, a diferenca entre o pedido e o
        lido vai para `bias`, somado a todo comando daquele motor (send). So
        motores com leitura; o ombro (J1/J2, sem leitura) e a garra ficam de fora.
        """
        c = self.cfg
        cmds = []
        for s in self.motors.values():
            if not self.compensated(s) or s.goal is None or s.measured is None or s.unknown:
                continue
            if now - s.measured_at > c.feedback_timeout:
                continue
            if abs(s.est - s.still_ref) > 0.5:
                s.still_ref, s.still_at = s.est, now
            wait = c.feedback_lag + c.hold_settle
            if now - s.goal_at < wait or now - s.bias_at < wait or now - s.still_at < c.hold_settle:
                continue
            error = s.goal - s.est
            if abs(error) < c.hold_deadband:
                continue
            bias = min(max(s.bias + c.hold_gain * error, -c.hold_max), c.hold_max)
            bias = s.clamp(s.goal + bias) - s.goal      # sem passar do limite do motor
            if abs(bias - s.bias) < 0.1:
                continue
            s.bias, s.bias_at = bias, now
            cmds.append((s, s.goal, float(c.first_speed)))
        if cmds:
            self.send(cmds)

    def send(self, cmds):
        """Manda (estado, angulo do motor, velocidade graus/s) e guarda o comando."""
        out = []
        for s, deg, speed in cmds:
            if self.locked(s):
                continue
            goal = s.clamp(deg)
            if s.goal is None or abs(goal - s.goal) > 1e-3:
                s.goal_at = time.monotonic()
            s.goal = goal
            # motor que cede com o peso: manda um pouco alem (bias, veja hold_correct)
            deg = s.clamp(goal + s.bias) if self.compensated(s) else goal
            limit = float(s.motor.max_speed or self.cfg.max_speed)
            speed = min(max(speed, self.cfg.min_speed), limit)
            out.append((s.motor.id, self.cfg.format(s.motor, deg, speed, deg - s.est), deg))
            s.target, s.speed, s.sent = deg, speed, deg
        if not out:
            return
        if self.handshake:
            with self.qlock:
                for mid, cmd, deg in out:
                    self.pending[mid] = (cmd, deg)
            self.wake.set()
        else:
            self.write(self.cfg.lines([cmd for _, cmd, _ in out]))

    # ---------- estado ----------
    def update(self):
        now = time.monotonic()
        dt = max(now - self.last_update, 1e-3)
        self.last_update = now
        stale = []
        # com um braco andando, o outro nao e lido (worker): o atraso dele e esperado
        moving = set().union(*list(self.active.values())) if self.active else None
        with self.lock:
            for s in self.all_states():
                if s.measured is not None and now - s.measured_at < self.cfg.feedback_timeout:
                    s.est, s.vel = s.measured, s.measured_vel
                    continue
                # logo depois de uma trajetoria, o outro braco ainda nao foi lido de novo
                read = ((moving is None and now - self.idle_since > 2.0 * self.cfg.feedback_timeout)
                        or (moving is not None and s.motor.name in moving) or self.grip_of(s) is not None)
                if self.feedback and s.measured is not None and read:
                    stale.append(s.motor.id)
                old = s.est
                step = s.speed * dt
                s.est = s.target if abs(s.target - s.est) <= step else s.est + math.copysign(step, s.target - s.est)
                s.vel = 0.7 * s.vel + 0.3 * (s.est - old) / dt
            for s in self.passive.values():
                if s.measured is not None:
                    s.est = s.measured      # sem leitura nova: fica a ultima
            for g in self.grips:
                if g.present:
                    self.grip_contact_check(g, now)
            self.hold_correct(now)
        if stale:
            self.get_logger().warn(f'posicao atrasada dos motores {", ".join(stale)}',
                                   throttle_duration_sec=2.0)
        self.publish()

    def publish(self):
        msg = JointState()
        msg.header.stamp = self.get_clock().now().to_msg()
        for name, s in self.motors.items():
            msg.name.append(name)
            msg.position.append(s.motor.to_joint(s.est))
            msg.velocity.append(s.motor.joint_rate(s.vel))
        for g in self.grips:
            pos, vel = self.grip_reported(g) if g.present else (g.cfg.absent_position, 0.0)
            for name in g.cfg.joints:
                msg.name.append(name)
                msg.position.append(pos)
                msg.velocity.append(vel)
        for name, s in self.passive.items():
            # publish false: em 0, como antes (um zero errado poria o braco esquerdo dentro
            # do corpo no modelo, e o MoveIt recusaria planejar o direito)
            pos = s.motor.to_joint(s.est) if self.cfg.passive.publish else 0.0
            for n in [name] + self.cfg.passive.also.get(name, []):
                msg.name.append(n)
                msg.position.append(pos)
                msg.velocity.append(0.0)
        for name in self.cfg.static_joints:
            msg.name.append(name)
            msg.position.append(0.0)
            msg.velocity.append(0.0)
        self.pub.publish(msg)

    def current(self, s):
        """Angulo do motor agora (rad da junta)."""
        return s.motor.to_joint(s.est)

    # ---------- trajetoria (MoveIt) ----------
    def on_goal(self, goal):
        names = list(goal.trajectory.joint_names)
        left = [n for n in names if n in self.passive]
        if left:
            self.get_logger().error(f'trajetoria recusada: o braco esquerdo so e lido, nao se mexe ({", ".join(left)})')
            return GoalResponse.REJECT
        unknown = [n for n in names if n not in self.motors]
        if unknown or not goal.trajectory.points:
            self.get_logger().error(f'trajetoria recusada: juntas desconhecidas {unknown}'
                                    if unknown else 'trajetoria vazia')
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def execute(self, goal_handle):
        result = FollowJointTrajectory.Result()
        traj = goal_handle.request.trajectory
        names = list(traj.joint_names)
        states = [self.motors[n] for n in names]
        times = np.array([p.time_from_start.sec + p.time_from_start.nanosec * 1e-9 for p in traj.points])
        points = np.array([list(p.positions) for p in traj.points], dtype=float)
        with self.lock:
            now_pos = np.array([self.current(s) for s in states])
        if times[0] > 1e-3:
            times = np.insert(times, 0, 0.0)
            points = np.vstack([now_pos, points])

        def refuse(text, code=FollowJointTrajectory.Result.INVALID_GOAL):
            result.error_code = code
            result.error_string = text
            self.get_logger().error(text)
            goal_handle.abort()
            return result

        # fora do que o motor permite: recusa (cortar mudaria o caminho e o braco poderia bater).
        # Excecao: a junta ja esta um pouco fora (o cotovelo parado fica em -1 grau, abaixo
        # do 0 do modelo). O MoveIt aceita esse comeco (ate START_SLACK) e o caminho sai
        # dali; esse trecho e cortado no limite (a junta so anda ate ele).
        for j, s in enumerate(states):
            lo, hi = sorted((s.motor.to_joint(s.lo), s.motor.to_joint(s.hi)))
            outside = max(lo - now_pos[j], now_pos[j] - hi, 0.0)
            tol = 0.01 + (outside if outside <= START_SLACK else 0.0)
            bad = (points[:, j] < lo - tol) | (points[:, j] > hi + tol)
            if not bad.any() and outside:
                points[:, j] = np.clip(points[:, j], lo, hi)
            if bad.any():
                return refuse(f'{names[j]} iria a {math.degrees(points[bad, j][0]):.1f} graus, '
                              f'fora do limite do motor ({math.degrees(lo):.1f} a {math.degrees(hi):.1f})')

        if self.handshake:
            moves = [s for j, s in enumerate(states)
                     if math.degrees(np.ptp(points[:, j])) * abs(s.motor.gear) > self.cfg.deadband]
            if any(self.locked(s) for s in moves):
                return refuse(self.locked_message())
            # motor que o Arduino nao sabe onde esta (leitura falhou): o firmware recusaria
            lost = [s for s in states if s.unknown and s.motor.id not in self.cfg.needs_enable]
            if lost:
                self.poll_now = True
                self.wake.set()
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and any(s.unknown for s in lost):
                    time.sleep(0.05)
                lost = [s for s in lost if s.unknown]
                if lost:
                    return refuse('sem posicao de ' + ', '.join(f'J{s.motor.id}' for s in lost)
                                  + ' (cabo, alimentacao, ID ou leitura alem do limite do firmware?): '
                                  'o Arduino recusaria o movimento')

        # mais rapido que o motor: estica o tempo (o MoveIt ja planeja abaixo, isto e seguranca)
        factor = 1.0
        if len(times) > 1:
            dts = np.maximum(np.diff(times), 1e-6)
            for j, s in enumerate(states):
                deg_s = np.degrees(np.abs(np.diff(points[:, j]))) * abs(s.motor.gear) / dts
                limit = float(s.motor.max_speed or self.cfg.max_speed)
                factor = max(factor, float(deg_s.max()) / limit)
        if factor > 1.01:
            self.get_logger().warn(f'trajetoria mais rapida que o limite: {factor:.1f}x mais devagar')
            times = times * factor

        goal_id = bytes(goal_handle.goal_id.uuid)
        # trajetoria com juntas de outra em andamento: a nova substitui a antiga (que para no
        # proximo ciclo); sem juntas em comum (um braco cada), as duas andam juntas
        with self.lock:
            for other, joints in list(self.active.items()):
                if joints & set(names):
                    del self.active[other]
            self.active[goal_id] = set(names)
        try:
            return self.follow(goal_handle, goal_id, names, states, times, points, result)
        finally:
            self.active.pop(goal_id, None)
            if not self.active:
                self.idle_since = time.monotonic()

    def follow(self, goal_handle, goal_id, names, states, times, points, result):
        """Manda a trajetoria aos poucos (send_rate) e confere a chegada."""
        period = 1.0 / self.cfg.send_rate
        total = float(times[-1])
        t0 = time.monotonic()
        errors_before, resets_before = len(self.errors), self.resets

        def sample(t):
            return np.array([np.interp(t, times, points[:, j]) for j in range(len(names))])

        def refused():
            """O Arduino recusou um comando ou reiniciou no meio: para e conta o motivo."""
            if self.resets > resets_before:
                text = 'o Arduino reiniciou no meio do movimento'
            elif len(self.errors) > errors_before:
                text = f'o Arduino recusou: {self.errors[-1][1]}'
            else:
                return None
            self.hold()
            result.error_code = FollowJointTrajectory.Result.INVALID_GOAL
            result.error_string = text
            self.get_logger().error(result.error_string)
            goal_handle.abort()
            return result

        while True:
            if goal_handle.is_cancel_requested:
                self.hold()
                goal_handle.canceled()
                result.error_string = 'cancelado'
                return result
            if refused():
                return result
            if goal_id not in self.active or not rclpy.ok():
                goal_handle.abort()
                result.error_code = FollowJointTrajectory.Result.INVALID_GOAL
                result.error_string = 'parado (/rosie/arm/hold) ou substituido por outro pedido'
                return result
            t = time.monotonic() - t0
            want_now = sample(min(t, total))
            ahead = min(t + period, total)
            want = sample(ahead)
            with self.lock:
                cmds = []
                for j, s in enumerate(states):
                    deg = s.motor.to_motor(want[j])
                    if s.goal is not None and abs(deg - s.goal) < self.cfg.deadband and ahead < total:
                        continue
                    if s.goal is not None and abs(deg - s.goal) < 1e-3:
                        continue
                    # sincroniza: o firmware faz cada junta andar na velocidade pedida, sem
                    # esperar as outras. Com a distancia de onde o motor esta ate o proximo
                    # ponto, todas chegam nele juntas (e quem atrasou recupera)
                    speed = abs(deg - (s.est if self.feedback else s.motor.to_motor(want_now[j]))) / period
                    if s.sent is None and not self.feedback:
                        speed = min(speed, self.cfg.first_speed)
                    cmds.append((s, deg, speed))
                if cmds:
                    self.send(cmds)
                actual = np.array([self.current(s) for s in states])
            fb = FollowJointTrajectory.Feedback()
            fb.header.stamp = self.get_clock().now().to_msg()
            fb.joint_names = names
            fb.desired = JointTrajectoryPoint(positions=want_now.tolist())
            fb.actual = JointTrajectoryPoint(positions=actual.tolist())
            fb.error = JointTrajectoryPoint(positions=(want_now - actual).tolist())
            goal_handle.publish_feedback(fb)
            if self.feedback:
                # a posicao lida chega atrasada (turnos + leitura dos servos): vale
                # qualquer ponto do caminho entre feedback_lag segundos atras e agora
                want_lag = sample(max(0.0, t - self.cfg.feedback_lag))
                lo, hi = np.minimum(want_now, want_lag), np.maximum(want_now, want_lag)
                err = np.degrees(np.abs(actual - np.clip(actual, lo, hi)))
                j = int(np.argmax(err))
                if err[j] > self.cfg.path_tolerance:
                    self.hold()
                    result.error_code = FollowJointTrajectory.Result.PATH_TOLERANCE_VIOLATED
                    result.error_string = (f'{names[j]} ficou {err[j]:.0f} graus atras do caminho '
                                           '(bateu ou travou?): parei o braco')
                    self.get_logger().error(result.error_string)
                    goal_handle.abort()
                    return result
            if t >= total:
                break
            time.sleep(max(0.0, period - (time.monotonic() - t0 - t)))

        # espera chegar no fim
        final = points[-1]
        deadline = time.monotonic() + self.cfg.goal_time
        # motores que cedem com o peso: espera a correcao (hold_correct) ate hold_time
        held = np.array([self.compensated(s) for s in states])
        fine_until = time.monotonic() + (self.cfg.hold_time if held.any() else 0.0)
        while time.monotonic() < deadline:
            if refused():
                return result
            with self.lock:
                err = np.degrees(np.abs(final - np.array([self.current(s) for s in states])))
            fine = not held.any() or err[held].max() <= self.cfg.hold_tolerance
            # o ultimo comando precisa de um periodo para chegar
            if (err.max() <= self.cfg.goal_tolerance and time.monotonic() >= t0 + total + period
                    and (fine or time.monotonic() >= fine_until)):
                break
            if goal_handle.is_cancel_requested:
                self.hold()
                goal_handle.canceled()
                return result
            time.sleep(0.02)
        else:
            j = int(np.argmax(err))
            result.error_code = FollowJointTrajectory.Result.GOAL_TOLERANCE_VIOLATED
            result.error_string = f'{names[j]} parou a {err[j]:.1f} graus do fim'
            self.get_logger().error(result.error_string)
            goal_handle.abort()
            return result
        # diagnostico (2026-11-16): quanto cada junta ficou do fim pedido quando a
        # ponte disse "chegou" (com goal_tolerance alto, o braco pode parar antes)
        signed = np.degrees(final - np.array([self.current(s) for s in states]))
        short = [n.replace('openarm_right_joint', 'J').replace('openarm_left_joint', 'E') for n in names]
        self.get_logger().info(
            f'chegou {time.monotonic() - t0 - total:.2f} s depois do fim do caminho; pedido (graus da junta): '
            + ', '.join(f'{n} {math.degrees(a):.1f}' for n, a in zip(short, final))
            + '; faltou: ' + ', '.join(f'{n} {e:+.1f}' for n, e in zip(short, signed))
            + '; correcao do peso (graus do motor): '
            + (', '.join(f'{n} {s.bias:+.1f}' for n, s in zip(short, states) if abs(s.bias) >= 0.1) or 'nenhuma'))
        goal_handle.succeed()
        result.error_code = FollowJointTrajectory.Result.SUCCESSFUL
        return result

    def hold(self):
        """Para todos os motores (os dois bracos) onde estao agora."""
        self.active.clear()
        self.idle_since = time.monotonic()
        with self.lock:
            self.send([(s, s.est, float(s.motor.max_speed or self.cfg.max_speed))
                       for s in self.motors.values()])

    def on_hold(self, _request, response):
        self.hold()
        response.success = True
        response.message = 'braco parado'
        return response

    def on_enable(self, _request, response):
        """Libera J1/J2 (CONFIRMHOME + ARM). Quem chama ja conferiu J1/J2 na posicao inicial."""
        if not self.cfg.needs_enable or self.enabled:
            response.success = True
            response.message = 'ja estava liberado'
            return response
        job = self.queue([line + self.cfg.ack_tail() for line in self.cfg.enable])
        job.done.wait(timeout=2.0 + len(self.cfg.enable) * self.cfg.ack_timeout)
        if self.ser is None:
            self.enabled = True
        if self.enabled:
            # o firmware supoe J1/J2 na posicao inicial (zero do yaml)
            with self.lock:
                for s in self.motors.values():
                    if s.motor.id in self.cfg.needs_enable:
                        s.est = s.target = s.motor.zero
                        s.sent = s.goal = None
        response.success = self.enabled
        response.message = '\n'.join(job.reply) or ('liberado' if self.enabled else 'sem resposta do Arduino')
        return response

    def on_status(self, _request, response):
        job = self.queue([self.cfg.status + self.cfg.ack_tail()] if self.cfg.status else [])
        job.done.wait(timeout=2.0 + self.cfg.ack_timeout)
        summary = [f'ponte: J{"/J".join(self.cfg.needs_enable)} liberados: {"sim" if self.enabled else "NAO"}'
                   if self.cfg.needs_enable else 'ponte:']
        for g in self.grips:
            summary.append(f'garra {g.name}: ' + ('montada' if g.present else 'sem resposta (desligada)'))
        lost = [f'J{st.motor.id}' for st in self.motors.values() if st.unknown]
        if lost:
            summary.append('sem posicao (sem energia, cabo ou ID?): ' + ', '.join(lost))
        if self.passive:
            summary.append('braco esquerdo (so leitura): ' + self.passive_summary())
        if self.errors:
            summary.append(f'ultima recusa do Arduino: {self.errors[-1][1]}')
        if self.resets > 1:
            summary.append(f'o Arduino reiniciou {self.resets - 1} vez(es) depois de ligar a ponte')
        response.success = True
        response.message = '\n'.join(job.reply + summary)
        return response

    # ---------- garra ----------
    def set_grip_present(self, g, present):
        if g.cfg.present != 'auto' or g.present == present:
            return
        g.present = present
        if not self.started:
            return
        if present:
            self.get_logger().info(f'a {g.name} respondeu: garra ligada')
        else:
            self.get_logger().warn(
                f'a {g.name} nao responde: garra desligada (pergunto de novo a cada '
                f'{g.cfg.probe_period:.0f} s com os bracos parados)')

    @staticmethod
    def closing_sign(g):
        return 1.0 if g.cfg.closed > g.cfg.open else -1.0

    @staticmethod
    def squeeze(g, effort):
        return math.radians(min(g.cfg.squeeze_per_nm * max(effort, 0.0), g.cfg.max_squeeze))

    def on_gripper(self, g, msg):
        """Forca em cada dedo (N.m, como no Gazebo) -> angulo do motor da garra.

        Negativo abre; positivo fecha devagar ate o dedo parar no objeto e
        aperta um pouco alem dele (o motor e de posicao: o aperto e o quanto
        o comando passa do objeto, squeeze_per_nm graus por N.m); zero solta
        a forca (fica onde esta). Vale para as duas garras (g).
        """
        if not msg.data:
            return
        if not g.present:
            self.get_logger().warn(f'garra sem a {g.name} montada (nao responde): comando ignorado',
                                   throttle_duration_sec=5.0)
            return
        c = g.cfg
        effort = float(msg.data[0])
        g.effort = effort
        s = g.s
        with self.lock:
            here = self.current(s)
            if effort < 0:
                g.mode, g.contact = 'open', None
                self.send([(s, s.motor.to_motor(c.open), c.speed)])
            elif effort == 0:
                g.mode = 'rest'
                self.send([(s, s.est, c.speed)])
            else:
                g.mode = 'close'
                contact = g.contact
                if contact is None and not self.feedback and c.blind_hold is not None:
                    contact = c.blind_hold   # sem retorno: supoe o objeto aqui
                if contact is None:
                    g.still_since = None
                    g.close_at = time.monotonic()
                    g.close_from = here
                    self.send([(s, s.motor.to_motor(c.closed), c.close_speed)])
                else:
                    self.send([(s, s.motor.to_motor(self.past(g, contact, effort)), c.close_speed)])
            self.get_logger().debug(f'{g.name}: forca {effort:+.2f}, dedo em {math.degrees(here):.1f} graus')

    def past(self, g, contact, effort):
        """Angulo (rad) do comando para apertar `effort` alem do contato, sem passar de fechada."""
        sign = self.closing_sign(g)
        target = contact + sign * self.squeeze(g, effort)
        return min(target, g.cfg.closed) if sign > 0 else max(target, g.cfg.closed)

    def grip_contact_check(self, g, now):
        """Com retorno: o dedo parou antes de fechar = encostou no objeto."""
        if not self.feedback or g.mode != 'close' or g.contact is not None:
            return
        c, s = g.cfg, g.s
        here = self.current(s)
        # o motor demora um pouco para comecar a andar depois do comando
        if now - g.close_at < 0.5 + self.cfg.feedback_lag:
            return
        if abs(math.degrees(c.closed - here)) < 2.0 or abs(s.vel) > c.stall_speed:
            g.still_since = None
            return
        if g.still_since is None:
            g.still_since = now
        elif now - g.still_since >= c.stall_time:
            if abs(math.degrees(here - g.close_from)) < 3.0:
                # Parado onde comecou: o motor nem saiu do lugar (comando perdido?),
                # nao encostou em nada. Antes virava "encostou a -44.6 graus" e a
                # garra apertava so 4 graus alem de aberta: a garrafa caia (2026-11-18).
                g.still_since = None
                g.close_at = now
                self.send([(s, s.motor.to_motor(c.closed), c.close_speed)])
                self.get_logger().warn(
                    f'{g.name} parada em {math.degrees(here):.1f} graus depois de mandar fechar: mandando de novo')
                return
            g.contact = here
            self.send([(s, s.motor.to_motor(self.past(g, here, g.effort)), c.close_speed)])
            self.get_logger().info(f'{g.name} encostou no objeto a {math.degrees(here):.1f} graus')

    def grip_reported(self, g):
        """Posicao e velocidade (rad, rad/s) dos dedos no /joint_states."""
        c, s = g.cfg, g.s
        pos, vel = self.current(s), s.motor.joint_rate(s.vel)
        if not self.feedback and c.blind_hold is not None and g.mode == 'close':
            # sem retorno: mostra o dedo parado no objeto suposto (o
            # manipulation_server acha que a garra vazia "fechou ate o fim")
            if (pos - c.blind_hold) * self.closing_sign(g) > 0:
                return c.blind_hold, 0.0
        return pos, vel

    # ---------- testes ----------
    def on_jog(self, msg):
        busy = set().union(*list(self.active.values())) if self.active else set()
        if busy & set(msg.name):
            self.get_logger().warn('jog ignorado: essa junta esta seguindo uma trajetoria')
            return
        cmds = []
        speeds = list(msg.velocity) if len(msg.velocity) == len(msg.name) else [0.0] * len(msg.name)
        with self.lock:
            for name, rad, vel in zip(msg.name, msg.position, speeds):
                s = self.motors.get(name)
                g = next((g for g in self.grips if name in g.cfg.joints), None) if s is None else None
                if g is not None:
                    if not g.present:
                        self.get_logger().warn(f'jog: a {g.name} nao esta montada')
                        continue
                    s = g.s
                    # garra levada a um angulo: esquece onde ela encostou da ultima vez.
                    # Sem isso, o proximo fechar parava no objeto antigo (2026-11-22: a
                    # garra aberta 20 graus por jog fechava so ate -16 graus, sem nada nela)
                    g.mode, g.contact = 'rest', None
                if s is None and name in self.passive:
                    self.get_logger().warn(f'jog: {name} e do braco esquerdo, que so e lido (nao se mexe)')
                    continue
                if s is None:
                    self.get_logger().error(f'jog: junta desconhecida {name}')
                    continue
                if self.locked(s):
                    self.get_logger().warn(f'jog: {name}: {self.locked_message()}')
                    continue
                deg = s.motor.to_motor(rad)
                if s.clamp(deg) != deg:
                    self.get_logger().warn(f'jog: {name} cortado no limite do motor')
                # velocidade pedida (rad/s da junta) -> graus/s do motor; send() limita em max_speed
                speed = math.degrees(abs(vel)) * abs(s.motor.gear) if vel else self.cfg.first_speed
                cmds.append((s, deg, speed))
            if cmds:
                self.send(cmds)

    def on_raw(self, msg):
        self.get_logger().warn(f'linha direta para o Arduino (sem limites): {msg.data}')
        line = msg.data.rstrip('\r\n')
        # motor levado a um angulo pela linha direta: esquece o pedido antigo dele. Sem isso,
        # a correcao do peso (hold_correct) puxava o motor de volta para o ultimo angulo
        # pedido pelo MoveIt/jog e desfazia o raw (visto em 2026-11-18; arm_sequence, 2026-11-28)
        with self.lock:
            for mid in re.findall(r'J([A-Z]?\d+):A', line, re.I):
                s = self.by_id.get(mid.upper())
                if s is not None:
                    s.goal, s.bias = None, 0.0
        if self.handshake:
            asked = [s.motor for s in self.by_id.values()
                     if self.cfg.poll and line.upper() == self.cfg.poll.format(id=s.motor.id).upper()]
            if self.cfg.poll_each and asked:
                # firmware v7: "JD3:POS" sozinho (com o ack junto, o ack levaria "BUS ocupado")
                job = self.poll_job(asked)
                with self.qlock:
                    self.jobs.append(job)
                self.wake.set()
            else:
                self.queue([line + self.cfg.ack_tail()])
        else:
            with self.lock:
                self.write(line + self.cfg.line_ending)


def main():
    rclpy.init()
    node = ArmBridge()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        # os motores ficam no ultimo comando (o braco nao cai)
        node.stopping = True
        if node.worker_thread is not None:
            node.worker_thread.join(timeout=1.0)
        if node.ser is not None:
            node.ser.close()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
