#!/usr/bin/env python3
"""Recebe uma bolsa da mao de uma pessoa e deixa no chao (braco direito).

Prova 5.1 do regulamento RoboCup@Home 2026 (Human Robot Interaction
Challenge): o segundo convidado traz uma bolsa, o robo pega da mao dele,
segue o dono da casa e deixa a bolsa no chao onde o dono mandar. Para os
pontos do recebimento, o robo mostra que esta pronto (garra aberta e parada
perto da mao), quem completa a entrega e a pessoa, e o robo pode avisar antes
de fechar a garra ("I will close my gripper in 3 seconds"). Pedir para a
pessoa por a bolsa no corpo do robo nao vale ponto.

Precisa rodando: robo (Gazebo ou real) e move_group. A visao
(rosie_perception) e opcional: com ela, o robo confere se a pessoa esta longe
o bastante antes de esticar o braco.

  ros2 run rosie_moveit_config bag_task.py receive          # pega da mao, volta para a posicao inicial com ela
  ros2 run rosie_moveit_config bag_task.py place            # deixa no chao, volta para a posicao inicial
  ros2 run rosie_moveit_config bag_task.py drop             # solta no chao na frente, do lado direito
  ros2 run rosie_moveit_config bag_task.py receive place    # os dois em seguida (teste)
  ros2 run rosie_moveit_config bag_task.py receive --no-drive   # a base nao anda

Pelo manipulation_server: acao /rosie/manipulation (ManipulationTask) com
command "receive_bag" ou "place_bag"; soltar na frente (drop) tem acao
propria: /rosie/manipulation/drop_object (DropObject, goal vazio).

Receber (receive_bag), movimento pedido pelo Joao em 2026-11-22:
  1. com a visao, confere se a pessoa a frente esta longe da ponta dos dedos
     do braco esticado (perto demais: a base recua; sem poder andar, falha
     com person_too_close)
  2. levanta o braco um pouco para o lado (BAG_SIDE) e fica assim
  3. estica para a frente sem esticar tudo, com o cotovelo meio dobrado
     (BAG_REACH): a garra fica na altura da mao de uma pessoa em pe
  4. la em cima, leva o braco um pouco para o meio (BAG_MIDDLE: a garra vai
     ~12 cm para a frente do robo)
  5. abre a garra so um pouco (bag_open graus por dedo), pede a bolsa
     (say_topic) e espera bag_wait segundos (5); bag_countdown segundos antes
     de fechar, avisa que vai fechar
  6. fecha devagar e volta com a bolsa pelo mesmo caminho da subida, ao
     contrario (meio -> esticado), e para com o braco aberto para o lado e o
     cotovelo dobrado (BAG_HOLD). Desde 2026-11-25 (pedido do Joao) NAO desce
     para a posicao inicial: la a garra fica baixa e a bolsa arrasta no chao.
     O drop (ou o place_bag) comeca dessa posicao.

Deixar (place_bag):
  1. abaixa o braco ao lado do robo, quase esticado para baixo e um pouco
     para fora (a bolsa pendurada chega perto do chao, longe da base)
  2. espera a bolsa parar, abre a garra, tira os dedos da alca (recua ao
     longo dos dedos) e volta para a posicao inicial com a garra fechada

Soltar na frente (drop, pedido do Joao em 2026-11-23): a navegacao leva o
robo ate o lugar. Desde 2026-11-25 (pedido do Joao: nao so levantar o braco
para a frente) o braco primeiro vai um pouco para o lado direito, igual ao
comeco do receive_bag (BAG_SIDE; depois do receive_bag o braco ja esta
para o lado, em BAG_HOLD, e vai direto), depois estica para a frente com o ombro
ainda aberto para a direita (DROP: garra ~20 cm para fora da lateral da
base, ponta dos dedos ~15 cm a frente da base e ~0,56 m do chao), solta como
o place_bag e volta pelo mesmo caminho (lado -> posicao inicial). A base nao
anda e nao procura lugar (diferente do place). Vale para a bolsa ou qualquer
objeto na garra.

Parametros (alem dos do pick_object.py):
  bag_grip ("vertical")  vertical: os dedos fecham de cima para baixo (a alca
                         entra deitada, atravessada na frente da garra);
                         horizontal: fecham dos lados, como na pega da garrafa
  bag_open (20.0)        quanto cada dedo abre para receber (graus; aberta inteira = 45)
  bag_wait (5.0)         segundos entre abrir a garra e fechar
  bag_feel (0.0)         rad que o braco ou um dedo precisa sair do lugar para
                         fechar antes (a bolsa chegou); 0 = espera bag_wait inteiro
  bag_countdown (3.0)    segundos entre o aviso e fechar a garra (dentro de bag_wait)
  say_topic ("/rosie/interaction/say")  onde o robo fala (tts_node da
                         Interaction); vazio = so escreve no log
"""
import argparse
import json
import math
import sys
import threading
import time

import numpy as np
import rclpy
from rclpy.executors import MultiThreadedExecutor
from sensor_msgs.msg import JointState
from std_msgs.msg import Float64MultiArray, String

import pick_object as po
from pick_object import (
    BASE,
    CAMERA,
    EE_LINK,
    GRIPPER_OPEN,
    GRIPPER_REST,
    GRIPPER_TOUCH,
    ManipulationError,
    PickObject,
)

BAG = 'bag'
SAY_TOPIC = '/rosie/interaction/say'
PERSONS_TOPIC = '/rosie/vision/persons'
# Braco real: a ponte (rosie_arm_bridge) leva a garra ate um angulo por este
# topico; no Gazebo ninguem escuta e a garra e comandada por forca
JOG_TOPIC = '/rosie/arm/jog'
FINGERS = ('openarm_right_finger_joint1', 'openarm_right_finger_joint2')

# Receber (pedido do Joao, 2026-11-22). Juntas 1..7 em graus (vira rad abaixo).
# 1o: o braco sobe um pouco para o lado, reto (ombro 30 graus para fora).
BAG_SIDE = [0, 30, 0, 0, 0, 0, 0]
# 2o: com o ombro ainda para o lado, estica para a frente sem esticar tudo:
# ombro 60 graus para a frente, cotovelo dobrado 50. No fake_arm (medidas do
# braco real de 2026-11-16) a base da garra fica a 0,94 m do chao, 0,29 m a
# frente e 0,37 m a direita do centro da base, apontando para a frente e ~25
# graus para fora (quase na horizontal); a ponta dos dedos fica em x 0,49 m.
# vertical: antebraco girado 90 graus (junta 5) e punho -20 (junta 7) para os
# dedos fecharem de cima para baixo (a alca entra deitada, atravessada na
# frente da garra). horizontal: dedos dos lados, punho 20 graus (junta 6) para
# a garra ficar na horizontal. A junta 7 deste braco muda para onde a garra
# aponta; quem gira a garra no proprio eixo e a junta 5.
#
# 2026-11-25 (pedido do Joao: no braco real o braco ficava alto demais), 2a versao: ombro 40
# para a frente (era 60), cotovelo 40 (era 50): o antebraco aponta 10 graus para baixo e o
# punho compensa (junta 7 +10; na horizontal, junta 6 -10) para os dedos ficarem deitados. A
# garra desce de 0,94 para 0,78 m do chao (no meio: 0,92 -> 0,75 m); a ponta dos dedos fica
# a x 0,51 m (antes 0,54). Calculado pelo MoveIt (/compute_fk) com o modelo do braco real.
# 1a versao (60/30, garra a 0,84 m): o Joao achou ainda alto. Copias: bag_task.py.antes-braco-
# horizontal (original) e .antes-braco-baixo (1a versao).
BAG_REACH = {
    'vertical': [40, 30, 0, 40, 90, 0, 10],
    'horizontal': [40, 30, 0, 40, 0, -10, 0],
}
# Postura de antes (cotovelo 50): so para a bolsa voltar segurada como antes (BAG_HOLD, abaixo)
BAG_REACH_HIGH = {
    'vertical': [60, 30, 0, 50, 90, 0, -20],
    'horizontal': [60, 30, 0, 50, 0, 20, 0],
}
# 3o: la em cima, o braco vai um pouco para o meio: o ombro abre menos para o
# lado (junta 2 de 30 para 10 graus). No fake_arm a base da garra vai de y
# -0,37 para -0,25 m (12 cm para o meio), fica a 0,92 m do chao, 0,33 m a
# frente, apontando reto para a frente; os dedos continuam fechando de cima
# para baixo (vertical). A volta faz o caminho ao contrario.
BAG_MIDDLE = {
    'vertical': [40, 10, 0, 40, 90, 0, 10],
    'horizontal': [40, 10, 0, 40, 0, -10, 0],
}
BAG_SIDE = [math.radians(v) for v in BAG_SIDE]
BAG_REACH = {k: [math.radians(v) for v in q] for k, q in BAG_REACH.items()}
BAG_MIDDLE = {k: [math.radians(v) for v in q] for k, q in BAG_MIDDLE.items()}
# Pessoa perto (2026-11-25, pedido do Joao: quem entrega a bolsa fica perto do robo): o mesmo
# braco (antebraco 10 graus para baixo, dedos deitados) cada vez menos esticado. (ombro J1,
# cotovelo J4) em graus; o primeiro e o BAG_REACH/BAG_MIDDLE de cima. Ponta dos dedos no meio,
# pelo MoveIt com o modelo do braco real: x 0,51 / 0,48 / 0,44 / 0,41 m do centro da base
# (frente da base: 0,205), garra a 0,75 / 0,73 / 0,71 / 0,70 m do chao. keep_clear_of_person
# escolhe o mais esticado que deixa BAG_PERSON_MARGIN entre a ponta dos dedos e a pessoa.
BAG_LEVELS = [(40, 40), (30, 50), (20, 60), (10, 70)]


def _bag_pose(j1, j2, j4, grip):
    """Postura de receber (graus -> rad): vertical = antebraco girado 90 e punho +10;
    horizontal = punho (junta 6) -10."""
    q = [j1, j2, 0, j4, 90, 0, 10] if grip == 'vertical' else [j1, j2, 0, j4, 0, -10, 0]
    return [math.radians(v) for v in q]


BAG_REACH_LEVELS = [{g: _bag_pose(j1, 30, j4, g) for g in ('vertical', 'horizontal')} for j1, j4 in BAG_LEVELS]
BAG_MIDDLE_LEVELS = [{g: _bag_pose(j1, 10, j4, g) for g in ('vertical', 'horizontal')} for j1, j4 in BAG_LEVELS]
BAG_REACH_HIGH = {k: [math.radians(v) for v in q] for k, q in BAG_REACH_HIGH.items()}
# 4o (depois de fechar na alca): segurando a bolsa, o braco volta ate esticado
# (BAG_REACH) e desce so o ombro para a frente (junta 1 de 60 para 0 graus),
# mantendo o braco aberto para o lado (junta 2, 30 graus), o cotovelo dobrado
# (junta 4, 50 graus) e a garra como estava. Pedido do Joao em 2026-11-25: na
# posicao inicial a garra fica a 0,44 m do chao e a bolsa arrasta. Conta pelo
# modelo do braco real (medidas de 2026-11-16): meio da palma a 0,59 m do chao,
# x 0,14 m, y -0,40 m (a lateral direita da base fica em y -0,205); ponta dos
# dedos a 0,47 m do chao. Uma bolsa com alca de 10 cm e 25 cm de altura fica
# ~24 cm acima do chao.
# 2026-11-25: continua a de antes (cotovelo 50, punho -20), feita da postura de antes (BAG_REACH_HIGH):
# com o cotovelo 30, a garra ficaria mais baixa e a bolsa poderia arrastar
BAG_HOLD = {k: [0.0] + q[1:] for k, q in BAG_REACH_HIGH.items()}
# Abrindo so um pouco: velocidade dos dedos no braco real (rad/s do dedo; a
# ponte limita o motor em max_speed) e tempo maximo esperando chegar no angulo
BAG_OPEN_SPEED = 0.4
BAG_OPEN_TIME = 4.0
# Dedo a menos disso (graus) do angulo pedido conta como chegou
BAG_OPEN_TOL = 3.0
# Depois de fechar: espera ate isso (s) os dedos pararem antes de voltar
BAG_CLOSE_SETTLE = 3.0
# Folga entre a ponta dos dedos (braco esticado) e a pessoa a frente (0,10 ate 2026-11-25)
BAG_PERSON_MARGIN = 0.08
# A base recua no maximo isso para longe da pessoa
BAG_MAX_BACK_UP = 0.40
# Pessoa conta se estiver na frente do robo: ate isso para cada lado (ate 2026-11-25; agora
# so na faixa do braco, abaixo)
BAG_PERSON_SIDE = 0.60
# Faixa do braco direito: a pessoa so conta se o meio dela estiver ate isso para cada lado da
# garra (meio do corpo + metade dos ombros + folga). Antes contava qualquer pessoa ate 0,60 m
# para cada lado do robo, e alguem sentado a esquerda (0,43 m) barrava a entrega (2026-11-25).
BAG_PERSON_HALF = 0.30
# Mensagem da visao mais velha que isso nao vale (visao parada)
BAG_VISION_AGE = 2.0
# Com bag_feel: espera o braco parar antes de medir onde ele esta
BAG_SETTLE = 1.0
# Para soltar: cada dedo abre pelo menos isso (rad) antes de a garra sair
BAG_RELEASE_OPEN = 0.15
# Deixar no chao: posturas do braco (juntas 1..7, rad), tentadas na ordem.
# Quase esticado para baixo, ombro 11 a 20 graus para a frente (junta 1) e
# 29 a 40 graus para fora (junta 2: o braco passa longe da lateral da base),
# cotovelo pouco dobrado (junta 4). No fake_arm (medidas do braco real de
# 2026-11-16) a primeira deixa a base da garra a 0,59 m do chao (base_link fica
# no chao), 0,40 m a direita do centro da base, e a ponta dos dedos a 0,42 m,
# apontando para baixo e para fora: uma bolsa pendurada pela alca chega perto
# do chao. Conferir com a bolsa da prova.
BAG_DROP = [
    [0.20, 0.50, 0.0, 0.25, 0.0, 0.0, 0.0],
    [0.25, 0.60, 0.0, 0.35, 0.0, 0.0, 0.0],
    [0.35, 0.70, 0.0, 0.50, 0.0, 0.0, 0.0],
]
# Soltar no chao na frente do robo, do lado direito (drop, pedido do Joao em
# 2026-11-23: a navegacao leva o robo ate o lugar). Desde 2026-11-25 (pedido do
# Joao) o braco passa antes por BAG_SIDE (um pouco para o lado, como no
# receive_bag) e estica para a frente com o ombro ainda 30 graus para fora
# (junta 2). Juntas 1..7 em graus (vira rad abaixo), tentadas na ordem.
# Conta pelo modelo do braco real (medidas de 2026-11-16): a primeira deixa a
# base da garra em x 0,23 m, y -0,41 m (~20 cm para fora da lateral direita da
# base, que fica em y -0,205), 0,71 m do chao, e a ponta dos dedos em x 0,35 m,
# 0,56 m do chao. A antiga (ombro 0 graus para fora: garra na linha da beirada
# direita da base, y -0,19) deixava a bolsa pendurada raspando na frente da
# base. As outras: ombro 20 graus para fora (garra em y -0,34) e cotovelo um
# pouco dobrado.
# 2026-11-25 (pedido do Joao: braco mais para baixo, perto de como fica no home): ombro 25 graus
# para a frente (era 50), 30 para fora como antes, punho reto; depois a mao inclina (DROP_TILT).
# Pelo MoveIt (modelo do braco real): garra a 0,60 m do chao (era 0,71), x 0,10, y -0,41; com a
# mao inclinada os dedos apontam 62 graus para baixo (para baixo e um pouco para fora, sem voltar
# para o robo) e a ponta fica a 0,41 m do chao (era 0,50), ~30 cm para fora da lateral da base.
# Copia de antes: bag_task.py.antes-drop-baixo (DROP [50,30,0,0,0,10,0], DROP_TILT 40).
DROP = [
    [25, 30, 0, 0, 0, 0, 0],
    [25, 20, 0, 0, 0, 0, 0],
    [20, 30, 0, 15, 0, 0, 0],
]
DROP = [[math.radians(v) for v in q] for q in DROP]
# Depois de chegar no DROP, o punho (junta 6) vai para isso e a mao inclina para baixo (pedido
# do Joao em 2026-11-25): com o DROP de agora, os dedos passam de 52 para 62 graus abaixo da
# horizontal (pelo MoveIt, modelo do braco real; ponta dos dedos a 0,41 m do chao, fora da lateral
# da base). Limite do URDF: 45. Depois abre, fecha a mao ali mesmo e volta (sem recuar ao longo
# dos dedos).
DROP_TILT = math.radians(20)   # 2026-11-25: 20 com o ombro a 25 (com 40, os dedos voltavam para o robo)
# Espera a bolsa parar de balancar (e apoiar no chao) antes de abrir
BAG_REST = 1.0
# Saindo da alca: depois de abrir, a garra recua isso em linha reta ao longo
# dos dedos (os dedos apontam para baixo: a alca frouxa escorrega pela ponta).
# Medido no planejador com os limites do braco real: 10 cm termina com o ombro
# (junta 1) em -28 graus; 20 cm levava o ombro ao limite (-48) e o cotovelo a 114.
BAG_SLIDE_OUT = 0.10

GRIPS = ('vertical', 'horizontal')
MESSAGES = {
    'ready': 'I am ready. Please put the bag handle in my gripper.',
    'closing': 'I will close my gripper in {s} seconds, please be careful.',
    'thanks': 'Thank you. You can let go of the bag.',
    'not_grasped': 'I could not hold the bag. Please put the handle in my gripper again.',
    'placed': 'I left the bag here.',
}


class BagTask(PickObject):
    def __init__(self, name='bag_task'):
        super().__init__(name)
        self.holding = ''
        for param, default in (('bag_grip', 'vertical'), ('bag_open', 20.0), ('bag_wait', 5.0), ('bag_feel', 0.0),
                               ('bag_countdown', 3.0), ('say_topic', SAY_TOPIC)):
            if not self.has_parameter(param):
                self.declare_parameter(param, default)
        self.bag_level = 0          # BAG_LEVELS: 0 = braco esticado normal; maior = menos esticado
        self.bag_grip = str(self.get_parameter('bag_grip').value).strip().lower()
        if self.bag_grip not in GRIPS:
            self.get_logger().warn(f'bag_grip "{self.bag_grip}" desconhecido: usando vertical')
            self.bag_grip = 'vertical'
        self.bag_open = float(self.get_parameter('bag_open').value)
        self.bag_wait = float(self.get_parameter('bag_wait').value)
        self.bag_feel = float(self.get_parameter('bag_feel').value)
        self.bag_countdown = float(self.get_parameter('bag_countdown').value)
        topic = str(self.get_parameter('say_topic').value).strip()
        self.say_pub = self.create_publisher(String, topic, 10) if topic else None
        self.jog_pub = self.create_publisher(JointState, JOG_TOPIC, 10)
        # so a ultima mensagem das pessoas (hora da chegada, mensagem)
        self.persons_msg = None
        self.create_subscription(String, PERSONS_TOPIC,
                                 lambda m: setattr(self, 'persons_msg', (time.time(), m)), 10)

    # ---------- falar ----------
    def say(self, key, **kw):
        text = MESSAGES[key].format(**kw)
        self.log(f'falando: "{text}"')
        if self.say_pub is not None:
            self.say_pub.publish(String(data=text))

    # ---------- receber ----------
    def receive_bag(self, drive):
        """Pega a bolsa da mao da pessoa a frente; termina com o braco para o lado segurando ela.

        A base NUNCA anda (pedido do Joao em 2026-11-25: quem posiciona o robo e a navegacao),
        mesmo com allow_base_motion = true: `drive` e ignorado."""
        if self.holding:
            raise ManipulationError('already_holding', f'A garra ja esta segurando {self.holding}')
        self.wait_moveit()
        self.clear_scene()
        self.keep_clear_of_person(drive=False)
        self.stage('preparing', 'levantando o braco um pouco para o lado...')
        if not (self.arm_at(BAG_SIDE) or self.move_joints(BAG_SIDE)):
            raise ManipulationError('planning_failed', 'Nao consegui levantar o braco para o lado')
        self.stage('preparing', 'esticando o braco para a frente (cotovelo meio dobrado)...')
        grips = [self.bag_grip] + [g for g in GRIPS if g != self.bag_grip]
        for grip in grips:
            if self.move_joints(BAG_REACH_LEVELS[self.bag_level][grip]):
                break
            self.get_logger().warn(f'Nao consegui esticar com os dedos {grip}')
        else:
            raise ManipulationError('planning_failed', 'Nao consegui esticar o braco para receber a bolsa')
        self.stage('preparing', 'levando o braco um pouco para o meio...')
        if not self.move_joints(BAG_MIDDLE_LEVELS[self.bag_level][grip]):
            raise ManipulationError('planning_failed', 'Nao consegui levar o braco para o meio')
        where = self.lookup(BASE, EE_LINK)[:3, 3]
        self.log(f'garra esperando a bolsa em base_link {np.round(where, 2)} (dedos {grip})')
        self.stage('preparing', f'abrindo a garra um pouco ({self.bag_open:.0f} graus por dedo)...')
        self.open_a_little()
        self.say('ready')
        self.stage('waiting_for_bag', f'esperando {self.bag_wait:.0f} s a pessoa por a alca da bolsa na garra...')
        felt = self.wait_for_bag(max(0.0, self.bag_wait - self.bag_countdown))
        self.stage('grasping', f'avisando e fechando a garra em {self.bag_countdown:.0f} s...')
        self.say('closing', s=f'{self.bag_countdown:.0f}')
        self.sleep(self.bag_countdown)
        self.close_gripper()
        pos = self.fingers_still()
        self.log(f'dedos parados em {pos[0]:+.2f} e {pos[1]:+.2f} rad' + (' (senti a bolsa antes)' if felt else ''))
        if self.drop_check == 'fingers' and min(pos) > -0.05:
            # simulador: os dedos fecharam ate o fim, nao tem nada entre eles
            self.open_gripper()
            self.say('not_grasped')
            raise ManipulationError('bag_not_grasped', 'A garra fechou vazia: a alca nao estava entre os dedos')
        self.holding = BAG
        self.say('thanks')
        return 'bolsa recebida' + self.back_home(grip)

    def fingers_still(self):
        """Espera os dedos pararem de fechar (no maximo BAG_CLOSE_SETTLE s) e
        devolve onde ficaram. No braco real a leitura atrasa ~0,8 s: o
        close_gripper pode voltar com os dedos ainda fechando, e o braco nao
        deve sair puxando a alca antes."""
        start = time.time()
        last = list(self.fingers[0])
        while time.time() - start < BAG_CLOSE_SETTLE:
            self.sleep(0.3)
            now = list(self.fingers[0])
            if max(abs(a - b) for a, b in zip(now, last)) < math.radians(1.0):
                return now
            last = now
        return last

    def back_home(self, grip):
        """Volta com a bolsa pelo caminho da subida, ao contrario (meio ->
        esticado) e para com o braco para o lado e o cotovelo dobrado
        (BAG_HOLD), sem descer para a posicao inicial (a bolsa arrastaria no
        chao). Devolve o fim da mensagem."""
        self.stage('carrying', 'voltando com a bolsa: esticado...')
        if not self.move_joints(BAG_REACH_LEVELS[self.bag_level][grip]):
            self.get_logger().warn('Nao consegui voltar para "esticado": indo direto para o lado')
        self.stage('carrying', 'voltando com a bolsa: braco para o lado, cotovelo dobrado...')
        if not self.move_joints(BAG_HOLD[grip]):
            self.get_logger().warn('Nao consegui ir para o lado com o cotovelo dobrado: o braco ficou esticado')
            return ', braco esticado segurando a bolsa (nao consegui ir para o lado)'
        return ', braco para o lado segurando a bolsa (cotovelo dobrado: a bolsa nao arrasta)'

    def open_a_little(self):
        """Deixa cada dedo aberto bag_open graus (nao a garra inteira).

        Braco real: a ponte leva a garra ate o angulo (/rosie/arm/jog), de
        onde ela estiver. Gazebo: a garra e comandada por forca; cada dedo abre
        (ou fecha devagar, se ja estava mais aberto) e solta a forca quando
        chega no angulo (os dedos tem amortecimento e ficam onde pararam).
        """
        target = -math.radians(self.bag_open)
        tol = math.radians(BAG_OPEN_TOL)
        real = self.count_subscribers(JOG_TOPIC) > 0
        if real:
            self.jog_pub.publish(JointState(name=[FINGERS[0]], position=[target], velocity=[BAG_OPEN_SPEED]))
        start = time.time()
        while time.time() - start < BAG_OPEN_TIME:
            pos = list(self.fingers[0])
            there = [abs(p - target) <= tol for p in pos]
            if real:
                if there[0]:
                    break
            else:
                if all(there):
                    break
                self.gripper_pub.publish(Float64MultiArray(data=[
                    GRIPPER_REST if ok else (GRIPPER_OPEN if p > target else GRIPPER_TOUCH)
                    for ok, p in zip(there, pos)]))
            self.sleep(0.02)
        if not real:
            self.gripper(GRIPPER_REST)
        pos = self.fingers[0]
        self.log(f'garra aberta um pouco: dedos em {math.degrees(pos[0]):+.0f} e {math.degrees(pos[1]):+.0f} graus '
                 f'(pedido {math.degrees(target):+.0f})')

    def wait_for_bag(self, seconds):
        """Espera `seconds`. Com bag_feel > 0, para antes (True) se o braco ou um
        dedo sair bag_feel do lugar (peso ou empurrao da alca)."""
        if self.bag_feel <= 0:
            self.sleep(seconds)
            return False
        settle = min(BAG_SETTLE, seconds)
        self.sleep(settle)
        arm0, fingers0 = self.arm.copy(), np.array(self.fingers[0])
        waited = settle
        while waited < seconds:
            self.sleep(0.1)
            waited += 0.1
            arm = float(np.max(np.abs(self.arm - arm0)))
            fingers = float(np.max(np.abs(np.array(self.fingers[0]) - fingers0)))
            if arm > self.bag_feel or fingers > self.bag_feel:
                self.log(f'braco saiu {math.degrees(arm):.1f} graus e dedos {math.degrees(fingers):.1f} '
                         f'graus do lugar em {waited:.1f} s')
                return True
        return False

    def nearest_person(self, lane=None):
        """(a visao respondeu?, (x, y) em base_link da pessoa mais perto na frente do robo ou None).

        lane: (y min, y max) da faixa que conta; None = ate BAG_PERSON_SIDE para cada lado."""
        start = time.time()
        while time.time() - start < BAG_VISION_AGE:
            got = self.persons_msg
            if got is not None and time.time() - got[0] < BAG_VISION_AGE:
                break
            self.sleep(0.1)
        else:
            return False, None
        data = json.loads(got[1].data)
        frame = data.get('frame_id') or CAMERA
        nearest = None
        lo, hi = lane if lane is not None else (-BAG_PERSON_SIDE, BAG_PERSON_SIDE)
        for person in data.get('persons', []):
            xyz = person.get('xyz')
            if isinstance(xyz, dict):
                xyz = [xyz.get('x'), xyz.get('y'), xyz.get('z')]
            if not isinstance(xyz, (list, tuple)) or len(xyz) != 3 or any(v is None for v in xyz):
                continue
            b = self.to_frame(BASE, frame, [float(v) for v in xyz])
            if b[0] > 0.0 and lo < b[1] < hi and (nearest is None or b[0] < nearest[0]):
                nearest = (float(b[0]), float(b[1]))
        return True, nearest

    def reach_need(self, level):
        """(distancia minima da pessoa, y min e y max da garra) para o nivel de esticar `level`."""
        ees = [self.fk_position(q[level][self.bag_grip]) for q in (BAG_REACH_LEVELS, BAG_MIDDLE_LEVELS)]
        ees = [e for e in ees if e is not None]
        x = max((float(e[0]) for e in ees), default=0.33)
        ys = [float(e[1]) for e in ees] or [-0.31]
        return x + po.FINGER_TIP + BAG_PERSON_MARGIN, min(ys), max(ys)

    def keep_clear_of_person(self, drive):
        """Antes de esticar o braco: a pessoa na frente do braco direito precisa estar
        alem da ponta dos dedos (mais BAG_PERSON_MARGIN). Pessoa perto: o braco estica
        menos (BAG_LEVELS, o mais esticado que couber). Nem o mais curto cabe: a base
        recua; sem poder andar, falha com person_too_close. Sem a visao, so avisa.

        So conta quem esta na faixa do braco (BAG_PERSON_HALF para cada lado da garra):
        alguem a esquerda do robo nao atrapalha (2026-11-25)."""
        self.bag_level = 0
        need, ylo, yhi = self.reach_need(0)
        seen, nearest = self.nearest_person((ylo - BAG_PERSON_HALF, yhi + BAG_PERSON_HALF))
        if not seen:
            self.get_logger().warn('Sem a visao (/rosie/vision/persons): nao conferi se a pessoa esta longe do braco')
            return
        if nearest is None:
            self.log('ninguem na frente do braco (a pessoa chega depois de o braco esticar)')
            return
        dist, side = nearest
        self.log(f'pessoa a {dist:.2f} m da base (y {side:+.2f}); o braco esticado precisa de {need:.2f} m')
        for level in range(len(BAG_LEVELS)):
            need_l = self.reach_need(level)[0] if level else need
            if dist >= need_l:
                if level:
                    self.bag_level = level
                    self.log(f'pessoa perto: estico menos (nivel {level} de {len(BAG_LEVELS) - 1}, '
                             f'ombro {BAG_LEVELS[level][0]} graus, cotovelo {BAG_LEVELS[level][1]}; precisa de {need_l:.2f} m)')
                return
        shortest = self.reach_need(len(BAG_LEVELS) - 1)[0]
        nearest = dist
        if not drive:
            raise ManipulationError(
                'person_too_close', f'Pessoa a {nearest:.2f} m: nem com o braco menos esticado da (precisa de '
                f'{shortest:.2f} m): peca para a pessoa dar um passo para tras')
        back = min(need - nearest + 0.02, BAG_MAX_BACK_UP)
        self.stage('approaching', f'afastando {back * 100:.0f} cm da pessoa para esticar o braco...')
        self.back_up(back)

    # ---------- deixar ----------
    def place_bag(self, drive):
        """Deixa a bolsa no chao ao lado do robo e volta para a posicao inicial.

        Comeca de onde o braco estiver (depois do receive_bag, da posicao inicial). A base nao
        anda (`drive` e ignorado)."""
        return self.release_on_floor(BAG_DROP, 'ao lado do robo')

    def drop(self, drive):
        """Solta no chao, na frente do robo do lado direito, o que esta na garra.

        A base nao anda (a navegacao ja deixou o robo de frente para o lugar):
        o braco vai um pouco para o lado (BAG_SIDE, como no receive_bag),
        estica para a frente com o ombro ainda para a direita (DROP), abre a
        garra, tira os dedos e volta pelo mesmo caminho (lado -> posicao
        inicial). Serve para a bolsa (5.1) e para qualquer objeto na garra.
        Diferente do place, nao procura lugar.

        Desde 2026-11-25 (pedido do Joao): chegando no DROP, inclina a mao para baixo
        (DROP_TILT), abre, fecha a mao ali mesmo e volta para a posicao inicial."""
        return self.release_on_floor(DROP, 'na frente do robo, do lado direito', via=BAG_SIDE,
                                     tilt=DROP_TILT, close_here=True)

    def release_on_floor(self, postures, where, via=None, tilt=None, close_here=False):
        """Leva o braco para a primeira postura que der certo, solta e volta para home.

        via: postura no caminho (juntas): o braco passa por ela na ida e na volta.
        tilt: angulo da junta 6 (rad) antes de abrir: a mao inclina para baixo.
        close_here: depois de abrir, fecha a mao ali mesmo (sem recuar ao longo dos dedos)."""
        if not self.holding:
            raise ManipulationError('not_holding', 'A garra nao esta segurando nada')
        self.wait_moveit()
        self.clear_scene()
        name = 'a bolsa' if self.holding == BAG else self.holding
        # Depois do receive_bag o braco ja esta para o lado (BAG_HOLD): vai direto
        if via is not None and not any(self.arm_at(q) for q in BAG_HOLD.values()):
            self.stage('placing', 'levantando o braco um pouco para o lado...')
            if not (self.arm_at(via) or self.move_joints(via)):
                raise ManipulationError('planning_failed', 'Nao consegui levar o braco para o lado')
        if via is not None:
            self.stage('placing', f'esticando o braco para soltar {name} {where}...')
        else:
            self.stage('placing', f'abaixando {name} {where}...')
        for joints in postures:
            if self.move_joints(joints):
                break
        else:
            raise ManipulationError('planning_failed', f'Nao consegui abaixar o braco {where}')
        if tilt is not None:
            self.stage('placing', 'inclinando a mao para baixo...')
            tilted = list(joints)
            tilted[5] = tilt
            if not self.move_joints(tilted):
                self.get_logger().warn('Nao consegui inclinar a mao: soltando como estava')
        m = self.lookup(BASE, EE_LINK)
        tip = m[:3, 3] - po.FINGER_TIP * m[:3, 2]
        self.log(f'garra em base_link {np.round(m[:3, 3], 2)}, ponta dos dedos a {tip[2]:.2f} m da base_link')
        self.sleep(BAG_REST)
        self.stage('releasing', 'abrindo a garra...')
        before = list(self.fingers[0])
        self.open_gripper()
        start = time.time()
        while (time.time() - start < 6.0
               and max(now - was for now, was in zip(self.fingers[0], before)) > -BAG_RELEASE_OPEN):
            self.sleep(0.1)
        bag = self.holding == BAG
        self.holding = ''
        if bag:
            self.say('placed')
        if close_here:
            self.sleep(BAG_REST)          # a bolsa sai da garra antes de fechar
            self.stage('releasing', 'fechando a mao...')
            self.close_gripper()
        else:
            self.stage('releasing', 'tirando os dedos da alca...' if bag else 'tirando os dedos...')
            # -z do ee aponta para onde os dedos apontam: recua no sentido contrario
            m = self.lookup(BASE, EE_LINK)
            if not self.move_line(BAG_SLIDE_OUT * m[:3, 2], min_fraction=0.5):
                self.get_logger().warn('Nao consegui recuar a garra ao longo dos dedos')
        what = 'bolsa deixada' if bag else f'{name} solto'
        return f'{what} no chao {where}' + self.bag_home(via)

    def bag_home(self, via=None):
        """Posicao inicial: braco recolhido e garra vazia fechada sem apertar.

        via: passa antes por essa postura (o caminho da ida, ao contrario)."""
        if via is not None:
            self.stage('moving', 'voltando: braco para o lado...')
            if not self.move_joints(via):
                self.get_logger().warn('Nao consegui voltar para o lado: indo direto para a posicao inicial')
        self.stage('moving', 'voltando para a posicao inicial...')
        if not self.move_home():
            self.get_logger().warn('Nao consegui recolher o braco')
            return ' (nao consegui recolher o braco)'
        self.stage('moving', 'fechando a garra...')
        self.rest_gripper()
        return ''


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('steps', nargs='+', choices=('receive', 'place', 'drop'),
                        help='receive, place (ao lado), drop (na frente) ou receive seguido de um deles')
    parser.add_argument('--no-drive', action='store_true', help='a base nao anda')
    args = parser.parse_args(rclpy.utilities.remove_ros_args(sys.argv)[1:])

    rclpy.init()
    node = BagTask()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    threading.Thread(target=executor.spin, daemon=True).start()
    ok = True
    try:
        for step in args.steps:
            if step == 'receive':
                node.log(node.receive_bag(drive=not args.no_drive))
            else:
                # sozinho (outro processo pegou a bolsa): conta que a garra esta com ela
                node.holding = node.holding or BAG
                step_fn = node.drop if step == 'drop' else node.place_bag
                node.log(step_fn(drive=not args.no_drive))
    except ManipulationError as exc:
        node.get_logger().error(f'{exc.code}: {exc}')
        ok = False
    finally:
        node.stop()
        executor.shutdown()
        node.destroy_node()
        rclpy.shutdown()
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
