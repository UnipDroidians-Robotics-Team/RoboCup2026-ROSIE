"""Conversa com o Arduino do braco real: graus, velocidade e formato das linhas.

O ROS (MoveIt, manipulation_server) trabalha em radianos, com o angulo de
cada junta do URDF. O Arduino do braco (firmware Braco8J_V3) recebe, para
cada motor, a velocidade e o angulo ("J3:V10.0,J3:A115.0"). Tudo o que
depende desse firmware fica no config/right_arm.yaml; este modulo so le o
arquivo e faz as contas (sem ROS, para dar para testar sozinho).

Angulo do motor = zero + direction * gear * angulo da junta (em graus).
"""
import math
import re
import xml.etree.ElementTree as ET

import yaml

SPEED_UNITS = ('deg_s', 'percent', 'ms')


def regex(proto, key, groups=()):
    """Expressao regular do yaml (vazia = None), conferindo os grupos com nome."""
    text = str(proto.get(key, '') or '')
    if not text:
        return None
    rx = re.compile(text)
    if not set(groups) <= set(rx.groupindex):
        raise ValueError(f'protocol.{key} precisa dos grupos ' + ', '.join(f'(?P<{g}>...)' for g in groups))
    return rx


class Motor:
    """Uma junta do URDF ligada a um motor (ID do firmware)."""

    def __init__(self, name, cfg):
        self.name = name
        self.id = str(cfg['id'])
        self.zero = float(cfg.get('zero', 0.0))
        self.direction = 1.0 if float(cfg.get('direction', 1)) >= 0 else -1.0
        self.gear = float(cfg.get('gear', 1.0))
        # limites do motor (graus mandados ao Arduino)
        self.min = float(cfg['min'])
        self.max = float(cfg['max'])
        if self.min >= self.max:
            raise ValueError(f'{name}: min ({self.min}) precisa ser menor que max ({self.max})')
        # velocidade maxima no motor (graus/s); None = a de motion.max_speed
        self.max_speed = cfg.get('max_speed')

    def to_motor(self, rad):
        """Angulo da junta (rad) -> angulo do motor (graus)."""
        return self.zero + self.direction * self.gear * math.degrees(rad)

    def to_joint(self, deg):
        """Angulo do motor (graus) -> angulo da junta (rad)."""
        return math.radians((deg - self.zero) / (self.direction * self.gear))

    def clamp(self, deg):
        return min(max(deg, self.min), self.max)

    def joint_limits(self):
        """Limites da junta (rad) que o motor permite."""
        return tuple(sorted((self.to_joint(self.min), self.to_joint(self.max))))

    def joint_speed(self, motor_deg_s):
        """Velocidade maxima do motor (graus/s) -> da junta (rad/s, sem sinal)."""
        return math.radians(abs(motor_deg_s / self.gear))

    def joint_rate(self, motor_deg_s):
        """Velocidade do motor (graus/s) -> da junta (rad/s, com sinal)."""
        return math.radians(motor_deg_s / (self.direction * self.gear))


class ArmConfig:
    """Conteudo do config/right_arm.yaml, ja conferido."""

    def __init__(self, data):
        serial = data.get('serial', {})
        self.port = str(serial.get('port', ''))
        self.baudrate = int(serial.get('baudrate', 115200))
        self.open_delay = float(serial.get('open_delay', 2.0))
        self.keep_dtr = bool(serial.get('keep_dtr', False))

        proto = data.get('protocol', {})
        self.command = str(proto.get('command', '{id} {angle:.1f} {speed:.0f}'))
        self.line_ending = str(proto.get('line_ending', '\n'))
        self.one_line = bool(proto.get('one_line', False))
        self.separator = str(proto.get('separator', ';'))
        self.max_line = int(proto.get('max_line', 0))      # 0 = sem limite
        self.speed_unit = str(proto.get('speed_unit', 'deg_s'))
        if self.speed_unit not in SPEED_UNITS:
            raise ValueError(f'speed_unit "{self.speed_unit}" invalido (use {", ".join(SPEED_UNITS)})')
        self.speed_full = float(proto.get('speed_full', 300.0))
        self.feedback = regex(proto, 'feedback', ('id', 'angle'))
        self.poll = str(proto.get('poll', '') or '')
        self.poll_rate = float(proto.get('poll_rate', 10.0))
        # um pedido de posicao por linha (firmware v7, 2026-11-25: com uma leitura em andamento,
        # o resto da linha recebe "BUS ocupado"). A linha termina na resposta do proprio motor
        # (poll_reply), sem o ack no fim.
        self.poll_each = bool(proto.get('poll_each', False))
        self.poll_reply = str(proto.get('poll_reply', '') or '^J{id}: ')
        self.on_start = [str(line) for line in proto.get('on_start', []) or []]
        # conversa em turnos: cada linha leva `ack` no fim e a proxima so sai
        # depois da resposta `ack_reply` (o firmware perde caracteres se
        # chegar coisa enquanto ele fala com os servos)
        self.ack = str(proto.get('ack', '') or '')
        self.ack_reply = regex(proto, 'ack_reply')
        self.handshake = bool(self.ack and self.ack_reply)
        self.ack_timeout = float(proto.get('ack_timeout', 3.0))
        self.ack_quiet = float(proto.get('ack_quiet', 0.03))
        self.unknown = regex(proto, 'unknown', ('id',))
        self.routine = regex(proto, 'routine')
        self.moved = regex(proto, 'moved', ('id', 'angle'))
        self.errors = regex(proto, 'errors')
        self.reset = regex(proto, 'reset')
        self.status = str(proto.get('status', '') or '')
        self.enable = [str(line) for line in proto.get('enable', []) or []]
        self.needs_enable = [str(i) for i in proto.get('needs_enable', []) or []]
        self.enabled_reply = regex(proto, 'enabled_reply')
        self.disabled_reply = regex(proto, 'disabled_reply')

        motion = data.get('motion', {})
        self.send_rate = float(motion.get('send_rate', 20.0))
        self.max_speed = float(motion.get('max_speed', 30.0))
        self.min_speed = float(motion.get('min_speed', 2.0))
        self.first_speed = float(motion.get('first_speed', 10.0))
        self.deadband = float(motion.get('deadband', 0.3))
        self.path_tolerance = float(motion.get('path_tolerance', 15.0))
        self.feedback_lag = float(motion.get('feedback_lag', 0.0))
        self.goal_tolerance = float(motion.get('goal_tolerance', 3.0))
        self.goal_time = float(motion.get('goal_time', 3.0))
        # correcao de quem cede com o peso (so motores com leitura): hold_gain 0 desliga
        self.hold_gain = float(motion.get('hold_gain', 0.0))
        self.hold_max = float(motion.get('hold_max', 8.0))
        self.hold_deadband = float(motion.get('hold_deadband', 0.7))
        self.hold_settle = float(motion.get('hold_settle', 0.6))
        self.hold_tolerance = float(motion.get('hold_tolerance', 1.5))
        self.hold_time = float(motion.get('hold_time', 4.0))
        self.feedback_timeout = float(motion.get('feedback_timeout', 0.5))
        # motor que nao respondeu (sem energia, cabo): so pergunta de novo depois disso (s).
        # Cada pergunta sem resposta prende a serial 250 ms; com um braco inteiro desligado,
        # perguntar 4 vezes por segundo nao deixava o outro braco ser lido (2026-11-25)
        self.unknown_poll_period = float(motion.get('unknown_poll_period', 5.0))
        # sem retorno de posicao: ao ligar, leva o braco devagar (first_speed)
        # para `initial` (graus da junta; o que faltar fica em 0)
        self.go_initial = bool(motion.get('go_initial', False))
        self.initial = {str(n): math.radians(float(v)) for n, v in (data.get('initial') or {}).items()}

        self.motors = {name: Motor(name, cfg) for name, cfg in (data.get('joints') or {}).items()}
        if not self.motors:
            raise ValueError('joints vazio: diga qual motor move cada junta')

        grip = data.get('gripper')
        self.gripper = Gripper(grip) if grip else None
        # garra do braco esquerdo (both_arms.yaml, desde 2026-11-25 o esquerdo tambem se mexe)
        left = data.get('left_gripper')
        self.left_gripper = Gripper(left, 'openarm_left_gripper_controller') if left else None
        self.grippers = [g for g in (self.gripper, self.left_gripper) if g]
        self.static_joints = [str(n) for n in data.get('static_joints', []) or []]
        # braco que a ponte so le (o esquerdo, desde 2026-11-25): nunca recebe movimento
        passive = data.get('passive')
        self.passive = Passive(passive) if passive else None

        passive_motors = list(self.passive.motors.values()) if self.passive else []
        ids = [m.id for m in self.all_motors() + passive_motors]
        repeated = sorted({i for i in ids if ids.count(i) > 1})
        if repeated:
            raise ValueError(f'ID repetido: {", ".join(repeated)}')
        if self.passive:
            mine = set(self.motors) | set(self.static_joints) | {n for g in self.grippers for n in g.joints}
            twice = sorted(mine & set(self.passive.joint_names()))
            if twice:
                raise ValueError(f'junta no braco passivo e tambem em joints/gripper/static_joints: {", ".join(twice)}')
        # o comando mais comprido de um motor tem que caber numa linha
        if self.max_line:
            for m in self.all_motors() + passive_motors:
                longest = self.format(m, -999.9, 999.9, 0.0) + self.ack_tail()
                if len(longest) > self.max_line:
                    raise ValueError(f'max_line {self.max_line} menor que um comando: {longest}')

    def all_motors(self):
        return list(self.motors.values()) + [g.motor for g in self.grippers]

    def speed_value(self, motor_deg_s, delta_deg):
        """Velocidade na unidade do firmware (speed_unit)."""
        if self.speed_unit == 'percent':
            return 100.0 * motor_deg_s / self.speed_full
        if self.speed_unit == 'ms':
            # tempo para andar delta_deg nessa velocidade (pelo menos 20 ms)
            return max(1000.0 * abs(delta_deg) / max(motor_deg_s, 1e-6), 20.0)
        return motor_deg_s

    def format(self, motor, angle, speed_deg_s, delta_deg):
        """Comando de um motor (sem o fim de linha)."""
        return self.command.format(
            id=motor.id, angle=angle, joint=motor.name,
            speed=self.speed_value(speed_deg_s, delta_deg))

    def lines(self, commands):
        """Comandos de um ciclo -> texto para a serial (sem conversa em turnos)."""
        if not commands:
            return ''
        if self.one_line:
            return self.separator.join(commands) + self.line_ending
        return ''.join(c + self.line_ending for c in commands)

    def ack_tail(self):
        return self.separator + self.ack if self.handshake else ''

    def pack(self, commands):
        """Comandos -> linhas (sem o fim de linha) para a conversa em turnos.

        Cada linha termina com o `ack` e tem no maximo max_line caracteres.
        """
        tail = self.ack_tail()
        if not self.one_line:
            return [c + tail for c in commands]
        out, current = [], ''
        for c in commands:
            joined = current + self.separator + c if current else c
            if current and self.max_line and len(joined) + len(tail) > self.max_line:
                out.append(current + tail)
                current = c
            else:
                current = joined
        if current:
            out.append(current + tail)
        return out

    def poll_commands(self, motors):
        """Pedidos de posicao dos motores (sem o do ack, que ja vem em toda linha)."""
        if not self.poll:
            return []
        if '{id}' not in self.poll:
            return [self.poll]
        cmds = [self.poll.format(id=m.id) for m in motors]
        return [c for c in cmds if c != self.ack]

    def poll_ack(self, motor):
        """Resposta que encerra o pedido de posicao de um motor (poll_each)."""
        return re.compile(self.poll_reply.format(id=re.escape(motor.id)))

    def unknown_id(self, line):
        """Linha do Arduino dizendo que um motor esta sem posicao -> id ou None."""
        m = self.unknown.search(line) if self.unknown else None
        return m.group('id') if m else None

    def parse(self, line):
        """Linha do Arduino -> (id, angulo do motor) ou None."""
        if not self.feedback:
            return None
        m = self.feedback.search(line)
        if not m:
            return None
        try:
            return m.group('id'), float(m.group('angle'))
        except ValueError:
            return None


class Gripper:
    """Garra: um motor so para os dois dedos (o segundo copia o primeiro).

    O manipulation_server comanda a garra por forca, como no Gazebo (veja
    effort_target no arm_bridge_node). Angulos em graus da junta do dedo
    (URDF: -45 aberta, 0 fechada).
    """

    def __init__(self, cfg, controller='openarm_right_gripper_controller'):
        self.joints = [str(n) for n in cfg.get('joints', [])]
        if not self.joints:
            raise ValueError('gripper.joints vazio')
        # topico <controller>/commands: forca em cada dedo (como no Gazebo)
        self.controller = str(cfg.get('controller', controller))
        self.motor = Motor(self.joints[0], cfg)
        self.open = math.radians(float(cfg.get('open', -45.0)))
        self.closed = math.radians(float(cfg.get('closed', 0.0)))
        self.speed = float(cfg.get('speed', 20.0))
        self.close_speed = float(cfg.get('close_speed', 10.0))
        self.squeeze_per_nm = float(cfg.get('squeeze_per_nm', 5.0))
        self.max_squeeze = float(cfg.get('max_squeeze', 6.0))
        hold = cfg.get('blind_hold')
        self.blind_hold = None if hold is None else math.radians(float(hold))
        self.stall_speed = float(cfg.get('stall_speed', 1.0))
        self.stall_time = float(cfg.get('stall_time', 0.3))
        # auto: a ponte descobre se a garra esta montada (responde a posicao)
        present = str(cfg.get('present', 'true')).lower()
        if present not in ('auto', 'true', 'false'):
            raise ValueError(f'gripper.present "{present}" invalido (use auto, true ou false)')
        self.present = present
        self.probe_period = float(cfg.get('probe_period', 10.0))
        self.absent_position = math.radians(float(cfg.get('absent_position', 0.0)))


class Passive:
    """Braco que a ponte so le e publica, sem mandar movimento nenhum.

    Feito para o braco esquerdo (2026-11-25): ele esta montado e ligado no
    mesmo Arduino, mas so o direito se mexe. A ponte pergunta a posicao dos
    motores dele devagar (poll_rate), so com o braco direito parado, um motor
    por vez (um servo que nao responde prende a serial por 250 ms). Com
    publish false, o /joint_states mostra as juntas em 0 (como as
    static_joints); true, depois de conferir zero/direction no braco.
    """

    def __init__(self, cfg):
        self.publish = bool(cfg.get('publish', False))
        self.poll_rate = float(cfg.get('poll_rate', 1.0))
        self.probe_period = float(cfg.get('probe_period', 10.0))   # motor que nao respondeu
        joints = cfg.get('joints') or {}
        self.motors = {str(name): Motor(str(name), c) for name, c in joints.items()}
        # juntas publicadas com o mesmo angulo (o segundo dedo copia o primeiro)
        self.also = {str(name): [str(n) for n in (c.get('also') or [])] for name, c in joints.items()}

    def joint_names(self):
        return list(self.motors) + [n for names in self.also.values() for n in names]


def load(path):
    with open(path, encoding='utf-8') as f:
        return ArmConfig(yaml.safe_load(f) or {})


def urdf_limits(urdf_xml):
    """Limites do URDF: {junta: (lower, upper, velocity)} das juntas com <limit>."""
    limits = {}
    for joint in ET.fromstring(urdf_xml).iter('joint'):
        lim = joint.find('limit')
        if lim is None or joint.get('type') not in ('revolute', 'prismatic'):
            continue
        limits[joint.get('name')] = (float(lim.get('lower', '-inf')), float(lim.get('upper', 'inf')),
                                     float(lim.get('velocity', 'inf')))
    return limits


def joint_limits(cfg, urdf=None):
    """Limites que valem no braco real: {junta: (min rad, max rad, vel rad/s)}.

    O que o motor permite (min/max do yaml), dentro do URDF (urdf_limits). A
    velocidade e a maxima do motor (devagar por enquanto, motion.max_speed).
    """
    urdf = urdf or {}
    out = {}
    for motor in cfg.all_motors():
        lo, hi = motor.joint_limits()
        speed = motor.joint_speed(float(motor.max_speed or cfg.max_speed))
        if motor.name in urdf:
            ulo, uhi, uvel = urdf[motor.name]
            lo, hi, speed = max(lo, ulo), min(hi, uhi), min(speed, uvel)
        if lo > hi:
            raise ValueError(f'{motor.name}: os limites do motor nao cruzam com os do URDF')
        out[motor.name] = (lo, hi, speed)
    return out
