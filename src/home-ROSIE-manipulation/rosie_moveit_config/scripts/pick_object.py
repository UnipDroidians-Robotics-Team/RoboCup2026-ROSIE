#!/usr/bin/env python3
"""Pega um objeto da mesa com o braco direito (visao + MoveIt).

Precisa rodando: robo (Gazebo ou real), move_group e a visao (rosie_perception).
No robo real, com a visao em outro computador:
  --ros-args -p cloud_topic:=/rosie/manipulation/depth/points

  ros2 run rosie_moveit_config pick_object.py apple
  ros2 run rosie_moveit_config pick_object.py bottle --no-drive
  ros2 run rosie_moveit_config pick_object.py bottle --id 5   # track_id da visao

Passos:
  1. recolhe o braco e procura o objeto em /rosie/vision/objects (pelo
     track_id, a visao diz qual deteccao e de qual objeto)
  2. acha a altura, a borda e o angulo da mesa pela nuvem de pontos da camera
     (numa estante, um tampo por prateleira: fica com o que esta embaixo do
     objeto, e as outras prateleiras entram na cena do MoveIt)
  3. anda ate ficar de frente para a mesa com o objeto ao alcance do braco
  4. coloca a mesa e os outros objetos no MoveIt (para nao bater)
  5. abre a garra, vai para a pre-pega, avanca em linha reta, fecha,
     levanta, recua e volta para a postura de transporte (garra para cima)

Posicoes ficam guardadas em odom e sao convertidas para base_link na hora de
cada movimento (a base pode girar um pouco quando o braco se mexe).
A garra entra deitada, apontando para a mesa, com os dedos fechando na
horizontal (postura natural do braco; pegar por cima obriga o cotovelo a
abrir para o lado). A garra e comandada por forca: fecha devagar com forca
pequena ate os dedos pararem no objeto e so entao aperta (fechando rapido,
os dedos batiam e espremiam o objeto para fora).
"""
import argparse
import json
import math
import sys
import threading
import time

import numpy as np
import rclpy
from geometry_msgs.msg import Point, Pose, PoseStamped, Quaternion, Twist
from moveit_msgs.action import ExecuteTrajectory, MoveGroup
from moveit_msgs.msg import (
    CollisionObject,
    Constraints,
    JointConstraint,
    MoveItErrorCodes,
    PlanningScene,
)
from moveit_msgs.srv import ApplyPlanningScene, GetCartesianPath, GetPositionFK, GetPositionIK
from nav_msgs.msg import Odometry
from rclpy.action import ActionClient
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import JointState, PointCloud2
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import Float64MultiArray, String
from tf2_ros import Buffer, TransformListener

GROUP = 'right_arm'
EE_LINK = 'openarm_right_ee_base_link'
BASE = 'base_link'
ODOM = 'odom'
CAMERA = 'camera_color_optical_frame'
CLOUD_TOPIC = '/camera/camera/depth/color/points'
# Nuvem com mais pontos que isto (a da camera inteira) usa 1 de cada 4; a
# nuvem leve que a visao manda pelo Wi-Fi (1 ponto por cm3) usa todos
CLOUD_DENSE = 200000
GRIPPER_TOPIC = '/openarm_right_gripper_controller/commands'

# Garra de pinca: o dedo gira num pino a 6,8 cm da base da garra e so encosta
# no objeto pela almofada da ponta, a ~9,5 cm do pino (medido na malha).
FINGER_PIVOT = 0.068
FINGER_PAD = 0.095
# Garra do braco real (2026-11-16): dedos de gancho, 15 cm do pino ate a ponta, e o
# objeto vai FUNDO na garra (o Joao: "a garrafa tem que ficar dentro da garra").
# Parametros do no (o real_arm.launch.py manda; 0 = a garra de pinca do simulador):
#   grasp_surface: da base da garra (J7) ate o lado do objeto mais perto dela, com o
#                  objeto onde ele deve ficar preso (o centro fica `raio` alem disso)
#   finger_tip:    da base da garra ate a ponta dos dedos
#   grasp_height:  altura maxima da pega (eixo da garra deitada) acima do tampo;
#                  0 = so a regra do simulador (70% da altura do centro, minimo
#                  FLAT_GRASP_MIN). Braco real (2026-11-18): a regra pegava a
#                  garrafa de 19 cm a 10 cm do tampo, alto demais.
GRASP_SURFACE = 0.0
GRASP_HEIGHT = 0.0
#   reverse_before_pick: false = a base nunca anda de re antes de pegar (braco
#                  real, pedido do Joao em 2026-11-18): sem ver o objeto, olha de
#                  novo parada; perto demais, nao anda; fora da linha, so vai
#                  para a frente. Depois de pegar (recuar com o objeto) continua.
REVERSE_BEFORE_PICK = True
FINGER_TIP = FINGER_PIVOT + FINGER_PAD
# Garra comandada por forca (N.m em cada dedo): negativo abre, positivo
# fecha. No Gazebo os dedos tem amortecimento, entao forca pequena = fechar
# devagar. Fecha com GRIPPER_TOUCH ate os dedos pararem no objeto e depois
# aperta com GRIPPER_HOLD (~13 N em cada almofada).
GRIPPER_OPEN = -0.15
GRIPPER_TOUCH = 0.04
GRIPPER_HOLD = 1.2
# Garra vazia: fecha com GRIPPER_TOUCH e depois fica com GRIPPER_REST (sem
# apertar), como o robo comeca
GRIPPER_REST = 0.0
# Onde o objeto deve ficar em base_link para o braco direito pegar bem
# (alcance calculado pelo URDF: ate ~0,44 m a frente com a garra deitada)
TARGET_X = 0.36
TARGET_Y = -0.15
MAX_REACH_X = 0.42
# A frente da base fica em x=0,205. No minimo para 1,5 cm antes da borda da
# mesa; a base (0,25 m de altura) pode entrar ate 10 cm por baixo do tampo
# quando estiver longe das pernas da mesa (a coluna fica em x=-0,03).
BASE_FRONT = 0.205
EDGE_MIN_X = 0.22
EDGE_MIN_X_UNDER = 0.10
LEG_CLEARANCE = 0.27
# Girando no lugar, os cantos da base (BASE_CORNER do centro) e a garra varrem
# um circulo: perto de um movel, a base recua antes ate a borda ficar
# TURN_MARGIN alem dele (veja turn_room)
BASE_CORNER = math.hypot(BASE_FRONT, BASE_FRONT)
TURN_MARGIN = 0.05
# Lugar a menos disso para o lado da linha em que a base esta: a base so anda
# para a frente ou de re, sem girar
LINE_TOL = 0.02
# Folga entre a frente da base e a borda do movel: o Joao pediu 30 cm de
# margem de seguranca. O braco nao alcanca tanto (o ombro fica 30 cm atras da
# frente da base e, do ombro ate o meio dos dedos, sao ~59 cm): o robo para o
# mais longe que o braco alcanca (ARM_REACH_*), sem passar de SAFE_GAP e sem
# ficar mais perto do que com o objeto em TARGET_X.
SAFE_GAP = 0.30
# Alcance do braco direito: ate onde o ponto de pega (centro do objeto) vai a
# frente da base (x em base_link), pela altura dele (z, linhas) e pelo lado (y,
# colunas em ARM_REACH_Y; 0 = nem a 0,30 m). Calculado pelo IK do MoveIt com a
# garra deitada apontando para a frente, o cotovelo dobrado pelo menos 0,5 rad
# (longe do braco esticado, onde o MoveIt falha), a garra chegando tambem 12 cm
# antes (pre-pega e recuo) e 1 cm de folga. Embaixo o alcance cai: o ombro esta
# a 0,95 m. Para o lado, a prateleira de baixo da estante (apoiar a ~0,68 m) e
# o limite: de y = -0,30 a 0,00, 15 cm para cada lado de TARGET_Y.
ARM_REACH_Y = (-0.40, -0.35, -0.30, -0.25, -0.20, -0.15, -0.10, -0.05, 0.00, 0.05, 0.10)
ARM_REACH_FLAT = [
    (0.60, (0.00, 0.00, 0.23, 0.26, 0.27, 0.28, 0.27, 0.26, 0.22, 0.00, 0.00)),
    (0.65, (0.00, 0.00, 0.30, 0.32, 0.34, 0.34, 0.34, 0.32, 0.30, 0.00, 0.00)),
    (0.70, (0.00, 0.32, 0.35, 0.37, 0.38, 0.39, 0.38, 0.37, 0.35, 0.30, 0.00)),
    (0.75, (0.32, 0.36, 0.39, 0.40, 0.41, 0.41, 0.41, 0.40, 0.38, 0.34, 0.00)),
    (0.80, (0.35, 0.39, 0.41, 0.42, 0.43, 0.44, 0.43, 0.42, 0.41, 0.37, 0.00)),
    (0.85, (0.37, 0.40, 0.42, 0.44, 0.45, 0.45, 0.45, 0.44, 0.42, 0.39, 0.00)),
    (0.90, (0.38, 0.41, 0.43, 0.45, 0.46, 0.46, 0.45, 0.45, 0.43, 0.39, 0.00)),
    (0.95, (0.38, 0.41, 0.43, 0.45, 0.46, 0.46, 0.46, 0.45, 0.43, 0.39, 0.00)),
    (1.00, (0.38, 0.41, 0.43, 0.45, 0.45, 0.46, 0.45, 0.44, 0.43, 0.39, 0.00)),
    (1.05, (0.37, 0.40, 0.42, 0.44, 0.45, 0.45, 0.45, 0.44, 0.42, 0.38, 0.00)),
    (1.10, (0.35, 0.38, 0.41, 0.42, 0.43, 0.43, 0.43, 0.42, 0.41, 0.36, 0.00)),
    (1.15, (0.32, 0.35, 0.38, 0.40, 0.41, 0.41, 0.41, 0.40, 0.38, 0.33, 0.00)),
    (1.20, (0.27, 0.31, 0.34, 0.36, 0.37, 0.38, 0.37, 0.36, 0.34, 0.29, 0.00)),
]
# garra inclinada 30 graus para baixo (frutas): so medido em y = TARGET_Y, entao
# a garra inclinada nao vai para o lado
ARM_REACH_TILT = [(0.60, 0.35), (0.65, 0.38), (0.70, 0.41), (0.75, 0.43), (0.80, 0.44),
                  (0.85, 0.44), (0.90, 0.44), (0.95, 0.44), (1.00, 0.42), (1.05, 0.33)]
# Trecho final da aproximacao, em linha reta e de frente para a mesa
FINAL_STRAIGHT = 0.25
PRE_GRASP_BACK = 0.10
# A camera nao enxerga a mesa (nem o que esta nela) a menos de ~0,5 m da base
# (borda a 0,75 m de altura). Se a borda vista estiver mais perto que isso, a
# borda de verdade pode estar escondida: o robo recua TABLE_BACK_UP e olha de novo.
TABLE_BLIND = 0.55
TABLE_BACK_UP = 0.40
# Pegar: se o objeto nao aparece e a mesa esta a menos de PICK_VIEW_EDGE, o
# robo recua PICK_BACK_UP_STEP e procura de novo (ate PICK_BACK_UP_TRIES vezes).
# Perto demais a camera nao ve o objeto, e a ~0,7 m o YOLO ainda erra objetos
# simples do Gazebo (garrafa vira "toothbrush"); a 1 m acerta.
PICK_VIEW_EDGE = 0.85
PICK_BACK_UP_STEP = 0.20
PICK_BACK_UP_TRIES = 3
# Tempo maximo (relogio de parede) de cada giro/trecho da base: se passar,
# a base esta travada (no Gazebo com a visao no processador, tudo fica ~2x
# mais lento)
BASE_TIMEOUT = 60.0
# Postura pronta: cotovelo para a frente, garra a ~0,88 m apontando para
# cima/frente (acima do tampo), 0,13 m a frente do centro da base. O robo
# chega na mesa com o braco assim, e a pre-pega e calculada a partir dela: o
# braco fica na frente do corpo. Se o braco abrir para o lado, o tranco
# empurra/tomba o robo.
READY = [0.3, 0.0, 0.0, 2.0, 0.0, 0.0, 0.0]
# Postura de transporte (CARRY). Na READY o braco e o objeto ficam na frente
# da camera (a mesa saia ~15 graus torta e os objetos do lado nao apareciam);
# na de transporte a camera fica livre.
# Posicao de viagem nova (pedido do Joao, 2026-11-20, video dele pegando uma
# garrafa): ombro erguido para o lado (junta 2 a 75 graus), cotovelo dobrado 95
# graus e antebraco girado 75 graus (junta 5): a garra fica deitada a ~0,90 m,
# 0,15 m a frente e 0,38 m a direita do centro da base, com a garrafa em pe na
# frente do braco. A camera fica livre (o braco esta do lado). O braco passa
# ~20 cm alem da lateral direita da base. A antiga era
# [0.1, 0.0, 0.6, 2.2, 0.0, 0.0, 0.0] (antebraco girado para fora, garrafa
# inclinada na palma).
CARRY = [0.0, 1.309, 0.0, 1.658, 1.309, 0.0, 0.0]
# Chegada na garrafa (mesmo video): antes de ir para a pre-pega, o braco abre o
# ombro para o lado (cotovelo quase na altura do ombro, antebraco para a frente)
# e depois estica para a frente, ja com a garra aberta, STRETCH_UP acima e
# STRETCH_BACK atras da pre-pega, apontada STRETCH_PITCH graus para cima. Dali
# desce ate a pre-pega. Aberta, a ponta dos dedos fica antes da frente do objeto
# (dedos reais de 15 cm abertos 45 graus); fechada, para a ponta ficar antes do
# objeto o punho teria de ir para perto do corpo, e o cotovelo real nao dobra
# tanto (fake_arm, 2026-11-20).
LATERAL = [0.0, 1.309, 0.0, 1.658, 0.0, 0.0, 0.0]
STRETCH_UP = 0.10
STRETCH_BACK = 0.02
STRETCH_PITCH = 10.0
ARM_JOINTS = [f'openarm_right_joint{i}' for i in range(1, 8)]
# Ombro virado: junta 2 (abre o braco para o lado) alem de ~90 graus, com o
# braco passando por cima do ombro. O IK sorteia posturas e essa e uma
# solucao valida para ele. No braco real (2026-11-05) o cotovelo so dobra 114
# graus e o punho 33 (no simulador, 140 e 45): com a garra deitada, a postura
# normal nao existia e o IK so devolvia as de ombro virado (junta 2 de 125 a
# 185 graus, colada no limite de 189). O ombro subiu, a garra fechou e o
# levantar parou no meio. Essas solucoes nao sao mais aceitas.
MAX_SHOULDER_ROLL = 1.6
# Garra deitada (0) e, se a pega nao couber nos limites do braco, apontada um
# pouco para cima (graus). Com a garra deitada o antebraco sobe e o punho
# (junta 6) precisa dobrar ate 45 graus para baixo; apontada para cima, ele
# dobra menos. Medido no planejador com os limites do braco real (pega a x =
# 0,36-0,45 m): deitada so cabe com a pega de 0,70 a 0,75 m de altura; 15
# graus para cima, de 0,75 a 0,85 m com o braco na frente do corpo e ate
# ~1,0 m com o cotovelo para o lado.
GRASP_PITCH_UP = (0.0, 10.0, 20.0)
# Posturas do IK conferidas por direcao da garra (a menos torcida ganha)
GRASP_IK_TRIES = 3
LIFT = 0.10
RETREAT = 0.12
# Raio aproximado por classe (o xyz da visao e a superficie da frente)
RADIUS = {'bottle': 0.033, 'cup': 0.04, 'apple': 0.04, 'orange': 0.04}
DEFAULT_RADIUS = 0.035
# Altura aproximada por classe: numa estante, diz se o objeto cabe entre duas
# prateleiras e quanto da para levantar sem bater na de cima
HEIGHT = {'bottle': 0.235, 'cup': 0.10, 'apple': 0.09, 'orange': 0.08, 'bowl': 0.07,
          'wine glass': 0.15, 'sports ball': 0.10, 'banana': 0.05}
DEFAULT_HEIGHT = 0.12
# A camera tambem mede a altura (measure_height): o ponto mais alto da nuvem a
# menos de OBJECT_COLUMN do centro do objeto, acima do tampo dele. Com a camera
# inclinada 20 graus, a 1 m o YOLO chamou as garrafas de cima de "toothbrush"
# (12 cm pela tabela, de 23,5): levantada demais, a garrafa bateu na prateleira
# de cima ao entrar na de baixo.
OBJECT_COLUMN = 0.045
# Tampos (mesa ou prateleiras): cada altura em que a nuvem de pontos tem pelo
# menos LEVEL_MIN_CELLS quadradinhos de 2 x 2 cm ocupados e um tampo. Conta
# quadradinhos, e nao pontos, para o fundo da estante (uma parede, todos os
# pontos na mesma distancia) nao virar prateleira. Medido no Gazebo, com a
# borda a 1 m: prateleiras a 0,62 e 0,80 m ~790, uma a 0,98 m (4 cm abaixo da
# camera, vista quase de lado) ~180; o fundo da estante ~90 por faixa de 1 cm.
# Tampos a menos de LEVEL_GAP um do outro sao o mesmo. Nao e tampo: menos de
# LEVEL_MIN_WIDTH de largura (o topo de um objeto) ou menos de LEVEL_MIN_DEPTH
# de fundo (as laterais dos objetos em fila; na mesa do rosie_tables.world
# viraram um "tampo" a 0,81 m).
LEVEL_CELL = 0.02
LEVEL_MIN_CELLS = 120
LEVEL_GAP = 0.05
LEVEL_MIN_WIDTH = 0.25
LEVEL_MIN_DEPTH = 0.15
# O ponto que a visao da (meio da frente do objeto) fica no maximo isso acima
# do tampo em que ele esta apoiado (garrafa: ~12 cm)
LEVEL_MAX_ABOVE = 0.25
# Estante: a camera so ve o tampo de cima da prateleira; a tabua tem ~2 cm.
# Levantar o objeto ate SHELF_MARGIN da prateleira de cima, e pelo menos
# MIN_LIFT (o objeto nao pode continuar encostado).
SHELF_BOARD = 0.02
SHELF_MARGIN = 0.02
MIN_LIFT = 0.02
# Pegando com prateleira em cima, a garra puxa o objeto para tras ate ele ficar
# PULL_MARGIN alem da borda dela (veja pick_lift)
PULL_MARGIN = 0.02
# Garra inclinada so ate TILT_MAX_Z (centro do objeto em base_link) e fora de
# estante; objetos com pelo menos FLAT_MIN_HEIGHT entram deitados nesses casos
# (veja grasp)
TILT_MAX_Z = 0.95
FLAT_MIN_HEIGHT = 0.09
# Redondos: sempre com a garra inclinada (deitada, a pega fica acima do meio
# da esfera e expulsa o objeto)
ROUND = ('apple', 'orange', 'sports ball')
# Garra deitada: pega pelo menos a FLAT_GRASP_MIN do tampo (a 6 cm, no MoveIt o
# dedo encostava no tampo; caneca de 10 cm: pega a 7,5 cm)
FLAT_GRASP_MIN = 0.075
# No MoveIt, os dedos da garra deitada vao ate ~10 cm acima da altura da pega
# (na estante, encostavam na prateleira de cima com 10 cm de folga)
GRIPPER_ABOVE = 0.11


class ManipulationError(Exception):
    """Falha com codigo em ingles (vai no resultado da acao) e texto."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def quat_to_yaw(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def wrap(a):
    return math.atan2(math.sin(a), math.cos(a))


def label(name, object_id=0):
    """Nome para as mensagens: "bottle #5" (com track_id da visao) ou "bottle"."""
    return f'{name} #{object_id}'.strip() if object_id else name


def quat_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def gripper_orientations(yaw, tilt=0.0):
    """Garra deitada apontando para o angulo yaw (em base_link).

    -z do ee aponta para a frente (rotacao de -90 graus em y), inclina `tilt`
    para baixo e gira yaw em z. A segunda opcao e a mesma garra girada 180
    graus no proprio eixo.
    """
    s = math.sqrt(0.5)
    flat = (0.0, -s, 0.0, s)
    down = (0.0, math.sin(tilt / 2), 0.0, math.cos(tilt / 2))
    turn = (0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2))
    first = quat_mul(turn, quat_mul(down, flat))
    second = quat_mul(first, (0.0, 0.0, 1.0, 0.0))
    return [Quaternion(x=q[0], y=q[1], z=q[2], w=q[3]) for q in (first, second)]


def upright(orientations, up):
    """So as orientacoes da garra (base_link) que deixam o objeto na garra em pe.

    up: para onde aponta o "em cima" do objeto, no ee, guardado na pega
    (grasp_info). As duas garras de gripper_orientations sao a mesma girada
    180 graus no proprio eixo: para pegar tanto faz, mas apoiando com a outra
    o objeto fica de cabeca para baixo (no Gazebo, uma garrafa da prateleira
    de cima foi pega com uma e apoiada com a outra). Sem up, todas.
    """
    if up is None:
        return orientations
    keep = []
    for q in orientations:
        x, y, z, w = q.x, q.y, q.z, q.w
        # componente z de up girado por q
        if 2 * (x * z - w * y) * up[0] + 2 * (y * z + w * x) * up[1] + (1 - 2 * (x * x + y * y)) * up[2] > 0:
            keep.append(q)
    return keep or orientations


def arm_reach(z_from, z_to, tilt=0.0, y=TARGET_Y):
    """Ate onde o braco leva o ponto de pega a frente da base (x em base_link)
    em todo o trecho de z_from a z_to (pegar/apoiar e levantar), com o objeto
    em y (base_link), veja ARM_REACH_*. 0 se nao alcanca."""
    lo, hi = sorted((z_from, z_to))
    if tilt > 0:  # para baixo (frutas); para cima (GRASP_PITCH_UP) vale a tabela da deitada
        if abs(y - TARGET_Y) > 0.005:
            return 0.0
        zs, xs = zip(*ARM_REACH_TILT)
    else:
        if not ARM_REACH_Y[0] <= y <= ARM_REACH_Y[-1]:
            return 0.0
        zs = [z for z, _ in ARM_REACH_FLAT]
        xs = [float(np.interp(y, ARM_REACH_Y, row)) for _, row in ARM_REACH_FLAT]
    samples = [lo, hi] + [z for z in zs if lo < z < hi]
    return float(min(np.interp(samples, zs, xs)))


def arm_side(z_from, z_to, tilt, need):
    """Faixa (y_min, y_max) de base_link, em volta de TARGET_Y, em que o braco
    alcanca pelo menos `need` a frente da base (veja arm_reach), ou None."""
    ys = np.round(np.arange(ARM_REACH_Y[0], ARM_REACH_Y[-1] + 1e-9, 0.01), 3)
    ok = [arm_reach(z_from, z_to, tilt, y) >= need for y in ys]
    k = int(np.argmin(np.abs(ys - TARGET_Y)))
    if not ok[k]:
        return None
    lo = hi = k
    while lo > 0 and ok[lo - 1]:
        lo -= 1
    while hi < len(ys) - 1 and ok[hi + 1]:
        hi += 1
    return float(ys[lo]), float(ys[hi])


def grasp_offset(radius):
    """Distancia da base da garra ate o centro do objeto na pega.

    As almofadas encostam no objeto quando ficam a `radius` do eixo da garra;
    o centro fica 4 mm antes desse ponto, para as almofadas passarem do meio
    do objeto e empurrarem ele contra a palma (pega firme, sem expulsar).
    """
    if GRASP_SURFACE > 0:
        return GRASP_SURFACE + radius
    return FINGER_PIVOT + math.sqrt(FINGER_PAD ** 2 - radius ** 2) - 0.004


def tf_matrix(t):
    q, p = t.transform.rotation, t.transform.translation
    x, y, z, w = q.x, q.y, q.z, q.w
    m = np.eye(4)
    m[:3, :3] = [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]
    m[:3, 3] = [p.x, p.y, p.z]
    return m


class Table:
    """Mesa (ou prateleira) vista pela camera, em odom: altura, angulo e borda da frente."""

    def __init__(self, height, yaw, edge_mid, s_min, s_max, depth):
        self.height = height
        self.yaw = yaw                   # direcao que entra na mesa (normal da borda)
        self.edge_mid = edge_mid         # ponto do meio da borda da frente (x, y)
        self.s_min, self.s_max = s_min, s_max  # extensao ao longo da borda
        self.depth = depth
        # a base pode entrar um pouco por baixo do tampo (mesa); numa estante,
        # embaixo da prateleira tem outra prateleira ou o movel fechado
        self.under_ok = True

    @property
    def normal(self):
        return np.array([math.cos(self.yaw), math.sin(self.yaw)])

    @property
    def along(self):
        return np.array([-math.sin(self.yaw), math.cos(self.yaw)])


def level_below(levels, z):
    """Tampo logo abaixo da altura z (em base_link): onde o objeto esta apoiado.

    None se nao houver, ou se ele estiver mais de LEVEL_MAX_ABOVE abaixo (o
    objeto esta numa prateleira que a camera nao ve, acima dela).
    """
    below = [lv for lv in levels if lv.height < z - 0.01]
    best = max(below, key=lambda lv: lv.height) if below else None
    return best if best is not None and z - best.height <= LEVEL_MAX_ABOVE else None


def level_above(levels, height):
    """Prateleira logo acima do tampo na altura `height` (None = nada em cima)."""
    above = [lv for lv in levels if lv.height > height + LEVEL_GAP]
    return min(above, key=lambda lv: lv.height) if above else None


class PickObject(Node):
    def __init__(self, name='pick_object'):
        super().__init__(name)
        # Ganchos do manipulation_server: pedido de cancelamento e etapa atual
        self.should_stop = lambda: False
        self.on_stage = None
        # Como o objeto foi pego (usado para apoiar de volta na mesa)
        self.grasp_info = None
        # Objeto escolhido pela visao no pick atual: (classe, track_id) e onde
        # ele estava (centro em odom); a mesa e os outros objetos vistos junto
        # (para apoiar de novo no mesmo movel sem olhar outra vez)
        self.target = ('', 0)
        self.target_center = None
        self.target_table = None
        self.target_obstacles = []
        # Tampos do movel a frente (mesa: um so; estante: um por prateleira),
        # vistos no pick atual; vao para a cena do MoveIt
        self.levels = []
        # altura medida pela camera, por classe (veja height)
        self.measured = {}
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.objects_msgs = []
        self.cloud = None
        self.odom = None
        self.create_subscription(String, '/rosie/vision/objects', self.objects_msgs.append, 10)
        # Nuvem de pontos da camera. Gazebo (e RealSense com pointcloud.enable):
        # o padrao. Robo real com a visao em outro computador (Wi-Fi): a nuvem
        # leve da visao, cloud_topic:=/rosie/manipulation/depth/points
        if not self.has_parameter('cloud_topic'):
            self.declare_parameter('cloud_topic', CLOUD_TOPIC)
        self.cloud_topic = str(self.get_parameter('cloud_topic').value)
        # garra do braco real (veja GRASP_SURFACE)
        global GRASP_SURFACE, FINGER_TIP, GRASP_HEIGHT, REVERSE_BEFORE_PICK
        for name, default in (('grasp_surface', 0.0), ('finger_tip', 0.0), ('grasp_height', 0.0),
                              ('reverse_before_pick', True)):
            if not self.has_parameter(name):
                self.declare_parameter(name, default)
        REVERSE_BEFORE_PICK = bool(self.get_parameter('reverse_before_pick').value)
        if not REVERSE_BEFORE_PICK:
            self.get_logger().info('antes de pegar a base nao anda de re')
        if float(self.get_parameter('grasp_surface').value) > 0:
            GRASP_SURFACE = float(self.get_parameter('grasp_surface').value)
        if float(self.get_parameter('finger_tip').value) > 0:
            FINGER_TIP = float(self.get_parameter('finger_tip').value)
        if float(self.get_parameter('grasp_height').value) > 0:
            GRASP_HEIGHT = float(self.get_parameter('grasp_height').value)
            self.get_logger().info(f'pega no maximo a {GRASP_HEIGHT * 100:.1f} cm do tampo')
        # Como saber se o objeto escapou da garra (veja dropped): 'fingers' (simulador),
        # 'vision' (braco real) ou 'none'
        if not self.has_parameter('drop_check'):
            self.declare_parameter('drop_check', 'fingers')
        self.drop_check = str(self.get_parameter('drop_check').value).strip().lower()
        if self.drop_check not in ('fingers', 'vision', 'none'):
            self.get_logger().warn(f'drop_check "{self.drop_check}" desconhecido: usando fingers')
            self.drop_check = 'fingers'
        if self.drop_check != 'fingers':
            self.get_logger().info(f'objeto caiu da garra? conferido por: {self.drop_check}')
        if GRASP_SURFACE > 0:
            self.get_logger().info(
                f'garra do braco real: objeto fundo na garra, lado dele a {GRASP_SURFACE * 100:.1f} cm '
                f'da base da garra (garrafa: centro a {grasp_offset(RADIUS["bottle"]) * 100:.1f} cm); '
                f'ponta dos dedos a {FINGER_TIP * 100:.1f} cm')
        self.create_subscription(
            PointCloud2, self.cloud_topic,
            lambda m: setattr(self, 'cloud', m), qos_profile_sensor_data)
        self.create_subscription(Odometry, '/odom', lambda m: setattr(self, 'odom', m), 10)
        self.fingers = None   # (posicoes, velocidades) dos dois dedos
        self.arm = None       # posicoes das 7 juntas do braco
        self.create_subscription(JointState, '/joint_states', self.on_joints, 10)
        self.cmd_pub = self.create_publisher(Twist, '/cmd_vel', 10)
        self.gripper_pub = self.create_publisher(Float64MultiArray, GRIPPER_TOPIC, 10)
        self.move_client = ActionClient(self, MoveGroup, 'move_action')
        self.exec_client = ActionClient(self, ExecuteTrajectory, 'execute_trajectory')
        self.cartesian_client = self.create_client(GetCartesianPath, 'compute_cartesian_path')
        self.scene_client = self.create_client(ApplyPlanningScene, 'apply_planning_scene')
        self.ik_client = self.create_client(GetPositionIK, 'compute_ik')
        self.fk_client = self.create_client(GetPositionFK, 'compute_fk')

    # ---------- garra ----------
    def on_joints(self, msg):
        names = ('openarm_right_finger_joint1', 'openarm_right_finger_joint2')
        pos = dict(zip(msg.name, msg.position))
        vel = dict(zip(msg.name, msg.velocity)) if msg.velocity else {}
        if all(n in pos for n in names):
            self.fingers = ([pos[n] for n in names], [vel.get(n, 0.0) for n in names])
        if all(n in pos for n in ARM_JOINTS):
            self.arm = np.array([pos[n] for n in ARM_JOINTS])

    def gripper(self, effort):
        # um valor por dedo (os dois dedos sao comandados juntos)
        self.gripper_pub.publish(Float64MultiArray(data=[float(effort)] * 2))

    def open_gripper(self):
        self.gripper(GRIPPER_OPEN)
        self.sleep(2.0)

    def close_gripper(self, timeout=6.0):
        """Fecha devagar ate os dedos pararem (no objeto) e entao aperta."""
        self.gripper(GRIPPER_TOUCH)
        self.sleep(0.5)
        start = time.time()
        still = 0
        while time.time() - start < timeout:
            self.sleep(0.1)
            pos, vel = self.fingers
            still = still + 1 if max(abs(v) for v in vel) < 0.03 else 0
            if still >= 5 or min(pos) > -0.02:
                break
        self.gripper(GRIPPER_HOLD)
        self.sleep(1.0)
        pos, _ = self.fingers
        if self.drop_check == 'fingers' and min(pos) > -0.05:
            self.get_logger().warn('Garra fechou ate o fim: o objeto pode ter escapado')
        return pos

    def rest_gripper(self, timeout=6.0):
        """Fecha a garra vazia devagar e solta a forca (fechada, sem apertar)."""
        self.gripper(GRIPPER_TOUCH)
        self.sleep(0.5)
        start = time.time()
        while time.time() - start < timeout and min(self.fingers[0]) < -0.02:
            self.sleep(0.1)
        self.gripper(GRIPPER_REST)

    # ---------- utilidades ----------
    def log(self, text):
        self.get_logger().info(text)

    def check(self):
        if self.should_stop():
            raise ManipulationError('canceled', 'Pedido cancelado')

    def stage(self, name, text):
        """Anuncia uma etapa (nome em ingles para quem pediu, texto no log)."""
        self.check()
        self.log(text)
        if self.on_stage:
            self.on_stage(name, text)

    def wait(self, future, timeout=120.0):
        start = time.time()
        while not future.done():
            if time.time() - start > timeout:
                raise ManipulationError('timeout', 'Tempo esgotado esperando resposta')
            time.sleep(0.01)
        return future.result()

    def run_action(self, client, goal):
        """Manda o pedido e espera o resultado.

        No rclpy do Humble a resposta de "pedido aceito" as vezes se perde
        quando o pedido sai de outra thread; se nao vier em 10 s, reenvia.
        """
        for _ in range(3):
            future = client.send_goal_async(goal)
            start = time.time()
            while not future.done() and time.time() - start < 10.0:
                time.sleep(0.01)
            if not future.done():
                self.get_logger().warn('move_group nao respondeu ao pedido, reenviando')
                continue
            handle = future.result()
            if not handle.accepted:
                return None
            return self.wait(handle.get_result_async()).result
        raise ManipulationError('moveit_unavailable', 'move_group nao respondeu ao pedido')

    def sleep(self, seconds):
        """Espera em tempo de simulacao quando use_sim_time esta ligado."""
        while self.get_clock().now().nanoseconds == 0:  # /clock ainda nao chegou
            time.sleep(0.02)
        end = self.get_clock().now().nanoseconds + int(seconds * 1e9)
        while self.get_clock().now().nanoseconds < end:
            self.check()
            time.sleep(0.02)

    def lookup(self, target, source):
        start = time.time()
        while True:
            try:
                return tf_matrix(self.tf_buffer.lookup_transform(target, source, Time()))
            except Exception:
                if time.time() - start > 10.0:
                    raise
                time.sleep(0.05)

    def to_frame(self, target, source, xyz):
        return (self.lookup(target, source) @ np.append(xyz, 1.0))[:3]

    def base_yaw(self):
        """Angulo de base_link em odom."""
        m = self.lookup(ODOM, BASE)
        return math.atan2(m[1, 0], m[0, 0])

    # ---------- 1. objeto ----------
    def find_object(self, name, object_id=0, seconds=3.0, near=None):
        """Acha o objeto pela visao: (classe, track_id, centro, obstaculos).

        A visao da o mesmo track_id ao mesmo objeto em todos os quadros. Com
        object_id, so serve o objeto com esse numero; sem, escolhe o objeto
        da classe `name` mais visto (maior soma das confiancas). A media da
        posicao usa so as deteccoes dele, sem misturar com outro igual ao lado.
        near (x, y em odom): sem object_id, so serve um objeto a menos de 10 cm
        dali (objeto escolhido antes, que a visao viu sem track_id).
        """
        self.objects_msgs.clear()
        self.sleep(seconds)
        seen = []  # (classe, confianca, posicao em odom, track_id)
        for raw in list(self.objects_msgs):
            data = json.loads(raw.data)
            frame = data.get('frame_id') or CAMERA
            for obj in data.get('objects', []):
                xyz = obj.get('xyz')
                if not xyz:
                    continue
                p = self.to_frame(ODOM, frame, [xyz['x'], xyz['y'], xyz['z']])
                seen.append((obj['class_name'], obj['confidence'], p, obj.get('track_id')))
        if object_id:
            hits = [s for s in seen if s[3] == object_id and (not name or s[0] == name)]
        else:
            hits = [s for s in seen if s[0] == name]
            if near is not None:
                hits = [s for s in hits if np.linalg.norm(s[2][:2] - np.asarray(near)[:2]) < 0.10]
            score = {}
            for _, conf, _, tid in hits:
                if tid is not None:
                    score[tid] = score.get(tid, 0.0) + conf
            if score:
                object_id = max(score, key=score.get)
                hits = [h for h in hits if h[3] == object_id]
        if not hits:
            wanted = f'"{name}" #{object_id}' if object_id else f'"{name}"'
            visible = sorted({f'{s[0]} #{s[3]}' if s[3] is not None else s[0] for s in seen})
            raise ManipulationError(
                'object_not_found', f'{wanted} nao encontrado. A visao ve: {", ".join(visible) or "nada"}')
        best = max(hits, key=lambda h: h[1])
        name = best[0]
        # media das deteccoes perto da melhor (varios quadros)
        near = [h[2] for h in hits if np.linalg.norm(h[2] - best[2]) < 0.05]
        front = np.mean(near, axis=0)
        # outros objetos (obstaculos), agrupados por posicao; um segundo
        # objeto da mesma classe tambem e obstaculo
        obstacles = []
        for cls, _, p, tid in seen:
            if ((object_id and tid == object_id) or cls in ('dining table', 'person')
                    or np.linalg.norm(p - front) < 0.06):
                continue
            if all(np.linalg.norm(p - q) > 0.06 for q in obstacles):
                obstacles.append(p)
        # centro = superficie da frente + raio, na direcao em que a camera olha
        cam = self.lookup(ODOM, CAMERA)[:3, 3]
        ray = front - cam
        ray[2] = 0.0
        center = front + self.radius(name) * ray / np.linalg.norm(ray)
        self.log(f'{label(name, object_id)}: centro em odom {np.round(center, 3)} '
                 f'({len(near)} deteccoes), {len(obstacles)} outros objetos')
        return name, object_id, center, obstacles

    # ---------- 2. mesa ----------
    def table_top(self):
        """Altura do tampo e pontos do tampo (x, y em base_link)."""
        band = self.cloud_band()
        scores = self.surface_scores(band)
        height = 0.4 + 0.01 * int(np.argmax(scores)) + 0.005
        top = band[np.abs(band[:, 2] - height) < 0.015]
        return float(np.median(top[:, 2])), top[:, :2]

    @staticmethod
    def surface_scores(band):
        """Para cada faixa de 1 cm de altura (de 0,4 m), quantos quadradinhos
        de LEVEL_CELL ocupados, contando so as colunas (faixa, y) com pelo
        menos 3 profundidades diferentes: um tampo vai para o fundo; uma
        parede ou a lateral de um objeto fica numa profundidade so."""
        zi = np.floor((band[:, 2] - 0.4) / 0.01).astype(int)
        cells = np.unique(np.stack([zi, np.floor(band[:, 0] / LEVEL_CELL).astype(int),
                                    np.floor(band[:, 1] / LEVEL_CELL).astype(int)], axis=1), axis=0)
        cols, depth = np.unique(cells[:, [0, 2]], axis=0, return_counts=True)
        deep = depth >= 3
        return np.bincount(cols[deep, 0], weights=depth[deep], minlength=70)[:70]

    def find_levels(self):
        """Tampos vistos pela camera (mesa ou prateleiras), do mais baixo ao mais alto.

        Uma prateleira acima da camera nao aparece: a camera so ve o tampo de
        cima. Com mais de um tampo (estante), a base nao entra por baixo.
        """
        band = self.cloud_band()
        scores = self.surface_scores(band)
        levels = []
        for i in np.argsort(scores)[::-1]:
            if scores[i] < LEVEL_MIN_CELLS:
                break
            height = 0.4 + 0.01 * int(i) + 0.005
            if any(abs(height - lv.height) < LEVEL_GAP for lv in levels):
                continue
            top = band[np.abs(band[:, 2] - height) < 0.015]
            table = self.table_from(float(np.median(top[:, 2])), top[:, :2], log=False)
            if table.s_max - table.s_min >= LEVEL_MIN_WIDTH and table.depth >= LEVEL_MIN_DEPTH:
                levels.append(table)
        levels.sort(key=lambda lv: lv.height)
        for lv in levels:
            lv.under_ok = len(levels) == 1
        self.log('tampos a frente: ' + (', '.join(f'{lv.height:.2f} m' for lv in levels) or 'nenhum'))
        return levels

    def cloud_band(self):
        """Pontos da camera (em base_link) entre 0,4 e 1,1 m de altura, a frente do robo."""
        pts = self.cloud_points()
        # ignora o chao, o proprio robo e o que esta longe
        band = pts[(pts[:, 2] > 0.4) & (pts[:, 2] < 1.1) & (pts[:, 0] > 0.35)
                   & (np.hypot(pts[:, 0], pts[:, 1]) < 3.0)]
        if len(band) < 200:
            raise ManipulationError('table_not_found', 'Mesa nao encontrada na nuvem de pontos')
        return band

    def cloud_points(self):
        """Pontos da camera em base_link (1 de cada 4 se a nuvem for densa)."""
        start = time.time()
        while self.cloud is None:
            self.check()
            if time.time() - start > 10.0:
                # robo real: a visao precisa mandar a nuvem (veja o README)
                raise ManipulationError(
                    'timeout', f'A camera nao esta mandando a nuvem de pontos ({self.cloud_topic})')
            time.sleep(0.05)
        msg = self.cloud
        offsets = {f.name: f.offset for f in msg.fields}
        dtype = np.dtype({'names': ['x', 'y', 'z'], 'formats': ['<f4'] * 3,
                          'offsets': [offsets['x'], offsets['y'], offsets['z']],
                          'itemsize': msg.point_step})
        raw = np.frombuffer(bytes(msg.data), dtype=dtype)
        step = 4 if len(raw) > CLOUD_DENSE else 1
        pts = np.stack([raw['x'], raw['y'], raw['z']], axis=1).astype(np.float64)[::step]
        pts = pts[np.isfinite(pts).all(axis=1)]
        m = self.lookup(BASE, msg.header.frame_id)
        return pts @ m[:3, :3].T + m[:3, 3]

    def measure_height(self, center, table, pts=None):
        """Altura do objeto (centro em odom) apoiado no tampo `table`, pela
        nuvem de pontos (veja OBJECT_COLUMN), ou None se a camera nao o ve."""
        if pts is None:
            pts = self.cloud_points()
        c = self.to_frame(BASE, ODOM, center)
        above = level_above(self.levels, table.height)
        ceiling = table.height + 0.40 if above is None else above.height - SHELF_BOARD - 0.01
        near = pts[(np.hypot(pts[:, 0] - c[0], pts[:, 1] - c[1]) < OBJECT_COLUMN)
                   & (pts[:, 2] > table.height + 0.01) & (pts[:, 2] < ceiling)]
        if len(near) < 10:
            return None
        return float(np.percentile(near[:, 2], 99)) - table.height

    def find_table(self):
        height, xy = self.table_top()
        return self.table_from(height, xy)

    def table_from(self, height, xy, log=True):
        """Mesa (em odom) a partir da altura e dos pontos do tampo (x, y em base_link)."""
        # angulo da borda: o que deixa mais pontos encostados numa reta
        best = None
        for deg in range(-60, 61):
            a = math.radians(deg)
            d = xy[:, 0] * math.cos(a) + xy[:, 1] * math.sin(a)
            edge = np.percentile(d, 1)
            score = np.count_nonzero(d < edge + 0.015)
            if best is None or score > best[0]:
                best = (score, a, edge)
        _, a, edge = best
        n = np.array([math.cos(a), math.sin(a)])
        t = np.array([-math.sin(a), math.cos(a)])
        d = xy @ n
        s = xy @ t
        s_min, s_max = (float(v) for v in np.percentile(s, [1, 99]))
        depth = float(np.percentile(d, 99) - edge)
        mid_base = edge * n + 0.5 * (s_min + s_max) * t
        to_odom = self.lookup(ODOM, BASE)
        mid = (to_odom @ np.array([mid_base[0], mid_base[1], height, 1.0]))[:2]
        table = Table(height, wrap(self.base_yaw() + a), mid, s_min - 0.5 * (s_min + s_max),
                      s_max - 0.5 * (s_min + s_max), depth)
        if log:
            self.log(f'mesa: altura {height:.3f} m, borda a {edge:.3f} m, '
                     f'girada {math.degrees(a):+.0f} graus em relacao ao robo, '
                     f'{s_max - s_min:.2f} m de largura visivel')
        return table

    def table_under(self, center):
        """Mesa ou prateleira onde o objeto (centro em odom) esta apoiado.

        Guarda todos os tampos vistos em self.levels (cena do MoveIt e quanto
        levantar). Sem nenhum tampo claro, usa o jeito antigo (o tampo com
        mais pontos).
        """
        self.levels = self.find_levels()
        if not self.levels:
            table = self.find_table()
            self.levels = [table]
            return table
        z = self.to_frame(BASE, ODOM, center)[2]
        table = level_below(self.levels, z)
        if table is None:
            raise ManipulationError(
                'table_not_found', f'Nao achei o tampo embaixo do objeto (a {z:.2f} m; acima da camera?)')
        self.log(f'objeto apoiado no tampo de {table.height:.2f} m')
        return table

    def headroom(self, table):
        """Espaco livre acima do tampo ate a prateleira de cima (None = aberto em cima)."""
        above = level_above(self.levels, table.height)
        return None if above is None else above.height - SHELF_BOARD - table.height

    def height(self, name):
        """Altura do objeto: a da tabela por classe ou a medida pela camera
        (self.measured, veja OBJECT_COLUMN), a maior."""
        measured = self.measured.get(name)
        if measured is None:
            return HEIGHT.get(name, DEFAULT_HEIGHT)
        return max(HEIGHT.get(name, 0.0), measured)

    def top_above_table(self, name, grip):
        """Ate onde vai o que esta na garra (objeto ou a propria garra) acima
        do tampo, com o objeto apoiado; grip: altura da pega acima do tampo."""
        return max(self.height(name), grip + GRIPPER_ABOVE)

    def lift_for(self, table, name, grip, extra=0.0):
        """Quanto levantar o objeto acima do tampo: LIFT, ou menos se houver
        prateleira em cima (nem o objeto nem a garra podem bater nela).
        grip: altura da pega acima da base do objeto; extra: o objeto ja esta
        extra acima do tampo."""
        room = self.headroom(table)
        if room is None:
            return LIFT
        top = self.top_above_table(name, grip)
        return max(MIN_LIFT, min(LIFT, room - top - SHELF_MARGIN - extra))

    def fits(self, table, name):
        """O objeto cabe entre o tampo e a prateleira de cima (para apoiar).

        Basta entrar MIN_LIFT acima da altura de soltar com 5 mm de folga em
        cima. A pega, ainda nao feita, e estimada como a deitada.
        """
        room = self.headroom(table)
        grip = max(FLAT_GRASP_MIN, 0.35 * self.height(name))
        return room is None or self.top_above_table(name, grip) + 0.015 + MIN_LIFT + 0.005 <= room

    def edge_distance(self, table):
        """Distancia da base ate a borda da mesa (na direcao da mesa)."""
        x, y, _ = self.pose2d()
        return float((table.edge_mid - np.array([x, y])) @ table.normal)

    def table_closer_than(self, distance):
        try:
            return self.edge_distance(self.find_table()) < distance
        except ManipulationError as exc:
            if exc.code != 'table_not_found':
                raise
            return False

    # ---------- 3. base ----------
    def pose2d(self):
        self.check()
        while self.odom is None:
            time.sleep(0.05)
        p = self.odom.pose.pose
        return p.position.x, p.position.y, quat_to_yaw(p.orientation)

    def stop(self):
        """Para a base, so se este programa mexeu nela (base_used). Sem isso, mandava "parar" no
        fim de todo pedido e podia atrapalhar a navegacao, que e quem mexe a base (2026-11-25)."""
        if not getattr(self, 'base_used', False):
            return
        for _ in range(3):
            self.cmd_pub.publish(Twist())
            time.sleep(0.05)

    def turn_to(self, yaw_goal):
        start = time.time()
        while True:
            err = wrap(yaw_goal - self.pose2d()[2])
            if abs(err) < 0.01:
                break
            if time.time() - start > BASE_TIMEOUT:
                self.stop()
                raise ManipulationError('base_blocked', 'A base nao conseguiu girar (travada?)')
            cmd = Twist()
            cmd.angular.z = max(-0.4, min(0.4, 1.5 * err))
            if abs(cmd.angular.z) < 0.05:
                cmd.angular.z = math.copysign(0.05, err)
            self.base_used = True
            self.cmd_pub.publish(cmd)
            time.sleep(0.02)
        self.stop()

    def drive_to(self, goal, speed=0.15):
        """Anda ate goal (x, y em odom); precisa ja estar virado para la."""
        start = time.time()
        while True:
            x, y, yaw = self.pose2d()
            dx, dy = goal[0] - x, goal[1] - y
            ahead = dx * math.cos(yaw) + dy * math.sin(yaw)
            if ahead < 0.005:
                break
            if time.time() - start > BASE_TIMEOUT:
                self.stop()
                raise ManipulationError('base_blocked', 'A base nao conseguiu andar (travada?)')
            cmd = Twist()
            cmd.linear.x = max(0.03, min(speed, 0.8 * ahead))
            if ahead > 0.05:
                cmd.angular.z = max(-0.3, min(0.3, 1.5 * wrap(math.atan2(dy, dx) - yaw)))
            self.base_used = True
            self.cmd_pub.publish(cmd)
            time.sleep(0.02)
        self.stop()

    def back_up(self, distance, speed=0.08):
        """Anda de re `distance` metros em linha reta."""
        x0, y0, _ = self.pose2d()
        start = time.time()
        while math.hypot(self.pose2d()[0] - x0, self.pose2d()[1] - y0) < distance:
            if time.time() - start > BASE_TIMEOUT:
                self.stop()
                raise ManipulationError('base_blocked', 'A base nao conseguiu andar de re (travada?)')
            cmd = Twist()
            cmd.linear.x = -speed
            self.base_used = True
            self.cmd_pub.publish(cmd)
            time.sleep(0.02)
        self.stop()
        self.log(f'recuei {distance:.2f} m')

    def turn_room(self):
        """Raio que a base varre girando no lugar: os cantos dela ou a garra
        (base e ponta dos dedos, que ficam no -z do ee), o que for mais longe."""
        m = self.lookup(BASE, EE_LINK)
        tip = m[:3, 3] - FINGER_TIP * m[:3, 2]
        return max(BASE_CORNER, math.hypot(m[0, 3], m[1, 3]), math.hypot(tip[0], tip[1]))

    def approach_reach(self, center, table, arm=TARGET_X, y=TARGET_Y):
        """Onde `center` fica a frente da base (x em base_link) quando o approach terminar.

        arm: ate onde o braco alcanca nessa pega (arm_reach). O robo para o
        mais longe da borda que o braco alcanca, ate SAFE_GAP de folga; com o
        objeto em TARGET_Y, nunca mais perto do que com ele em TARGET_X (como
        antes). y: veja approach.
        """
        n, t = table.normal, table.along
        c = center[:2]
        # distancia (na direcao da mesa) entre o objeto e a borda
        inside = float((c - table.edge_mid) @ n)
        # pode entrar por baixo do tampo se a base ficar longe das pernas
        side = float((c - table.edge_mid) @ t) - y
        under = table.under_ok and table.s_min + LEG_CLEARANCE <= side <= table.s_max - LEG_CLEARANCE
        near = (EDGE_MIN_X_UNDER if under else EDGE_MIN_X) + inside
        if near > MAX_REACH_X:
            raise ManipulationError(
                'out_of_reach', f'Objeto a {inside:.2f} m da borda da mesa; o braco nao alcanca')
        if abs(y - TARGET_Y) < 0.005:
            arm = max(TARGET_X, arm)
        return max(near, min(BASE_FRONT + SAFE_GAP + inside, arm))

    def approach(self, center, table, arm=TARGET_X, y=TARGET_Y, picking=False):
        """Para de frente para a mesa com o objeto em (approach_reach, y) da base.

        y: o normal e TARGET_Y; para o lado, a propria garra vai ate o objeto
        e a base nao precisa andar de lado (veja arm_side). Ja de frente
        para o movel: na mesma linha (LINE_TOL), so anda para a frente ou de
        re; para o lado, recua antes o que precisa para girar (turn_room).
        """
        n, t = table.normal, table.along
        c = center[:2]
        reach = self.approach_reach(center, table, arm, y)
        self.log(f'parando com o objeto a {reach:.2f} m da base: '
                 f'{(reach - float((c - table.edge_mid) @ n) - BASE_FRONT) * 100:.0f} cm de folga ate a borda')
        goal = c - reach * n - y * t
        x0, y0, yaw0 = self.pose2d()
        start = np.array([x0, y0])
        if picking and not REVERSE_BEFORE_PICK:
            # sem re: so vai para a frente, na direcao da mesa (o lado fica com o braco)
            ahead = float((goal - start) @ n)
            side = float((goal - start) @ t)
            if abs(side) > LINE_TOL:
                self.log(f'objeto {abs(side) * 100:.0f} cm fora da linha da base: sem re, '
                         f'a base so anda para a frente e o braco alcanca o lado')
            self.turn_to(table.yaw)
            if ahead > 0.005:
                x0, y0, _ = self.pose2d()
                self.drive_to(np.array([x0, y0]) + ahead * n, speed=0.08)
            else:
                self.log(f'ja perto da mesa ({-ahead * 100:.0f} cm alem do ponto): a base nao anda')
            self.turn_to(table.yaw)
            self.sleep(1.0)
            return
        if abs(wrap(yaw0 - table.yaw)) < 0.3:
            if abs(float((goal - start) @ t)) <= LINE_TOL:
                back = -float((goal - start) @ n)  # lugar atras: de re, sem dar meia-volta
            else:
                back = self.turn_room() + TURN_MARGIN - self.edge_distance(table)
            if back > 0.005:
                self.back_up(back)
                x0, y0, _ = self.pose2d()
                start = np.array([x0, y0])
        straight = min(FINAL_STRAIGHT, max(0.0, float((goal - start) @ n)))
        before = goal - straight * n
        self.log(f'indo para {np.round(goal, 2)} em odom, de frente para a mesa '
                 f'({math.degrees(table.yaw):+.0f} graus)')
        if np.linalg.norm(before - start) > 0.02:
            self.turn_to(math.atan2(*(before - start)[::-1]))
            self.drive_to(before)
        self.turn_to(table.yaw)
        if straight > 0.005:
            self.drive_to(goal, speed=0.08)
        self.turn_to(table.yaw)
        self.sleep(1.0)

    # ---------- 4. cena do MoveIt ----------
    def set_scene(self, table, obstacles):
        to_base = np.linalg.inv(self.lookup(ODOM, BASE))
        yaw = wrap(table.yaw - self.base_yaw())
        center2d = table.edge_mid + 0.5 * table.depth * table.normal
        center = (to_base @ np.array([center2d[0], center2d[1], table.height - 0.02, 1.0]))[:3]
        scene = PlanningScene(is_diff=True)
        # id vazio + REMOVE apaga os objetos de uma pega anterior
        scene.world.collision_objects.append(CollisionObject(operation=CollisionObject.REMOVE))
        scene.world.collision_objects.append(self.box(
            'table', center, yaw, [table.depth, table.s_max - table.s_min, 0.04]))
        # estante: as outras prateleiras tambem (a de cima e a que o braco pode bater)
        shelves = [lv for lv in self.levels if abs(lv.height - table.height) >= LEVEL_GAP]
        for i, lv in enumerate(shelves):
            c2d = lv.edge_mid + 0.5 * lv.depth * lv.normal
            c = (to_base @ np.array([c2d[0], c2d[1], lv.height - SHELF_BOARD / 2, 1.0]))[:3]
            scene.world.collision_objects.append(self.box(
                f'shelf_{i}', c, wrap(lv.yaw - self.base_yaw()), [lv.depth, lv.s_max - lv.s_min, SHELF_BOARD]))
        for i, p in enumerate(obstacles):
            q = (to_base @ np.append(p, 1.0))[:3]
            r = 0.045
            # em pe no tampo em que esta apoiado, sem passar da prateleira de cima
            base = level_below(self.levels, q[2])
            if base is not None:
                bottom = base.height
            elif q[2] - table.height <= LEVEL_MAX_ABOVE:
                bottom = table.height  # mesa sem os tampos detectados (jeito antigo)
            else:
                # numa prateleira que a camera nao ve (acima dela): fica na
                # altura em que a visao o viu. Apoiado no tampo da pega, uma
                # garrafa de cima virava um cilindro ao lado da caneca do meio.
                bottom = q[2] - 0.10
            above = level_above(self.levels, bottom)
            top = bottom + 0.25 if above is None else min(bottom + 0.25, above.height - 0.03)
            scene.world.collision_objects.append(self.cylinder(
                f'obstacle_{i}', [q[0] + r, q[1], 0.5 * (bottom + top)], r, top - bottom))
        self.wait(self.scene_client.call_async(ApplyPlanningScene.Request(scene=scene)))
        self.log(f'cena: mesa + {len(shelves)} prateleiras + {len(obstacles)} obstaculos')

    def drop_from_scene(self, name):
        """Tira um objeto da cena do MoveIt (pelo nome, ex.: 'table')."""
        scene = PlanningScene(is_diff=True)
        scene.world.collision_objects.append(CollisionObject(id=name, operation=CollisionObject.REMOVE))
        self.wait(self.scene_client.call_async(ApplyPlanningScene.Request(scene=scene)))

    def clear_scene(self):
        """Tira da cena do MoveIt a mesa e os objetos de um pedido anterior.

        Eles ficam presos a base_link: depois que o robo anda, estariam no
        lugar errado (o MoveIt acharia que o braco ja esta batendo neles).
        """
        scene = PlanningScene(is_diff=True)
        scene.world.collision_objects.append(CollisionObject(operation=CollisionObject.REMOVE))
        self.wait(self.scene_client.call_async(ApplyPlanningScene.Request(scene=scene)))

    @staticmethod
    def pose(center, yaw=0.0):
        p = Pose(position=Point(x=float(center[0]), y=float(center[1]), z=float(center[2])))
        p.orientation.z, p.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
        return p

    def box(self, name, center, yaw, size):
        obj = CollisionObject(id=name, operation=CollisionObject.ADD)
        obj.header.frame_id = BASE
        obj.primitives.append(SolidPrimitive(type=SolidPrimitive.BOX, dimensions=list(map(float, size))))
        obj.primitive_poses.append(self.pose(center, yaw))
        return obj

    def cylinder(self, name, center, radius, height):
        obj = CollisionObject(id=name, operation=CollisionObject.ADD)
        obj.header.frame_id = BASE
        obj.primitives.append(SolidPrimitive(type=SolidPrimitive.CYLINDER, dimensions=[float(height), float(radius)]))
        obj.primitive_poses.append(self.pose(center))
        return obj

    # ---------- 5. braco e garra ----------
    def send_move(self, constraints):
        goal = MoveGroup.Goal()
        req = goal.request
        req.group_name = GROUP
        req.num_planning_attempts = 5
        req.allowed_planning_time = 10.0
        # braco real (2026-11-12, pedido do Joao): 0,25 do motion.max_speed da ponte
        # (60 graus/s -> 15 graus/s); era 0,15
        req.max_velocity_scaling_factor = 0.25
        req.max_acceleration_scaling_factor = 0.25
        req.start_state.is_diff = True
        req.goal_constraints.append(constraints)
        goal.planning_options.plan_only = False
        result = self.run_action(self.move_client, goal)
        return result is not None and result.error_code.val == MoveItErrorCodes.SUCCESS

    def move_joints(self, values, tolerance=0.01):
        c = Constraints()
        for name, value in zip(ARM_JOINTS, values):
            c.joint_constraints.append(JointConstraint(
                joint_name=name, position=float(value),
                tolerance_above=tolerance, tolerance_below=tolerance, weight=1.0))
        return any(self.send_move(c) for _ in range(3))

    def move_home(self):
        return self.move_joints([0.0] * 7)

    def arm_at(self, target, tolerance=0.05):
        return self.arm is not None and float(np.max(np.abs(self.arm - np.array(target)))) < tolerance

    def move_carry(self, via_ready=False):
        """Vai para a postura de transporte (CARRY).

        via_ready: passa antes pela READY. Use quando a garra puder estar em
        cima da mesa (fim da pega ou de apoiar): de la, o giro para o lado
        acontece com a garra atras da borda da mesa.
        """
        if self.arm_at(CARRY):
            return True
        if via_ready and not self.arm_at(READY) and not self.move_joints(READY):
            return False
        return self.move_joints(CARRY)

    def fk_position(self, joints):
        """Onde a base da garra fica (base_link) com as juntas `joints`, ou None."""
        req = GetPositionFK.Request()
        req.header.frame_id = BASE
        req.fk_link_names = [EE_LINK]
        req.robot_state.is_diff = True
        req.robot_state.joint_state.name = ARM_JOINTS
        req.robot_state.joint_state.position = [float(v) for v in joints]
        if not self.fk_client.wait_for_service(timeout_sec=2.0):
            return None
        try:
            res = self.wait(self.fk_client.call_async(req), timeout=10.0)
        except ManipulationError:
            return None
        if res is None or res.error_code.val != MoveItErrorCodes.SUCCESS or not res.pose_stamped:
            return None
        p = res.pose_stamped[0].pose.position
        return np.array([p.x, p.y, p.z])

    def move_travel(self):
        """Da pega (garra deitada com o objeto) ate a posicao de viagem (CARRY).

        Primeiro a garra vai em linha reta, sem girar, ate o lugar dela na
        viagem: o objeto continua em pe e na mesma altura (o MoveIt nao conhece
        o objeto na garra; indo direto pelas juntas, a garrafa descia ate ~5 cm
        do tampo no caminho). Dali o ombro termina de subir para o lado.
        """
        if self.arm_at(CARRY):
            return True
        target = self.fk_position(CARRY)
        if target is None:
            self.get_logger().warn('Sem o lugar da garra na viagem (compute_fk): indo direto pelas juntas')
        else:
            here = self.lookup(BASE, EE_LINK)[:3, 3]
            if not self.move_line(target - here, min_fraction=0.9):
                self.get_logger().warn('Nao deu para levar a garra de lado em linha reta: indo direto pelas juntas')
        return self.move_joints(CARRY)

    def solve_ik(self, position, orientation, attempts=10):
        """Angulos das juntas para a garra ficar na pose (sem colisao), ou None."""
        req = GetPositionIK.Request()
        req.ik_request.group_name = GROUP
        # parte da postura ready: a solucao fica com o cotovelo para a frente
        req.ik_request.robot_state.is_diff = True
        req.ik_request.robot_state.joint_state.name = ARM_JOINTS
        req.ik_request.robot_state.joint_state.position = READY
        req.ik_request.avoid_collisions = True
        req.ik_request.ik_link_name = EE_LINK
        req.ik_request.pose_stamped = PoseStamped(pose=Pose(
            position=Point(x=float(position[0]), y=float(position[1]), z=float(position[2])),
            orientation=orientation))
        req.ik_request.pose_stamped.header.frame_id = BASE
        req.ik_request.timeout.nanosec = 200_000_000
        for _ in range(attempts):
            res = self.wait(self.ik_client.call_async(req))
            if res.error_code.val == MoveItErrorCodes.SUCCESS:
                state = res.solution.joint_state
                joints = {n: p for n, p in zip(state.name, state.position) if n.startswith('openarm_right_joint')}
                if joints[ARM_JOINTS[1]] > MAX_SHOULDER_ROLL:
                    continue  # ombro virado: sorteia outra
                return joints
        return None

    def line_from(self, joints, position, orientation):
        """So faz a conta (nada se mexe): linha reta da garra, saindo das juntas
        `joints`, ate position/orientation (base_link). Devolve (fracao que da
        para fazer, juntas no fim dela)."""
        req = GetCartesianPath.Request()
        req.header.frame_id = BASE
        req.start_state.is_diff = True
        req.start_state.joint_state.name = ARM_JOINTS
        req.start_state.joint_state.position = [float(v) for v in joints]
        req.group_name = GROUP
        req.link_name = EE_LINK
        req.waypoints = [Pose(position=Point(x=float(position[0]), y=float(position[1]), z=float(position[2])),
                              orientation=orientation)]
        req.max_step = 0.005
        req.jump_threshold = 0.0
        req.avoid_collisions = True
        res = self.wait(self.cartesian_client.call_async(req))
        traj = res.solution.joint_trajectory
        if not traj.points:
            return 0.0, list(joints)
        index = [traj.joint_names.index(n) for n in ARM_JOINTS]
        path = np.array([[p.positions[i] for i in index] for p in traj.points])
        if path[:, 1].max() > MAX_SHOULDER_ROLL:
            return 0.0, list(joints)
        return res.fraction, path[-1].tolist()

    def move_pose(self, position, orientation):
        joints = self.solve_ik(position, orientation)
        if joints is None:
            return False
        # o planejador sorteia caminhos: move_joints tenta ate 3 vezes
        return self.move_joints([joints[n] for n in ARM_JOINTS], tolerance=0.005)

    def move_line(self, delta, min_fraction=0.95):
        """Move a garra em linha reta (delta em base_link), mantendo a orientacao."""
        for _ in range(3):
            self.sleep(0.5)  # deixa o MoveIt receber a posicao atual do braco
            t = self.tf_buffer.lookup_transform(BASE, EE_LINK, Time()).transform
            target = Pose(orientation=t.rotation)
            target.position.x = t.translation.x + delta[0]
            target.position.y = t.translation.y + delta[1]
            target.position.z = t.translation.z + delta[2]
            req = GetCartesianPath.Request()
            req.header.frame_id = BASE
            req.start_state.is_diff = True
            req.group_name = GROUP
            req.link_name = EE_LINK
            req.waypoints = [target]
            req.max_step = 0.005
            req.jump_threshold = 0.0
            req.avoid_collisions = True
            # linhas retas (avancar, levantar com o objeto): 0,15 (era 0,1)
            req.max_velocity_scaling_factor = 0.15
            req.max_acceleration_scaling_factor = 0.15
            res = self.wait(self.cartesian_client.call_async(req))
            if res.fraction >= min_fraction:
                break
            self.get_logger().warn(f'Linha reta so {res.fraction * 100:.0f}% possivel, tentando de novo')
        else:
            return False
        result = self.run_action(self.exec_client, ExecuteTrajectory.Goal(trajectory=res.solution))
        return result is not None and result.error_code.val == MoveItErrorCodes.SUCCESS

    @staticmethod
    def radius(name):
        return RADIUS.get(name, DEFAULT_RADIUS)

    def grasp_plan(self, c0, table, name):
        """Inclinacao da garra e quanto a pega fica acima do centro do objeto (c0 em base_link)."""
        # Com a garra deitada, a palma (5,3 cm abaixo do eixo) bate no tampo se
        # o centro do objeto estiver a menos de 6 cm dele. Nesse caso (frutas)
        # a garra entra inclinada 30 graus para baixo: as almofadas chegam no
        # meio do objeto e a palma continua acima da mesa. Apertar uma esfera
        # acima do meio expulsa ela.
        tilt = 0.0 if c0[2] >= table.height + 0.06 else math.radians(30)
        # Inclinada, a pre-pega fica ~13 cm mais alta e mais perto do corpo: no
        # alto (acima de TILT_MAX_Z) o braco nao alcanca, e dentro de uma
        # estante a garra bate na prateleira de cima. Objeto alto o bastante
        # (caneca, garrafa) entra deitado e pega a FLAT_GRASP_MIN do tampo.
        if tilt and name not in ROUND and self.height(name) >= FLAT_MIN_HEIGHT and (
                c0[2] > TILT_MAX_Z or self.headroom(table) is not None):
            tilt = 0.0
        # Objetos altos (garrafa): pega no corpo, abaixo do centro da caixa da
        # visao; apertar o "ombro" arredondado empurra o objeto para cima.
        above = c0[2] - table.height
        if tilt:
            return tilt, 0.0
        z = max(FLAT_GRASP_MIN, 0.7 * above)
        if GRASP_HEIGHT > 0:
            z = min(z, GRASP_HEIGHT)
        return tilt, z - above

    def pick_lift(self, center, table, name, grip):
        """Quanto levantar e quanto puxar para tras depois de fechar a garra.

        Aberto em cima: levanta (lift_for) e recua RETREAT. Com prateleira em
        cima (pedido do Joao), levanta so MIN_LIFT, para desencostar do tampo,
        e puxa ate o objeto sair inteiro de baixo dela (PULL_MARGIN alem da
        borda): levantando o que cabia, a garrafa ia junto da prateleira de cima.
        """
        above = level_above(self.levels, table.height)
        if above is None:
            return self.lift_for(table, name, grip), RETREAT
        inside = float((np.asarray(center[:2]) - above.edge_mid) @ above.normal)
        return MIN_LIFT, max(RETREAT, inside + self.radius(name) + PULL_MARGIN)

    def pick_reach(self, center, table, name, y=TARGET_Y):
        """Ate onde o braco alcanca para pegar e levantar o objeto em y (arm_reach)."""
        c0 = self.to_frame(BASE, ODOM, center)
        tilt, grasp_dz = self.grasp_plan(c0, table, name)
        z = c0[2] + grasp_dz
        return arm_reach(z, z + self.pick_lift(center, table, name, z - table.height)[0], tilt, y)

    def plan_grasp(self, center, table, name):
        """Escolhe como a garra entra, conferindo a pega inteira ANTES de mexer o braco.

        Para cada jeito (garra deitada; se nao couber, apontada para cima,
        GRASP_PITCH_UP; pre-pega a PRE_GRASP_BACK e a metade), pede ao MoveIt
        a postura da pre-pega e as linhas retas de avancar e de levantar,
        cada uma saindo de onde a anterior termina. Fica com o primeiro jeito
        em que tudo cabe (a postura menos torcida dele) e devolve {'tilt'
        (negativo = para cima), 'back', 'joints' (da pre-pega)}.

        Sem nenhum: out_of_reach, com o braco ainda parado. Antes, o braco ia
        ate o objeto, fechava a garra e so entao descobria que nao dava para
        levantar (braco real, 2026-11-05: pega a 1,09 m de altura e 0,43 m a
        frente, "Linha reta so 62% possivel").
        """
        c0 = self.to_frame(BASE, ODOM, center)
        tilt0, grasp_dz = self.grasp_plan(c0, table, name)
        above = c0[2] - table.height
        offset = grasp_offset(self.radius(name))
        yaw = wrap(table.yaw - self.base_yaw())
        c = c0 + [0.0, 0.0, grasp_dz]
        lift = self.pick_lift(center, table, name, above + grasp_dz)[0]
        # inclinada para baixo (frutas): so desse jeito
        tilts = [tilt0] if tilt0 else [-math.radians(up) if up else 0.0 for up in GRASP_PITCH_UP]
        reached = 0
        for tilt in tilts:
            p = np.array([math.cos(tilt) * math.cos(yaw), math.cos(tilt) * math.sin(yaw), -math.sin(tilt)])
            for back in (PRE_GRASP_BACK, PRE_GRASP_BACK / 2):
                grip = c - offset * p
                best = None
                for q in gripper_orientations(yaw, tilt):
                    for _ in range(GRASP_IK_TRIES):
                        found = self.solve_ik(grip - back * p, q, attempts=1)
                        if found is None:
                            break
                        joints = [found[n] for n in ARM_JOINTS]
                        reached = max(reached, 1)
                        fraction, at_object = self.line_from(joints, grip, q)
                        if fraction < 0.95:
                            continue
                        reached = max(reached, 2)
                        fraction, _ = self.line_from(at_object, grip + [0.0, 0.0, lift], q)
                        if fraction < 0.95:
                            continue
                        # torcida: ombro aberto, antebraco e punho girados (juntas 2, 3 e 5)
                        twist = max(abs(joints[i]) for i in (1, 2, 4))
                        if best is None or twist < best[0]:
                            best = (twist, joints)
                if best is not None:
                    return {'tilt': tilt, 'back': back, 'joints': best[1]}
        why = ('a garra nao chega na frente dele', 'a garra nao consegue avancar ate ele',
               f'da para pegar, mas nao para levantar {lift * 100:.0f} cm')[min(reached, 2)]
        raise ManipulationError(
            'out_of_reach',
            f'O braco nao alcanca {name}: pega a {c[2]:.2f} m de altura, {c[0]:.2f} m a frente '
            f'e {abs(c[1]):.2f} m para a {"direita" if c[1] < 0 else "esquerda"} do centro da base ({why})')

    def grasp(self, center, table, name, carry=True, pull=True):
        """Pega o objeto; carry=False termina com a garra recuada, sem a postura de transporte.

        pull=False: so levanta, sem recuar (o objeto vai ser apoiado de volta
        no mesmo lugar, pick_and_place com target "same").
        """
        offset = grasp_offset(self.radius(name))
        c0 = self.to_frame(BASE, ODOM, center)
        _, grasp_dz = self.grasp_plan(c0, table, name)
        above = c0[2] - table.height
        # a pega inteira conferida antes de o braco sair do lugar (out_of_reach se nao couber)
        plan = self.plan_grasp(center, table, name)
        tilt, back = plan['tilt'], plan['back']

        def pointing():
            yaw = wrap(table.yaw - self.base_yaw())
            return yaw, np.array([math.cos(tilt) * math.cos(yaw),
                                  math.cos(tilt) * math.sin(yaw), -math.sin(tilt)])

        def ee_goal(back):
            """Base da garra, `back` metros antes da pega (em base_link)."""
            _, p = pointing()
            c = self.to_frame(BASE, ODOM, center) + [0.0, 0.0, grasp_dz]
            return c - (back + offset) * p

        yaw, p = pointing()
        n = np.array([math.cos(yaw), math.sin(yaw), 0.0])
        self.log(f'centro do objeto em base_link: {np.round(c0, 3)}, pega a '
                 f'{(above + grasp_dz) * 100:.0f} cm do tampo, garra '
                 + (f'apontada {math.degrees(-tilt):.0f} graus para cima (deitada, o braco nao alcanca)'
                    if tilt < 0 else f'inclinada {math.degrees(tilt):.0f} graus'))
        # Chegada do video do Joao (2026-11-20): primeiro o ombro sobe para o
        # lado (LATERAL) e a garra abre, depois o braco estica para a frente
        # com a garra acima e um pouco atras da pre-pega (STRETCH_*), e so entao
        # desce ate a pre-pega. Se um desses passos nao der (estante em cima,
        # mesa no caminho), segue direto para a pre-pega.
        self.stage('grasping', 'levantando o ombro para o lado...')
        lateral = self.arm_at(LATERAL) or self.move_joints(LATERAL)
        self.open_gripper()
        if not lateral:
            self.get_logger().warn('Nao consegui levantar o ombro para o lado; indo direto para a pre-pega')
        else:
            self.stage('grasping', 'esticando o braco para a frente...')
            goal = ee_goal(back + STRETCH_BACK) + [0.0, 0.0, STRETCH_UP]
            if not any(self.move_pose(goal, q)
                       for q in gripper_orientations(yaw, tilt - math.radians(STRETCH_PITCH))):
                self.get_logger().warn('Nao consegui esticar o braco acima do objeto; indo direto para a pre-pega')
        self.stage('grasping', 'descendo ate a pre-pega...')
        # a postura conferida no plano; se o planejador nao achar caminho ate
        # ela, qualquer outra da mesma pre-pega (como era antes do plano)
        if not self.move_joints(plan['joints'], tolerance=0.005) and not any(
                self.move_pose(ee_goal(back), q) for q in gripper_orientations(yaw, tilt)):
            raise ManipulationError('planning_failed', 'Nao achei caminho ate a pre-pega')
        self.stage('grasping', 'avancando ate o objeto...')
        if not self.move_line(back * pointing()[1]):
            raise ManipulationError('planning_failed', 'Nao consegui avancar ate o objeto')
        self.stage('grasping', 'fechando a garra...')
        pos = self.close_gripper()
        self.log(f'dedos parados em {pos[0]:+.2f} e {pos[1]:+.2f} rad')
        # altura do ponto de pega acima da base do objeto (apoiado na mesa) e
        # o "em cima" do objeto no ee (para apoiar em pe, veja upright)
        self.grasp_info = {'name': name, 'tilt': tilt, 'height': above + grasp_dz,
                           'up': self.lookup(BASE, EE_LINK)[:3, :3].T @ np.array([0.0, 0.0, 1.0])}
        # Com os dedos fechados, no MoveIt eles encostam no tampo e ele recusa
        # qualquer movimento (aconteceu na estante). Subindo, a garra se
        # afasta do tampo: tira so ele da cena; a prateleira de cima continua.
        self.drop_from_scene('table')
        lift, pull_back = self.pick_lift(center, table, name, above + grasp_dz)
        self.stage('lifting', 'levantando...')
        if not self.move_line([0.0, 0.0, lift]):
            raise ManipulationError('planning_failed', 'Nao consegui levantar')
        # Indo para a postura de transporte (pick_object), numa mesa sem nada
        # em cima: nao recua; levanta e vai direto (pedido do Joao,
        # 2026-11-17). A mesa volta para a cena do MoveIt (a garra ja subiu)
        # para o caminho ate a posicao de viagem passar por cima dela. Numa estante,
        # continua puxando: sem isso a garrafa bate na prateleira de cima.
        if pull and carry and level_above(self.levels, table.height) is None:
            pull = False
            self.set_scene(table, self.target_obstacles)
        if pull:
            self.stage('lifting', 'recuando...' if pull_back <= RETREAT else 'puxando para fora da prateleira...')
            # numa prateleira alta, a garra chega perto da cabeca do robo: recua o que der
            if not self.move_line(-pull_back * n, min_fraction=0.25):
                self.get_logger().warn('Recuo parcial')
        # juntas no fim do recuo: o place de volta no mesmo lugar comeca dali
        self.grasp_info['retreat'] = self.arm.copy()
        # posicao de viagem do video: ombro para o lado, objeto em pe na frente do braco
        if carry:
            self.stage('carrying', 'posicao de viagem (ombro para o lado)...')
            if not self.move_travel():
                self.get_logger().warn('Nao consegui ir para a posicao de viagem')
        why = self.dropped(name, center)
        if why:
            if not carry:
                # garra vazia perto do movel: recolhe na frente do corpo (READY).
                # Girando para a postura de transporte, o braco derrubou a
                # garrafa ao lado e o robo tombou no Gazebo.
                self.move_joints(READY)
            raise ManipulationError('object_dropped', why)

    def dropped(self, name, center):
        """Motivo se o objeto nao ficou na garra depois de levantar; '' se ficou.

        fingers (simulador): os dedos fecharam ate o fim. vision (braco real): a garra
        real aperta ate o motor chegar em "fechada" mesmo segurando uma garrafa macia
        (dedos em -0,004 rad com a garrafa na mao, 2026-11-16), entao os dedos nao
        dizem nada; olha se a visao ainda ve o objeto onde ele estava (a garra ja
        levantou 10 cm ou mais). Sem visao do lugar (braco na frente da camera),
        conta como pego. none: nao confere.
        """
        if self.drop_check == 'fingers':
            return 'A garra fechou ate o fim: o objeto caiu' if min(self.fingers[0]) > -0.05 else ''
        if self.drop_check != 'vision' or center is None:
            return ''
        self.objects_msgs.clear()
        self.sleep(1.5)
        for raw in list(self.objects_msgs):
            data = json.loads(raw.data)
            frame = data.get('frame_id') or CAMERA
            for obj in data.get('objects', []):
                xyz = obj.get('xyz')
                if not xyz or obj.get('class_name') != name:
                    continue
                p = self.to_frame(ODOM, frame, [xyz['x'], xyz['y'], xyz['z']])
                if np.linalg.norm(p[:2] - center[:2]) < 0.08 and abs(p[2] - center[2]) < 0.05:
                    return f'{name} continua na mesa: a garra nao segurou'
        return ''

    # ---------- tudo ----------
    def wait_moveit(self):
        for client in (self.move_client, self.exec_client):
            if not client.wait_for_server(timeout_sec=30.0):
                raise ManipulationError(
                    'moveit_unavailable', 'move_group nao respondeu (o launch do MoveIt esta rodando?)')
        self.cartesian_client.wait_for_service(timeout_sec=10.0)
        self.scene_client.wait_for_service(timeout_sec=10.0)
        self.ik_client.wait_for_service(timeout_sec=10.0)

    def run(self, name, drive, object_id=0, carry=True, near=None, known=None, pull=True):
        """Pega o objeto; devolve (classe, track_id) do que foi pego.

        carry=False: no fim, nao vai para a postura de transporte (o objeto
        vai ser apoiado em seguida no mesmo movel). pull: veja grasp.
        near: veja find_object.
        known: objeto ja visto antes (plano do pick_and_place_many), com
        'center' e 'obstacles' (odom), 'table' e 'levels' (tampos em odom) e
        'y' (veja approach). Nao olha de novo: pega direto de onde o robo
        estiver, com o braco na READY.
        """
        self.target = ('', 0)
        self.target_center = None
        self.target_table = None
        self.target_obstacles = []
        self.levels = []
        self.wait_moveit()
        self.clear_scene()  # mesa de uma pega anterior que falhou (o robo pode ter andado)
        y = TARGET_Y
        if known is not None:
            center, obstacles, table, y = known['center'], known['obstacles'], known['table'], known['y']
            self.levels = known['levels']
            self.target = (name, object_id)
            self.target_center = center
        else:
            # braco fora da frente da camera e seguro para andar: recolhido ou,
            # entre um objeto e outro do pick_and_place_many, ja levantado na
            # postura de transporte (sobe direto para a READY, sem descer antes)
            if not self.arm_at(CARRY):
                self.stage('preparing', 'recolhendo o braco...')
                self.move_home()
            for attempt in range(PICK_BACK_UP_TRIES + 1):
                self.stage('finding_object', f'procurando {label(name, object_id)}...')
                try:
                    name, object_id, center, obstacles = self.find_object(name, object_id, near=near)
                    self.target = (name, object_id)
                    self.target_center = center
                    break
                except ManipulationError as exc:
                    # perto da mesa a camera nao ve (ou confunde) o objeto: recua e olha de novo
                    if exc.code != 'object_not_found' or attempt == PICK_BACK_UP_TRIES:
                        raise
                    if not REVERSE_BEFORE_PICK:
                        # sem andar de re: so olha de novo, parado (a visao pode ter piscado)
                        self.log(f'{label(name, object_id)} nao apareceu: olhando de novo, parado')
                        self.sleep(1.0)
                        continue
                    if not drive or not self.table_closer_than(PICK_VIEW_EDGE):
                        raise
                    self.stage('approaching', 'afastando da mesa para ver melhor...')
                    self.back_up(PICK_BACK_UP_STEP)
            self.stage('finding_table', 'procurando a mesa...')
            table = self.table_under(center)
            measured = self.measure_height(center, table)
            if measured is not None:
                self.measured[name] = measured
                self.log(f'{label(name, object_id)}: {measured * 100:.0f} cm de altura')
        self.target_table, self.target_obstacles = table, obstacles
        # Andando ate o movel, o braco vai na READY (na frente do corpo, como
        # antes). Com a base parada, sobe direto do recolhido para o lado
        # (LATERAL, em grasp), como no video do Joao (2026-11-20).
        if drive:
            if not self.arm_at(READY):
                self.stage('preparing', 'levantando o braco (postura READY)...')
                if not self.move_joints(READY):
                    raise ManipulationError('planning_failed', 'Nao consegui levantar o braco')
            self.stage('approaching', 'chegando perto da mesa...')
            self.approach(center, table, self.pick_reach(center, table, name, y), y, picking=True)
        self.set_scene(table, obstacles)
        self.grasp(center, table, name, carry, pull)
        self.log(f'{label(name, object_id)} pego!')
        return name, object_id


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('object', nargs='?', default='', help='classe do YOLO: apple, orange, bottle, cup...')
    parser.add_argument('--id', type=int, default=0, help='track_id da visao: pega exatamente esse objeto')
    parser.add_argument('--no-drive', action='store_true', help='nao mexe a base (robo ja na mesa)')
    args = parser.parse_args(rclpy.utilities.remove_ros_args(sys.argv)[1:])
    if not args.object and not args.id:
        parser.error('diga a classe do objeto ou o --id')

    rclpy.init()
    node = PickObject()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    threading.Thread(target=executor.spin, daemon=True).start()
    try:
        node.run(args.object, drive=not args.no_drive, object_id=args.id)
        ok = True
    except ManipulationError as exc:
        node.get_logger().error(str(exc))
        ok = False
    finally:
        node.stop()
        executor.shutdown()
        node.destroy_node()
        rclpy.shutdown()
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
