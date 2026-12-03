"""Contas da ponte (sem ROS): angulos, formato das linhas, limites e o firmware imitado."""
import math
import os

import pytest
import yaml

from rosie_arm_bridge import protocol
from rosie_arm_bridge.fake_arm import Firmware, HOME, LIM

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config', 'right_arm.yaml')
INO_LIM = (0, 270, 210, 200, 155, 175, 84, 175, 90)    # LIM do Braco8J_V3_PWMSYNC.ino (J8 0-90 desde 2026-11-06; J6 0-100 desde 2026-11-20)
INO_HOME = (0, 70, 20, 110, 40, 80, 50, 95, 2)      # HOME do .ino (J6 ajustado no braco em 2026-11-20; J2 em 2026-11-22)
# juntas calibradas no braco: o zero do modelo (mao reta) nao e o HOME do firmware.
# J6: motor novo (2026-11-20) com o zero no HOME do firmware (36): nao entra aqui
CALIBRATED_ZERO = {}   # J4 trocado em 2026-11-18; J7 ajustado em 2026-11-20
# motores que nao descem ate 0 (o firmware so tem o limite de cima): J6 novo vai de 11 a 100
MOTOR_FLOOR = {}


def model_zero(j):
    return CALIBRATED_ZERO.get(j, INO_HOME[j])


def config(**changes):
    with open(CONFIG, encoding='utf-8') as f:
        data = yaml.safe_load(f)
    for section, values in changes.items():
        data[section].update(values)
    return protocol.ArmConfig(data)


class Clock:
    """Relogio que so anda quando o teste manda."""

    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def firmware(**kwargs):
    clock = Clock()
    fw = Firmware(clock=clock, **kwargs)
    return fw, clock


def send(fw, line):
    """Manda uma linha e devolve as respostas."""
    fw.take()
    fw.feed(line.encode() + b'\n')
    return fw.take()[0].decode().splitlines()


def armed(**kwargs):
    fw, clock = firmware(**kwargs)
    send(fw, 'CONFIRMHOME')
    send(fw, 'ARM')
    return fw, clock


def test_default_config_loads():
    cfg = protocol.load(CONFIG)
    assert len(cfg.motors) == 7
    assert cfg.gripper.joints == ['openarm_right_finger_joint1', 'openarm_right_finger_joint2']
    assert cfg.handshake
    assert cfg.gripper.present == 'auto'


def test_config_matches_the_firmware():
    """zero = HOME (ou a calibracao) e limites = LIM do .ino com 1 grau de folga; o fake_arm igual ao .ino."""
    cfg = protocol.load(CONFIG)
    assert LIM == INO_LIM and HOME == INO_HOME
    for motor in cfg.motors.values():
        j = int(motor.id)
        assert (motor.zero, motor.min, motor.max) == (model_zero(j), MOTOR_FLOOR.get(j, 0.0) + 1.0, INO_LIM[j] - 1.0)
    assert cfg.gripper.motor.id == '8'
    assert 0.0 <= cfg.gripper.motor.min < cfg.gripper.motor.max <= INO_LIM[8]


def test_home_is_the_zero_of_the_model():
    cfg = protocol.load(CONFIG)
    for motor in cfg.motors.values():
        assert motor.to_motor(0.0) == model_zero(int(motor.id))


def test_angle_round_trip_with_offset_direction_and_gear():
    motor = protocol.Motor('j', {'id': '3', 'zero': 120.0, 'direction': -1, 'gear': 2.0,
                                 'min': 0.0, 'max': 240.0})
    assert motor.to_motor(0.0) == pytest.approx(120.0)
    assert motor.to_motor(math.radians(10)) == pytest.approx(100.0)
    assert motor.to_joint(100.0) == pytest.approx(math.radians(10))
    # o motor vai de 0 a 240 graus: a junta de -60 a +60
    lo, hi = motor.joint_limits()
    assert (math.degrees(lo), math.degrees(hi)) == pytest.approx((-60.0, 60.0))
    assert motor.joint_rate(-20.0) == pytest.approx(math.radians(10))


def test_command_format():
    cfg = protocol.load(CONFIG)
    motor = cfg.motors['openarm_right_joint3']
    assert cfg.format(motor, 115.0, 10.0, 5.0) == 'J3:V10.0,J3:A115.0'


def test_pack_puts_the_ack_and_respects_the_line_limit():
    cfg = protocol.load(CONFIG)
    cmds = [cfg.format(m, 199.9, 30.0, 1.0) for m in cfg.all_motors()]
    lines = cfg.pack(cmds)
    assert len(lines) > 1
    for line in lines:
        assert line.endswith(',J1:POS')
        assert len(line) <= cfg.max_line
        assert len(line) < 127        # o limite do firmware
    joined = ','.join(lines)
    for cmd in cmds:
        assert cmd in joined


def test_pack_nothing():
    assert protocol.load(CONFIG).pack([]) == []


def test_max_line_too_small_is_refused():
    with pytest.raises(ValueError, match='max_line'):
        config(protocol={'max_line': 10})


def test_poll_skips_the_ack():
    cfg = protocol.load(CONFIG)
    cmds = cfg.poll_commands(cfg.motors.values())
    assert 'J1:POS' not in cmds
    assert cmds[0] == 'J2:POS' and cmds[-1] == 'J7:POS'


def test_replies_are_understood():
    cfg = protocol.load(CONFIG)
    assert cfg.parse('J3: 110.0 graus (ultima leitura/estimada) | max=200 | V=30.0') == ('3', 110.0)
    assert cfg.parse('J1: 70.0 graus (estimada) | max=270 | V=30.0 | MOVENDO') == ('1', 70.0)
    assert cfg.parse('J3 -> 115.0 graus, 500 ms') is None
    assert cfg.parse('J8: DESCONHECIDA | max=180 | V=30.0') is None
    assert cfg.unknown_id('J8: DESCONHECIDA | max=180 | V=30.0') == '8'
    assert cfg.unknown_id('Falha feedback J8') == '8'
    assert cfg.unknown_id('J3 -> 115.0 graus, 500 ms') is None
    assert cfg.ack_reply.search('J1: DESCONHECIDA | max=270 | V=30.0')
    assert not cfg.ack_reply.search('J1 -> 75.0 graus, 500 ms')
    assert cfg.routine.search('Velocidade atualizada')
    assert cfg.routine.search('J3 -> 115.0 graus, 500 ms')
    assert cfg.errors.search('ERRO: posicao desconhecida; consulte STATUS')
    assert cfg.errors.search('HOME abortado: leitura/limite J8')
    assert cfg.reset.search('BRACO 8 JUNTAS V3.0')
    assert cfg.enabled_reply.search('ARM: PWM habilitado. Posicao J1/J2 presumida HOME.')
    assert cfg.disabled_reply.search('PWM habilitado: NAO')


def test_repeated_id_is_refused():
    with open(CONFIG, encoding='utf-8') as f:
        data = yaml.safe_load(f)
    data['joints']['openarm_right_joint2']['id'] = '1'
    with pytest.raises(ValueError, match='repetido'):
        protocol.ArmConfig(data)


def test_limits_are_the_firmware_inside_the_urdf():
    urdf = """<robot name="r">
      <joint name="openarm_right_joint1" type="revolute"><limit lower="-1.0" upper="1.0" velocity="0.2"/></joint>
      <joint name="openarm_right_joint4" type="revolute"><limit lower="0.0" upper="2.4435" velocity="9"/></joint>
      <joint name="fixed" type="fixed"/>
    </robot>"""
    limits = protocol.joint_limits(protocol.load(CONFIG), protocol.urdf_limits(urdf))
    lo, hi, vel = limits['openarm_right_joint1']
    # o que for mais apertado: URDF (-1 a 1 rad) ou o motor (1 a 269 graus, com o gear da calibracao)
    motor = protocol.load(CONFIG).motors['openarm_right_joint1']
    m_lo, m_hi = motor.joint_limits()
    assert (lo, hi) == pytest.approx((max(-1.0, m_lo), min(1.0, m_hi)))
    assert vel == 0.2            # o URDF e mais devagar que o max_speed
    # J4: URDF 0 a 140; zero 40 (HOME da versao 4 do firmware, 2026-11-23): firmware -40 a 115, com 1 grau de folga: 114
    lo, hi, vel = limits['openarm_right_joint4']
    assert (math.degrees(lo), math.degrees(hi)) == pytest.approx((0.0, 114.0))   # J4 zero 40 (versao 4): 154 - 40
    assert vel == pytest.approx(math.radians(60.0))   # motion.max_speed


# ---------- firmware imitado (fake_arm) ----------
def test_boot_without_hand():
    fw, _ = firmware()
    text = fw.take()[0].decode()
    assert text.startswith('BRACO 8 JUNTAS V3.0\r\n')
    assert 'Falha feedback J8\r\n' in text
    assert 'J8: DESCONHECIDA' in text
    # 110 graus viram 458 unidades do servo (0,24 grau cada), que voltam como 109,9
    assert 'J3: 109.9 graus (ultima leitura/estimada) | max=200 | V=30.0' in text
    assert 'J1: DESCONHECIDA' in text
    assert text.endswith('PWM habilitado: NAO\r\n')


def test_j1_needs_arm_and_arm_needs_confirmhome():
    fw, _ = firmware()
    assert send(fw, 'ARM') == ['ARM recusado: desligamento anterior nao confirmado.']
    assert send(fw, 'J1:A75') == ['ERRO: posicao desconhecida; consulte STATUS']
    send(fw, 'CONFIRMHOME')
    assert send(fw, 'ARM')[0].startswith('ARM: PWM habilitado')
    assert send(fw, 'J1:POS')[0].startswith('J1: 70.0 graus (estimada)')
    assert send(fw, 'J1:A75') == ['J1 -> 75.0 graus, 167 ms']


def test_small_move_has_no_reply():
    fw, _ = firmware()
    assert send(fw, 'J3:A109.95') == []


def test_bus_move_takes_the_speed_and_the_servo_gets_there():
    fw, clock = firmware()
    assert send(fw, 'J3:V10.0,J3:A115.0') == ['Velocidade atualizada', 'J3 -> 115.0 graus, 508 ms']
    clock.t += 0.25
    half = float(send(fw, 'J3:POS')[0].split()[1])
    assert half == pytest.approx(112.5, abs=0.6)
    clock.t += 0.3
    assert float(send(fw, 'J3:POS')[0].split()[1]) == pytest.approx(115.0, abs=0.2)


def test_limits_and_speed_checks():
    fw, _ = firmware()
    assert send(fw, 'J6:A101') == ['ERRO: angulo fora do limite']
    assert send(fw, 'J3:V0') == ['Velocidade deve ser >0 e <=270']
    assert send(fw, 'J3:V2,J3:A0') == ['Velocidade atualizada', 'ERRO: tempo > 30s; aumente V ou divida movimento']
    assert send(fw, 'J9:POS') == ['Junta invalida']
    assert send(fw, 'PING') == ['Comando desconhecido']


def test_home_gives_up_without_the_hand():
    fw, _ = armed()
    assert send(fw, 'HOME') == ['HOME abortado: leitura/limite J8']
    assert send(fw, 'SHUTDOWN') == ['HOME abortado: leitura/limite J8']


def test_home_works_with_the_hand():
    fw, clock = armed(hand=True)
    send(fw, 'J3:A115')
    clock.t += 1.0
    fw.tick()
    assert send(fw, 'HOME')[-1] == 'HOME iniciado; aguarde mensagem de conclusao'
    clock.t += 1.0
    fw.tick()
    assert 'HOME concluido (J1/J2 somente estimados).' in fw.take()[0].decode()


def test_stop_makes_the_bus_servos_unknown():
    fw, _ = armed()
    assert send(fw, 'STOP')[0].startswith('STOP')
    assert send(fw, 'J3:A100') == ['ERRO: posicao desconhecida; consulte STATUS']
    assert send(fw, 'J3:POS')[0].startswith('J3: 109.9')
    assert send(fw, 'J3:A100')[0].startswith('J3 -> 100.0')


def test_too_long_line_runs_the_rest_as_another_line():
    """Por isso a ponte nunca passa de max_line: o resto vira outro comando."""
    fw, _ = firmware()
    replies = send(fw, 'X' * 128 + 'J3:POS')
    assert replies[0] == 'Linha longa demais'
    assert replies[1].startswith('J3: 109.9')


def test_talking_to_the_servos_takes_time():
    fw, _ = firmware()
    fw.take()
    fw.feed(b'J3:POS\n')
    assert fw.take()[1] == pytest.approx(0.016, abs=0.002)
    fw.feed(b'J8:POS\n')                # sem a mao: espera o tempo limite
    assert fw.take()[1] == pytest.approx(0.257, abs=0.002)
    fw.feed(b'J1:POS\n')                # J1 nao fala com os servos
    assert fw.take()[1] == 0.0


def test_second_line_waits_for_the_first():
    fw, _ = firmware()
    fw.take()
    rest = fw.feed(b'J3:POS\nJ4:POS\n')
    assert rest == b'J4:POS\n'
    assert fw.take()[0].decode().startswith('J3:')


def test_reading_over_the_limit_locks_the_joint():
    """Por isso o yaml deixa 1 grau de folga: J4 a 155 volta como 155,04 e o firmware trava."""
    fw, clock = firmware()
    send(fw, 'J4:A155')
    clock.t += 10.0
    assert send(fw, 'J4:POS')[0].startswith('J4: DESCONHECIDA')
    assert send(fw, 'J4:A100') == ['ERRO: posicao desconhecida; consulte STATUS']


def test_stuck_servo_does_not_move():
    fw, clock = firmware(stuck=4)
    send(fw, 'J4:A50')
    clock.t += 5.0
    assert send(fw, 'J4:POS')[0].startswith('J4: 40')


def test_object_stops_the_hand():
    fw, clock = firmware(hand=True, stop=70.0, closing=1.0)
    send(fw, 'J8:A45')
    clock.t += 5.0
    send(fw, 'J8:POS')
    send(fw, 'J8:A90')
    clock.t += 5.0
    assert float(send(fw, 'J8:POS')[0].split()[1]) == pytest.approx(70.0, abs=0.2)


def test_sagging_servo_stops_below_the_command():
    fw, clock = firmware(sag={4: 5.0})
    send(fw, 'J4:A100')
    clock.t += 10.0
    assert float(send(fw, 'J4:POS')[0].split()[1]) == pytest.approx(95.0, abs=0.2)


def test_hold_correct_pushes_a_sagging_motor_to_the_goal():
    """Motor com leitura que para 5 graus abaixo do pedido: a ponte manda alem ate ele chegar."""
    from types import SimpleNamespace
    from rosie_arm_bridge.arm_bridge_node import ArmBridge, MotorState

    cfg = config(motion={'hold_gain': 0.9, 'hold_max': 8.0})
    name = 'openarm_right_joint4'
    s = MotorState(cfg.motors[name], 0.0, 0.0, math.radians(110))
    shoulder = MotorState(cfg.motors['openarm_right_joint1'], 0.0, 0.0, math.radians(110))
    sent = []
    bridge = SimpleNamespace(cfg=cfg, motors={name: s, 'openarm_right_joint1': shoulder}, grips=[],
                             feedback=True, enabled=True, handshake=False,
                             write=lambda lines: sent.append(lines))
    for method in ('compensated', 'hold_correct', 'send', 'locked', 'grip_of'):
        setattr(bridge, method, getattr(ArmBridge, method).__get__(bridge))

    def read(now):
        """O que o servo faz: fica 5 graus abaixo do que foi mandado."""
        for m in (s, shoulder):
            m.est = m.measured = (m.sent if m is shoulder else m.sent - 5.0)
            m.measured_at = now

    bridge.send([(s, 130.0, 10.0), (shoulder, 100.0, 10.0)])
    s.goal_at = shoulder.goal_at = 0.0
    for step in range(1, 80):          # 20 s, 4 vezes por segundo
        now = step * 0.25
        read(now)
        bridge.hold_correct(now)
    assert s.goal == 130.0 and s.est == pytest.approx(130.0, abs=cfg.hold_deadband)
    assert s.bias == pytest.approx(5.0, abs=cfg.hold_deadband)
    # o ombro (sem leitura de verdade) nao e corrigido
    assert shoulder.bias == 0.0 and shoulder.sent == 100.0

    # preso (nao sobe de jeito nenhum): a correcao para em hold_max
    s.bias = 0.0
    for step in range(80, 200):
        now = step * 0.25
        s.est = s.measured = 110.0
        s.measured_at = now
        bridge.hold_correct(now)
    assert s.bias == pytest.approx(cfg.hold_max)


# ---------- dois bracos no mesmo Arduino (Rosie_16J_V4.ino, both_arms.yaml, 2026-11-25) ----------
BOTH = os.path.join(os.path.dirname(__file__), '..', 'config', 'both_arms.yaml')
# LIM e HOME do Rosie_16J_V4.ino: indice 1..8 = JD1..JD8 (direito), 9..16 = JE1..JE8 (esquerdo)
INO16_LIM = (0, 270, 210, 200, 155, 175, 84, 175, 87, 270, 220, 200, 155, 175, 84, 175, 84)
INO16_HOME = (0, 70, 20, 110, 40, 80, 20, 80, 84, 206, 215, 67, 60, 85, 25, 80, 80)


def firmware16(**kwargs):
    from rosie_arm_bridge.fake_arm import Firmware16
    clock = Clock()
    return Firmware16(clock=clock, **kwargs), clock


def test_fake_16_has_the_firmware_numbers():
    from rosie_arm_bridge.fake_arm import HOME16, LIM16
    assert LIM16 == INO16_LIM and HOME16 == INO16_HOME


def test_both_arms_right_arm_uses_the_firmware_home():
    """Braco direito do both_arms.yaml: zero = HOME do firmware novo; o resto igual ao right_arm.yaml."""
    one, both = protocol.load(CONFIG), protocol.load(BOTH)
    assert list(one.motors) == [n for n in both.motors if n.startswith('openarm_right')]
    for j, (name, m) in enumerate(one.motors.items(), 1):
        b = both.motors[name]
        assert b.id == f'D{j}'
        assert b.zero == INO16_HOME[j]
        assert b.min == 1.0 and b.max == INO16_LIM[j] - 1
        assert (b.direction, b.gear) == (m.direction, m.gear)
    g1, g2 = one.gripper, both.gripper
    assert g2.motor.id == 'D8' and g2.joints == g1.joints
    assert g2.motor.zero == INO16_HOME[8] and g2.motor.max == INO16_HOME[8] + 1 < INO16_LIM[8]
    assert (g2.motor.direction, g2.motor.gear) == (g1.motor.direction, g1.motor.gear)
    assert (g2.squeeze_per_nm, g2.max_squeeze, g2.speed, g2.close_speed) == (g1.squeeze_per_nm, g1.max_squeeze, g1.speed, g1.close_speed)
    for key in ('max_speed', 'goal_tolerance', 'hold_gain', 'feedback_lag', 'send_rate', 'poll_rate', 'max_line'):
        assert getattr(both, key) == getattr(one, key), key
    assert both.needs_enable == ['D1', 'D2', 'E1', 'E2'] and both.ack == 'JD1:POS'
    protocol.joint_limits(both)          # cruza com o URDF (senao levanta erro)


def urdf_file():
    # o modelo fica no rosie_moveit_config: no repositorio (ao lado desta pasta) ou no staging/arm_ws
    here = os.path.dirname(__file__)
    for path in (os.path.join(here, '..', '..', 'rosie_moveit_config', 'urdf', 'rosie_full.urdf'),
                 os.path.join(here, '..', '..', '..', 'arm_ws', 'src', 'rosie_moveit_config', 'urdf',
                              'rosie_full.urdf')):
        if os.path.exists(path):
            return path
    return None


def test_both_arms_left_moves_with_the_firmware_home():
    """Desde a tarde de 2026-11-25 o braco esquerdo se mexe: juntas em `joints`, garra em left_gripper."""
    cfg = protocol.load(BOTH)
    assert cfg.passive is None
    left = [m for n, m in cfg.motors.items() if n.startswith('openarm_left_joint')]
    assert [m.id for m in left] == [f'E{i}' for i in range(1, 8)]
    for j, m in enumerate(left, 9):
        assert m.zero == INO16_HOME[j] and m.min == 1.0 and m.max == INO16_LIM[j] - 1, m.name
    # o espelho do modelo ja inverte as juntas 1, 2, 3, 5, 6 e 7; o cotovelo nao (a confirmar no braco)
    assert [m.direction for m in left] == [1, 1, 1, -1, 1, 1, 1]
    g = cfg.left_gripper
    assert g is not None and g.motor.id == 'E8' and g.controller == 'openarm_left_gripper_controller'
    assert g.joints == ['openarm_left_finger_joint1', 'openarm_left_finger_joint2']
    assert g.motor.zero == INO16_HOME[16] and g.motor.max < INO16_LIM[16]
    # garra esquerda: 0 fechada, +45 aberta; fecha com o motor subindo ate o HOME (80)
    assert g.closed == 0.0 and g.open > 0 and g.motor.to_motor(g.closed) == INO16_HOME[16]
    assert g.motor.to_motor(g.open) < g.motor.to_motor(g.closed)
    assert cfg.gripper.controller == 'openarm_right_gripper_controller'
    assert [x.motor.id for x in cfg.grippers] == ['D8', 'E8']
    # o esquerdo nao esta nas static_joints (senao seria publicado duas vezes)
    assert not {n for n in cfg.motors if 'left' in n} & set(cfg.static_joints)
    limits = protocol.joint_limits(cfg)
    assert 'openarm_left_finger_joint1' in limits and 'openarm_left_joint7' in limits
    path = urdf_file()
    if path:
        urdf = protocol.urdf_limits(open(path, encoding='utf-8').read())
        protocol.joint_limits(cfg, urdf)          # cruza com o URDF (senao levanta erro)
        # ombro esquerdo: a faixa grande fica do lado espelhado do direito (com o direction
        # contrario, o JE2 so andaria 10 graus dentro do URDF)
        for i in (1, 2):
            r, l = cfg.motors[f'openarm_right_joint{i}'], cfg.motors[f'openarm_left_joint{i}']
            rlo, rhi = r.joint_limits()
            llo, lhi = l.joint_limits()
            assert rhi > 1.5 and llo < -1.5 and lhi < math.radians(50) and rlo > -math.radians(50), i


def test_unknown_motor_is_polled_rarely():
    """Braco sem energia: motor sem resposta so e perguntado de novo a cada unknown_poll_period."""
    assert protocol.load(BOTH).unknown_poll_period == 5.0
    assert protocol.load(CONFIG).unknown_poll_period == 5.0


def test_both_arms_replies_are_understood():
    cfg = protocol.load(BOTH)
    assert cfg.parse('JD3: 110.0 graus (ultima leitura/estimada) | max=200 | V=30.0') == ('D3', 110.0)
    assert cfg.parse('JE3: 90.5 graus (ultima leitura/estimada) | max=200 | V=30.0') == ('E3', 90.5)
    assert cfg.parse('J3: 110.0 graus (ultima leitura/estimada)') is None
    assert cfg.unknown_id('Falha feedback JE3') == 'E3'
    assert cfg.unknown_id('JE1: DESCONHECIDA | max=270 | V=30.0') == 'E1'
    assert cfg.moved.search('JD3 -> 115.0 graus, 508 ms').group('id') == 'D3'
    assert cfg.ack_reply.search('JD1: 70.0 graus (estimada) | max=270')
    assert not cfg.ack_reply.search('JE1: 70.0 graus (estimada) | max=270')
    assert cfg.reset.search('ROSIE 16 JUNTAS V4.0')
    assert cfg.enabled_reply.search('ARM: PWM habilitado. Posicao JD1/JD2/JE1/JE2 presumida HOME.')
    for line in ('Use JD1..JD8 ou JE1..JE8', 'Use JDx/JEx com :A, :V ou :POS',
                 'ERRO: envie ARM apos conferir JD1/JD2/JE1/JE2 fisicamente em HOME', 'Linha longa demais'):
        assert cfg.errors.search(line), line
    line = cfg.pack([cfg.format(cfg.motors['openarm_right_joint3'], 115.0, 10.0, 5.0)])
    assert line == ['JD3:V10.0,JD3:A115.0,JD1:POS']


def test_passive_joint_cannot_also_be_static_or_repeat_an_id():
    def passive_data():
        # o both_arms.yaml com o esquerdo de volta como so leitura (secao passive)
        with open(BOTH, encoding='utf-8') as f:
            data = yaml.safe_load(f)
        left = {n: data['joints'].pop(n) for n in list(data['joints']) if n.startswith('openarm_left')}
        data.pop('left_gripper')
        data['passive'] = {'joints': left}
        return data
    data = passive_data()
    assert protocol.ArmConfig(data).passive is not None
    data['static_joints'] = data['static_joints'] + ['openarm_left_joint3']
    with pytest.raises(ValueError, match='braco passivo'):
        protocol.ArmConfig(data)
    data = passive_data()
    data['passive']['joints']['openarm_left_joint3']['id'] = 'D3'
    with pytest.raises(ValueError, match='ID repetido'):
        protocol.ArmConfig(data)
    # garra esquerda com o mesmo ID de outro motor
    with open(BOTH, encoding='utf-8') as f:
        data = yaml.safe_load(f)
    data['left_gripper']['id'] = 'E7'
    with pytest.raises(ValueError, match='ID repetido'):
        protocol.ArmConfig(data)


def test_right_arm_yaml_has_no_passive_arm():
    """O yaml de hoje (um braco) continua sem o braco esquerdo: a ponte se comporta como antes."""
    assert protocol.load(CONFIG).passive is None


def test_firmware16_boot_and_each_arm():
    fw, clock = firmware16(hand=True, left_hand=True)
    text = fw.take()[0].decode()
    assert text.startswith('ROSIE 16 JUNTAS V4.0')
    assert 'JD6: 19.9 graus' in text and 'JE3: 67.0 graus' in text and 'JE8: 79.9 graus' in text
    out = send(fw, 'JD3:V10.0,JD3:A100.0,JD1:POS')
    assert out[0] == 'Velocidade atualizada' and out[1].startswith('JD3 -> 100.0 graus')
    assert out[-1] == 'JD1: DESCONHECIDA | max=270 | V=30.0'
    clock.t += 5.0
    assert float(send(fw, 'JD3:POS')[0].split()[1]) == pytest.approx(100.0, abs=0.3)
    assert float(send(fw, 'JE3:POS')[0].split()[1]) == pytest.approx(67.0, abs=0.3)
    assert send(fw, 'J3:POS') == ['Use JD1..JD8 ou JE1..JE8']
    assert send(fw, 'JD9:POS') == ['Use JD1..JD8 ou JE1..JE8']


def test_firmware16_arm_powers_the_four_shoulders_once():
    fw, _ = firmware16()
    assert send(fw, 'JE1:A200') == ['ERRO: posicao desconhecida; consulte STATUS']
    assert send(fw, 'ARM') == ['ARM recusado: desligamento anterior nao confirmado.']
    send(fw, 'CONFIRMHOME')
    assert send(fw, 'ARM') == ['ARM: PWM habilitado. Posicao JD1/JD2/JE1/JE2 presumida HOME.']
    assert send(fw, 'JE1:POS')[0].startswith('JE1: 206.0 graus (estimada)')
    assert send(fw, 'JE2:POS')[0].startswith('JE2: 215.0 graus (estimada)')
    send(fw, 'DISARM')
    # o ARM vale uma vez: precisa de outro CONFIRMHOME
    assert send(fw, 'ARM') == ['ARM recusado: desligamento anterior nao confirmado.']


def test_firmware16_left_without_servos_and_long_line():
    fw, _ = firmware16(hand=True, left_bus=False)
    text = fw.take()[0].decode()
    assert 'Falha feedback JE3' in text and 'JE3: DESCONHECIDA' in text and 'Falha feedback JD3' not in text
    # linha maior que 255: jogada fora inteira (a V4 de um braco executava o resto)
    assert send(fw, 'X' * 300 + ',JD3:POS') == ['Linha longa demais']


# ---------- firmware v7 (Rosie_16J_V7, malha de controle; v7.1 adaptada para a ponte) ----------
def firmware7(**kwargs):
    from rosie_arm_bridge.fake_arm import Firmware7
    clock = Clock()
    fw = Firmware7(clock=clock, **kwargs)
    run_for(fw, clock, 2.0)  # leitura inicial dos 12 servos (sem travar o Arduino)
    return fw, clock


def run_for(fw, clock, dt, step=0.005):
    """O tempo passa aos poucos e o loop do Arduino roda (as respostas da Hiwonder chegam)."""
    end = clock.t + dt
    while clock.t < end:
        clock.t += step
        fw.tick()


def later(fw, clock, dt=0.05):
    run_for(fw, clock, dt)
    return fw.take()[0].decode().splitlines()


def test_both_arms_polls_one_motor_per_line():
    cfg = protocol.load(BOTH)
    m = cfg.motors['openarm_right_joint3']
    assert cfg.poll_each and cfg.poll.format(id=m.id) == 'JD3:POS'
    ack = cfg.poll_ack(m)
    assert ack.search('JD3: 109.9 graus (ultima leitura/estimada) | max=200 | V=30.0')
    assert ack.search('JD3: DESCONHECIDA | max=200 | V=30.0')
    assert not ack.search('Falha feedback JD3') and not ack.search('JD1: 70.0 graus (estimada)')
    assert cfg.errors.search('BUS ocupado; aguarde conclusao ou STOP')
    assert cfg.reset.search('ROSIE 16 JUNTAS V7.1') and cfg.reset.search('ROSIE 16 JUNTAS V7.0')
    # o yaml de um braco continua com tudo numa linha
    assert not protocol.load(CONFIG).poll_each


def test_firmware7_boot_reads_then_prints_status():
    fw, _ = firmware7(hand=True, left_hand=True)
    text = fw.take()[0].decode().splitlines()
    assert text[0] == 'ROSIE 16 JUNTAS V7.1'
    assert text[4] == 'STATUS:REAL - leitura BUS das juntas paradas'
    assert text[5] == 'STATUS - posicoes armazenadas/estimadas; sem consulta BUS'
    assert 'JD3: 109.9 graus (ultima leitura/estimada) | max=200 | V=30.0' in text
    assert text[-1] == 'PWM habilitado: NAO'


def test_firmware7_several_pos_in_one_line_get_bus_busy():
    """Por isso a ponte manda um POS por linha com o v7."""
    fw, clock = firmware7(hand=True)
    fw.take()
    assert send(fw, 'JD2:POS,JD3:POS,JD4:POS,JD1:POS') == [
        'JD2: DESCONHECIDA | max=210 | V=30.0',
        'BUS ocupado; aguarde conclusao ou STOP', 'BUS ocupado; aguarde conclusao ou STOP']
    assert later(fw, clock) == ['JD3: 109.9 graus (ultima leitura/estimada) | max=200 | V=30.0']
    assert send(fw, 'JD4:POS') == []
    assert later(fw, clock) == ['JD4: 40.1 graus (ultima leitura/estimada) | max=155 | V=30.0']


def test_firmware7_pos_reads_the_servo_while_moving():
    fw, clock = firmware7(hand=True)
    fw.take()
    send(fw, 'JD3:V10.0,JD3:A120.0,JD1:POS')
    clock.t += 0.5
    send(fw, 'JD3:POS')
    line = later(fw, clock)[0]
    assert line.startswith('JD3: 11') and line.endswith('| MOVENDO')      # leitura do servo, ~115
    # a v7.0 original mostrava a estimativa, sem ler
    fw0, clock0 = firmware7(hand=True, v70=True)
    fw0.take()
    send(fw0, 'JD3:V10.0,JD3:A120.0,JD1:POS')
    clock0.t += 0.5
    assert send(fw0, 'JD3:POS')[0] == 'Junta em movimento; exibindo estimativa'


def test_firmware7_missing_servo_answers_unknown():
    fw, clock = firmware7(hand=False, left_bus=False)
    fw.take()
    send(fw, 'JD8:POS')
    assert later(fw, clock, 0.3) == ['Falha feedback JD8', 'JD8: DESCONHECIDA | max=87 | V=30.0']
