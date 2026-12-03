#!/usr/bin/env python3
"""
arm_jog
-------
Mexe o braco real junta por junta, devagar, pela ponte (o arm_bridge
precisa estar rodando). Angulos em graus da junta do URDF; a ponte converte
para o motor, respeita os limites e usa motion.first_speed.

  ros2 run rosie_arm_bridge arm_jog status            # STATUS do Arduino + resumo da ponte
  ros2 run rosie_arm_bridge arm_jog enable            # libera J1/J2 (pergunta antes; --yes nao pergunta)
  ros2 run rosie_arm_bridge arm_jog show              # angulos agora (junta e motor)
  ros2 run rosie_arm_bridge arm_jog j4 30             # junta 4 a 30 graus
  ros2 run rosie_arm_bridge arm_jog j1 10 j2 15       # varias juntas juntas
  ros2 run rosie_arm_bridge arm_jog gripper -30       # garra (-45 aberta, 0 fechada)
  ros2 run rosie_arm_bridge arm_jog home              # braco direito todo em 0 (posicao inicial)
  ros2 run rosie_arm_bridge arm_jog stop              # para onde esta
  ros2 run rosie_arm_bridge arm_jog raw "J3:POS"      # linha direta para o Arduino (SEM limites)
  ros2 run rosie_arm_bridge arm_jog --config both_arms show   # com o yaml dos dois bracos

Com o both_arms.yaml (2026-11-25) os dois bracos andam: j1..j7 e gripper sao do
direito; e1..e7 e egripper (ou egarra) do esquerdo (o "e" de esquerdo):

  ros2 run rosie_arm_bridge arm_jog --config both_arms e2 -20      # ombro esquerdo para fora
  ros2 run rosie_arm_bridge arm_jog --config both_arms egripper 30 # garra esquerda (0 fechada, 45 aberta)
  ros2 run rosie_arm_bridge arm_jog --config both_arms home left   # so o esquerdo em 0
  ros2 run rosie_arm_bridge arm_jog --config both_arms home both   # os dois em 0
"""
import math
import os
import sys
import time

import rclpy
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger

from rosie_arm_bridge import protocol


def arm_joints(cfg, side):
    """Juntas de um braco: side 'right' (j1..j7) ou 'left' (e1..e7)."""
    return [n for n in cfg.motors if n.startswith(f'openarm_{side}_joint')] or \
        ([] if side == 'left' else [n for n in cfg.motors if 'left' not in n])


def joint_name(cfg, short):
    """j1..j7, e1..e7 (esquerdo), gripper, egripper ou o nome completo -> nome da junta no URDF."""
    if short in cfg.motors or any(short in g.joints for g in cfg.grippers):
        return short
    low = short.lower()
    if low in ('gripper', 'garra') and cfg.gripper:
        return cfg.gripper.joints[0]
    if low in ('egripper', 'egarra') and cfg.left_gripper:
        return cfg.left_gripper.joints[0]
    for prefix, side in (('j', 'right'), ('e', 'left')):
        names = arm_joints(cfg, side)
        if low.startswith(prefix) and low[1:].isdigit() and 1 <= int(low[1:]) <= len(names):
            return names[int(low[1:]) - 1]
    left = ', e1..e7, egripper' if arm_joints(cfg, 'left') else ''
    raise SystemExit(f'junta desconhecida: {short} (use j1..j7, gripper{left} ou o nome do URDF)')


def wait_publisher(node, pub, seconds=3.0):
    end = time.time() + seconds
    while pub.get_subscription_count() == 0 and time.time() < end:
        rclpy.spin_once(node, timeout_sec=0.1)
    if pub.get_subscription_count() == 0:
        raise SystemExit('arm_bridge nao esta rodando')


def show(node, cfg):
    got = []
    node.create_subscription(JointState, '/joint_states', got.append, 10)
    end = time.time() + 3.0
    while not got and time.time() < end:
        rclpy.spin_once(node, timeout_sec=0.1)
    if not got:
        raise SystemExit('nada em /joint_states (o arm_bridge esta rodando?)')
    pos = dict(zip(got[-1].name, got[-1].position))
    shorts = {cfg.gripper.motor.name: 'gripper'} if cfg.gripper else {}
    if cfg.left_gripper:
        shorts[cfg.left_gripper.motor.name] = 'egripper'
    for prefix, side in (('j', 'right'), ('e', 'left')):
        shorts.update({n: f'{prefix}{i}' for i, n in enumerate(arm_joints(cfg, side), 1)})
    for motor in cfg.all_motors():
        if motor.name in pos:
            short = shorts.get(motor.name, motor.name)
            rad = pos[motor.name]
            print(f'{short:8s} {motor.name:28s} junta {math.degrees(rad):7.1f}   '
                  f'motor {motor.id} {motor.to_motor(rad):7.1f}')
    if cfg.passive:
        note = '' if cfg.passive.publish else '  (publish: false: publicado em 0, veja arm_jog status)'
        print(f'braco esquerdo, so leitura{note}')
        for i, motor in enumerate(cfg.passive.motors.values(), 1):
            if motor.name in pos:
                rad = pos[motor.name]
                print(f'esq j{i:<4d} {motor.name:28s} junta {math.degrees(rad):7.1f}   '
                      f'motor {motor.id} {motor.to_motor(rad):7.1f}')


def call(node, service, timeout=10.0):
    """Chama um servico da ponte e devolve a resposta."""
    client = node.create_client(Trigger, service)
    if not client.wait_for_service(timeout_sec=3.0):
        raise SystemExit('arm_bridge nao esta rodando')
    future = client.call_async(Trigger.Request())
    rclpy.spin_until_future_complete(node, future, timeout_sec=timeout)
    if future.result() is None:
        raise SystemExit('sem resposta da ponte')
    return future.result()


def enable(node, cfg, yes):
    """Libera J1/J2: o firmware passa a supor que eles estao na posicao inicial."""
    # com os dois bracos, o ARM liga tambem o ombro esquerdo (passive)
    motors = list(cfg.motors.values()) + (list(cfg.passive.motors.values()) if cfg.passive else [])
    where = ', '.join(f'J{m.id} em {m.zero:.0f} graus' for m in motors if m.id in cfg.needs_enable)
    print(f'O Arduino nao le a posicao destas juntas e vai SUPOR: {where}.\n'
          'Se nao estiverem assim, elas pulam para la de uma vez ao liberar.')
    if not yes:
        print('Conferiu com os olhos, braco apoiado e caminho livre? [s/N] ', end='', flush=True)
        if sys.stdin.readline().strip().lower() not in ('s', 'sim', 'y', 'yes'):
            raise SystemExit('nada foi mandado')
    res = call(node, '/rosie/arm/enable')
    print(res.message)
    if not res.success:
        raise SystemExit('nao liberou')
    print('liberado')


def main():
    args = sys.argv[1:]
    if not args or args[0] in ('-h', '--help'):
        print(__doc__)
        return
    # --config <yaml ou nome no pacote>: o mesmo que a ponte usa (padrao right_arm)
    config = 'right_arm'
    if '--config' in args:
        i = args.index('--config')
        if i + 1 >= len(args):
            raise SystemExit('--config precisa do yaml (ex.: --config both_arms)')
        config = args[i + 1]
        del args[i:i + 2]
    if os.sep not in config and not config.endswith('.yaml'):
        config = os.path.join(get_package_share_directory('rosie_arm_bridge'), 'config', config + '.yaml')
    rclpy.init()
    node = Node('arm_jog')
    cfg = protocol.load(config)
    try:
        if args[0] == 'show':
            show(node, cfg)
        elif args[0] == 'stop':
            print(call(node, '/rosie/arm/hold').message)
        elif args[0] == 'status':
            print(call(node, '/rosie/arm/status').message)
        elif args[0] == 'enable':
            enable(node, cfg, '--yes' in args[1:])
        elif args[0] == 'raw':
            pub = node.create_publisher(String, '/rosie/arm/raw', 10)
            wait_publisher(node, pub)
            pub.publish(String(data=' '.join(args[1:])))
        else:
            msg = JointState()
            if args[0] == 'home':
                # home = braco direito (como antes); home left / home both
                side = args[1] if len(args) > 1 else 'right'
                if side not in ('right', 'left', 'both'):
                    raise SystemExit('use: home, home left ou home both')
                msg.name = [n for s in (('right', 'left') if side == 'both' else (side,))
                            for n in arm_joints(cfg, s)]
                if not msg.name:
                    raise SystemExit(f'sem juntas do braco {side} neste yaml')
                msg.position = [0.0] * len(msg.name)
            else:
                if len(args) % 2:
                    raise SystemExit('use pares: junta angulo (ex.: j4 30)')
                for short, deg in zip(args[::2], args[1::2]):
                    msg.name.append(joint_name(cfg, short))
                    msg.position.append(math.radians(float(deg)))
            pub = node.create_publisher(JointState, '/rosie/arm/jog', 10)
            wait_publisher(node, pub)
            pub.publish(msg)
            print(f'mandado (a {cfg.first_speed:.0f} graus/s): '
                  + ', '.join(f'{n} {math.degrees(p):.1f}' for n, p in zip(msg.name, msg.position)))
        # da tempo de a mensagem sair antes de fechar
        end = time.time() + 0.3
        while time.time() < end:
            rclpy.spin_once(node, timeout_sec=0.05)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
