#!/usr/bin/env python3
"""Recebe pedidos para o braco direito e executa (acoes ROS 2).

E por aqui que o modulo de interacao (a IA que entende o pedido da pessoa)
manda o robo pegar ou apoiar um objeto. Acoes (tipos em
rosie_manipulation_interfaces/action; contrato no README desse pacote):
  /rosie/manipulation/pick_object     PickObject: pega um objeto da mesa
  /rosie/manipulation/place_object    PlaceObject: apoia na mesa o objeto da garra
  /rosie/manipulation/drop_object     DropObject: solta no chao, na frente do robo do
                                      lado direito, o que esta na garra (goal vazio; a
                                      base nao anda e nao procura lugar: a navegacao
                                      leva o robo ate o ponto antes; bag_task.py)
  /rosie/manipulation                 ManipulationTask: um comando (testes, a bolsa e a garra)

Precisa rodando: robo (Gazebo ou real), move_group e a visao (rosie_perception).

  ros2 run rosie_moveit_config manipulation_server.py --ros-args -p use_sim_time:=true

Comandos da ManipulationTask (campo command, em ingles):
  pick         pega `object` (classe do YOLO) na mesa a frente; com object_id
               (track_id da visao), pega exatamente esse objeto
  place        apoia na mesa a frente o objeto que esta na garra e solta; logo
               depois de um pick, com a base no mesmo lugar, de volta onde estava
  receive_bag  pega a bolsa da mao da pessoa a frente (prova 5.1, bag_task.py)
  place_bag    deixa a bolsa no chao, ao lado do robo (bag_task.py)
  open, close, home, carry

Posicao do braco no fim:
  pick                 objeto na garra, na postura de transporte (ate o place)
  receive_bag          bolsa na garra, braco para o lado com o cotovelo dobrado (BAG_HOLD:
                       na posicao inicial a bolsa arrastaria no chao) ate o drop_object/place_bag
  place, place_bag, drop_object  posicao inicial: braco recolhido e garra vazia fechada
                       sem apertar (perto de uma mesa, o robo recua antes)
  home (garra vazia)   garra fechada sem apertar; close vazio tambem

Um pedido por vez, somando as acoes (o braco e um so): se chegar outro
durante a execucao, ele e recusado (quem pediu recebe accepted = false). Se
dois chegarem juntos e os dois forem aceitos, o segundo termina na hora com
error_code "busy". O cancelamento e conferido entre os movimentos (o
movimento do braco que ja comecou termina antes de parar).

As tarefas antigas (pick_and_place, pick_and_place_many, entregar na mao,
frases inteiras e o modo autonomo da prova 6.4) sairam em 2026-11-22: a regra
mudou e as novas vao ser feitas do zero (pedido do Joao). Backup em
staging/backups/rosie_moveit_config-antes-bolsa-20261122.tar.gz.
"""
import json
import math
import threading
import time

import numpy as np
import rclpy
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rosie_manipulation_interfaces.action import DropObject as DropObjectAction
from rosie_manipulation_interfaces.action import ManipulationTask
from rosie_manipulation_interfaces.action import PickObject as PickObjectAction
from rosie_manipulation_interfaces.action import PlaceObject as PlaceObjectAction

from bag_task import BAG, BagTask
from pick_object import (
    BASE,
    CAMERA,
    CARRY,
    EE_LINK,
    GRIPPER_REST,
    LATERAL,
    MAX_REACH_X,
    ODOM,
    PRE_GRASP_BACK,
    READY,
    RETREAT,
    STRETCH_UP,
    TABLE_BACK_UP,
    TABLE_BLIND,
    TARGET_Y,
    ManipulationError,
    arm_reach,
    grasp_offset,
    gripper_orientations,
    label,
    upright,
    wrap,
)

COMMANDS = ('pick', 'place', 'receive_bag', 'place_bag', 'open', 'close', 'home', 'carry')
# Acoes separadas de pegar e deixar (usadas pela Interaction)
PICK_ACTION = '/rosie/manipulation/pick_object'
PLACE_ACTION = '/rosie/manipulation/place_object'
# Soltar no chao na frente do robo (acao propria, pedido do Joao em 2026-11-23)
DROP_ACTION = '/rosie/manipulation/drop_object'
# place_object: so a mesa ("person", entregar na mao, saiu em 2026-11-22)
PLACE_TARGETS = ('', 'table')
# Outros nomes comuns em ingles -> classe do YOLO (o resto ja e o nome do YOLO)
ALIASES = {
    'ball': 'sports ball', 'phone': 'cell phone', 'cellphone': 'cell phone',
    'mobile phone': 'cell phone', 'smartphone': 'cell phone', 'mug': 'cup',
    'remote control': 'remote', 'television': 'tv', 'sofa': 'couch', 'plant': 'potted plant',
    'teddy': 'teddy bear', 'doughnut': 'donut', 'fridge': 'refrigerator',
    'hair dryer': 'hair drier', 'glass': 'wine glass', 'water bottle': 'bottle',
}

# Apoiar na mesa: o objeto fica a PLACE_INSIDE da borda, e a garra desce ate
# a base dele ficar PLACE_CLEARANCE acima do tampo antes de abrir. Com 12 cm,
# na prateleira de baixo (onde o braco alcanca menos) o robo parava a 3,5 cm
# da estante; com 8 cm, a ~7,5 cm (a garrafa fica a ~5 cm da borda).
PLACE_INSIDE = 0.08
PLACE_CLEARANCE = 0.015
# place_object: a garra vai da postura de transporte direto para isso acima da
# altura de soltar e desce so o resto (antes: 10 cm acima, na frente do lugar)
PLACE_DIRECT_LIFT = 0.03
# Se a descida falhar, solta assim mesmo quando o objeto esta a no maximo isso
# acima do tampo (cai em pe)
MAX_DROP = 0.045
# Ao soltar, cada dedo precisa abrir pelo menos isso (rad) antes de a garra recuar
RELEASE_OPEN = 0.15
PLACE_STEP = 0.10          # distancia entre lugares tentados ao longo da borda
# sem objetos da visao a menos disso do lugar (com 10 cm, na estante, a caneca
# na garra ia colada na vizinha e os dedos batiam nela; aberta, a ponta do dedo
# vai ~8,5 cm para o lado do centro do objeto)
PLACE_FREE_RADIUS = 0.13
# place (place_object) depois de um pick sem a base sair do lugar (no maximo
# ORIGIN_MAX_MOVE e ORIGIN_MAX_TURN desde o fim da pega): o objeto volta para
# onde estava, no mesmo tampo (pedido do Joao). Mais longe, a navegacao levou
# o robo para outro movel, e ele procura um lugar livre.
ORIGIN_MAX_MOVE = 0.30
ORIGIN_MAX_TURN = math.radians(20)
# home, carry e place: o braco varre a frente do robo (ate ~0,4 m da base,
# na altura da mesa). Com uma mesa mais perto que ARM_CLEARANCE, o braco bate
# nela ou derruba o que esta em cima (testado: o home derrubou a caneca), entao
# o robo recua antes. So conta como mesa um tampo com pelo menos
# TABLE_MIN_DEPTH de fundo (uma pessoa de pe na frente nao conta).
ARM_CLEARANCE = 0.65
# Fim da tarefa (finish): o braco recolhe perto do corpo e so depois desce
# para a posicao inicial (pedido do Joao, 2026-11-18). Ombro 29 graus para
# tras e cotovelo dobrado 123 graus. Descendo direto da READY, o antebraco
# estica para a frente e a ponta dos dedos (braco real) passa a 0,42 m da base
# na altura da mesa: bateria no objeto que acabou de ser apoiado. Passando por
# FOLD, ela fica a no maximo 0,28 m da base abaixo de 0,73 m de altura e
# 0,32 m abaixo de 0,92 m (conta pelo modelo do braco real; a frente da base
# fica a 0,20 m). Mao dobrada (junta 6) ou mais um ponto no meio quase nao
# mudam isso.
FOLD = [-0.5, 0.0, 0.0, 2.15, 0.0, 0.0, 0.0]
# Com a base parada (sem poder recuar ate ARM_CLEARANCE), o braco recolhe e
# desce se a borda da mesa estiver a pelo menos FOLD_CLEARANCE da base; mais
# perto, fica na postura de transporte, como antes. No teste de 2026-11-18
# (base parada, borda vista a 0,53 m, garrafa a 0,39 m) o braco ficava na
# postura de transporte. A camera nao ve a mesa a menos de ~0,5 m: a borda de
# verdade pode estar mais perto que a vista (ali, uns 0,33 m).
FOLD_CLEARANCE = 0.38
TABLE_MIN_DEPTH = 0.25


class ManipulationServer(BagTask):
    def __init__(self):
        super().__init__('manipulation_server')
        self.holding = ''
        self.origin = None  # de onde o ultimo pick tirou o objeto da garra (veja origin_here)
        self.lock = threading.Lock()
        # as acoes dividem o mesmo braco (self.lock): um pedido por vez
        self.servers = [
            ActionServer(
                self, action, name,
                execute_callback=execute,
                goal_callback=self.on_goal,
                cancel_callback=lambda _: CancelResponse.ACCEPT,
                callback_group=ReentrantCallbackGroup(),
            )
            for action, name, execute in (
                (ManipulationTask, '/rosie/manipulation', self.execute),
                (PickObjectAction, PICK_ACTION, self.execute_pick),
                (PlaceObjectAction, PLACE_ACTION, self.execute_place),
                (DropObjectAction, DROP_ACTION, self.execute_drop),
            )
        ]
        self.log(f'pronto: esperando pedidos em /rosie/manipulation, {PICK_ACTION}, {PLACE_ACTION} e {DROP_ACTION}')

    # ---------- acoes ----------
    def on_goal(self, req):
        # ocupado: recusa na hora. O resto (comando invalido) e aceito e
        # termina com error_code, para quem pediu saber o motivo.
        if self.lock.locked():
            self.get_logger().warn(f'recusado (ocupado): {self.describe(req)}')
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    @staticmethod
    def describe(req):
        """O pedido numa linha, para o log."""
        if isinstance(req, PickObjectAction.Goal):
            return f'pick_object {label(req.object_name, req.object_id)}'.strip()
        if isinstance(req, PlaceObjectAction.Goal):
            return f'place_object {req.target}'.strip()
        if isinstance(req, DropObjectAction.Goal):
            return 'drop_object'
        return f'{req.command} {label(req.object, req.object_id)}'.strip()

    def execute(self, goal_handle):
        return self.serve(goal_handle, ManipulationTask, lambda req, result: self.dispatch(req))

    def execute_pick(self, goal_handle):
        return self.serve(goal_handle, PickObjectAction, self.pick_object, self.pick_feedback)

    def execute_place(self, goal_handle):
        return self.serve(goal_handle, PlaceObjectAction, self.place_object)

    def execute_drop(self, goal_handle):
        return self.serve(goal_handle, DropObjectAction, self.drop_object)

    def serve(self, goal_handle, action, work, feedback=None):
        """Executa um pedido de qualquer uma das acoes e monta o resultado.

        work(req, result) faz o pedido e devolve o texto de sucesso (pode
        preencher outros campos do resultado). feedback(stage, text) monta a
        mensagem de andamento; sem ele, so stage e message.
        """
        req = goal_handle.request
        result = action.Result()
        if not self.lock.acquire(blocking=False):
            result.error_code = 'busy'
            result.message = 'Ja estou executando outro pedido'
            result.holding = self.holding
            goal_handle.abort()
            return result
        self.base_used = False   # stop() so manda "parar" se este pedido mexeu a base
        self.log(f'pedido: {self.describe(req)}')
        feedback = feedback or (lambda stage, text: action.Feedback(stage=stage, message=text))
        try:
            self.should_stop = lambda: goal_handle.is_cancel_requested
            self.on_stage = lambda stage, text: goal_handle.publish_feedback(feedback(stage, text))
            self.levels = []  # prateleiras de outro pedido (o robo pode ter andado)
            result.message = work(req, result)
            result.success = True
            goal_handle.succeed()
        except ManipulationError as exc:
            result.error_code = exc.code
            result.message = str(exc)
            self.get_logger().error(f'{exc.code}: {exc}')
            if goal_handle.is_cancel_requested:
                goal_handle.canceled()
            else:
                goal_handle.abort()
        except Exception as exc:  # erro inesperado: avisa e continua atendendo
            result.error_code = 'internal_error'
            result.message = f'Erro inesperado: {exc!r}'
            self.get_logger().error(result.message)
            goal_handle.abort()
        finally:
            self.stop()
            self.should_stop = lambda: False
            self.on_stage = None
            self.lock.release()
        result.holding = self.holding
        return result

    def dispatch(self, req):
        command = req.command.strip().lower()
        if command not in COMMANDS:
            raise ManipulationError(
                'invalid_command', f'Comando "{req.command}" desconhecido: use {", ".join(COMMANDS)}')
        return self.run_step(command, req.object.strip(), req.allow_base_motion, req.object_id)

    def pick_object(self, req, result):
        """Acao pick_object: pega o objeto e diz no resultado qual foi."""
        message = self.run_step('pick', req.object_name, req.allow_base_motion, req.object_id)
        result.object_name, result.object_id = self.target
        return message

    def pick_feedback(self, stage, text):
        """Andamento do pick_object, com o objeto escolhido pela visao (depois de achar)."""
        name, object_id = self.target
        return PickObjectAction.Feedback(stage=stage, message=text, object_name=name, object_id=object_id)

    def place_object(self, req, result):
        """Acao place_object: apoia na mesa o objeto que esta na garra."""
        if req.target.strip().lower() not in PLACE_TARGETS:
            raise ManipulationError('invalid_command', f'target "{req.target}" invalido: use "table"')
        name = self.holding
        message = self.run_step('place', '', req.allow_base_motion)
        result.object_name = name
        return message

    def drop_object(self, req, result):
        """Acao drop_object: solta no chao, na frente do robo, o que esta na garra.

        A base nao anda: a navegacao ja deixou o robo de frente para o ponto."""
        name = self.holding
        message = self.drop(drive=False)
        result.object_name = name
        return message

    def run_step(self, command, name, drive, object_id=0):
        if command == 'open':
            self.stage('releasing', 'abrindo a garra...')
            self.open_gripper()
            self.holding = ''
            return 'garra aberta'
        if command == 'close':
            self.stage('grasping', 'fechando a garra...')
            pos = self.close_gripper()
            if min(pos) > -0.05:
                self.gripper(GRIPPER_REST)  # vazia: fica fechada, sem apertar
                self.holding = ''
                return 'garra fechada (vazia)'
            self.holding = self.holding or 'unknown'
            return 'garra fechada segurando algo'
        # pedido errado volta na hora, sem esperar o MoveIt (e sem prender o braco)
        if command == 'pick':
            return self.pick(name, drive, object_id)  # o run() espera o MoveIt
        if command == 'receive_bag':
            return self.receive_bag(drive)  # confere a garra e espera o MoveIt
        if command == 'place_bag':
            return self.place_bag(drive)
        if command == 'place':
            if not self.holding:
                raise ManipulationError('not_holding', 'A garra nao esta segurando nada')
            if self.holding == BAG:
                raise ManipulationError('invalid_command', 'A garra esta com a bolsa: use a acao drop_object ou place_bag (chao)')
            self.wait_moveit()
            return self.place(drive)
        # home e carry
        self.wait_moveit()
        self.keep_clear_of_table(drive)
        self.clear_scene()
        self.stage('moving', 'recolhendo o braco...' if command == 'home' else 'postura de transporte...')
        if not (self.move_home() if command == 'home' else self.move_carry()):
            raise ManipulationError('planning_failed', 'Nao consegui mover o braco')
        if command == 'carry':
            return 'braco na postura de transporte'
        if self.holding:
            return 'braco recolhido'
        self.stage('moving', 'fechando a garra...')
        self.rest_gripper()
        return 'braco recolhido, garra fechada'

    # ---------- pegar ----------
    def pick(self, name, drive, object_id=0):
        # nome falado -> classe do YOLO ("Mug" -> "cup", "ball" -> "sports ball")
        name = name.strip().lower()
        name = ALIASES.get(name, name)
        if not name and not object_id:
            raise ManipulationError(
                'invalid_command', 'pick precisa do nome do objeto (classe do YOLO) ou do object_id')
        if self.holding:
            raise ManipulationError('already_holding', f'A garra ja esta segurando {self.holding}')
        self.grasp_info = None
        self.origin = None
        try:
            name, object_id = self.run(name, drive, object_id)
        except ManipulationError:
            # se ja tinha fechado no objeto e ele continua entre os dedos
            if self.grasp_info and self.fingers and min(self.fingers[0]) < -0.05:
                self.holding = self.grasp_info['name']
            raise
        self.holding = name
        # para o place devolver o objeto ao mesmo lugar (tampos e objetos em odom)
        self.origin = {'name': name, 'center': self.target_center, 'table': self.target_table,
                       'obstacles': list(self.target_obstacles), 'levels': list(self.levels),
                       'pose': self.pose2d()}
        return f'{label(name, object_id)} pego'

    # ---------- apoiar na mesa ----------
    def place(self, drive, avoid=()):
        """Apoia na mesa a frente e volta para a posicao inicial.

        Logo depois de um pick com a base no mesmo lugar, o objeto volta para
        onde estava (origin_here); senao, vai para um lugar livre da mesa a
        frente. avoid: lugares (odom) onde nao apoiar. Da postura de
        transporte a garra vai direto para cima do lugar (pedido do Joao,
        2026-11-17; veja release_on_table).
        """
        if not self.holding:
            raise ManipulationError('not_holding', 'A garra nao esta segurando nada')
        info = self.grasp_info or {'tilt': 0.0, 'height': 0.08}
        origin = self.origin_here()
        if origin is not None:
            # Usa a mesa e os objetos que o pick viu, sem olhar de novo (perto
            # do movel a camera nao ve o tampo). O braco fica na postura de
            # transporte enquanto a base chega (se precisar); depois a garra
            # vai direto para cima do lugar. Antes (origin_pre_place) a garra
            # descia na frente do lugar com o robo longe da mesa, e ai avancava.
            table, obstacles, self.levels = origin['table'], origin['obstacles'], origin['levels']
            center = origin['center']
            spot = np.array([center[0], center[1], table.height])
            self.log(f'{self.holding} volta para onde estava: odom {np.round(spot, 2)}')
            self.set_scene(table, obstacles)
            if drive:
                self.stage('approaching', 'chegando perto da mesa...')
                self.approach(spot, table, self.place_reach(table, info))
        else:
            # Olha a mesa com o braco na postura de transporte (CARRY), que
            # deixa a camera livre. Perto da mesa a camera nao ve a borda, por
            # isso recua antes se precisar.
            self.keep_clear_of_table(drive)
            self.clear_scene()
            if not self.arm_at(CARRY):
                self.stage('preparing', 'postura de transporte...')
                if not self.move_carry():
                    raise ManipulationError('planning_failed', 'Nao consegui ir para a postura de transporte')
            self.stage('finding_table', 'procurando a mesa...')
            table = self.find_table()
            obstacles = self.visible_objects()
            spot = self.free_spot(table, obstacles + list(avoid), drive)
            if drive:
                self.stage('approaching', 'chegando perto da mesa...')
                self.approach(spot, table, self.place_reach(table, info))
        self.set_scene(table, obstacles)
        self.release_on_table(spot, table, info, obstacles=obstacles)
        name, self.holding = self.holding, ''
        self.origin = None
        where = 'de volta onde estava' if origin is not None else 'na mesa'
        return f'{name} apoiado {where}' + self.finish(drive, table, spot)

    def origin_here(self):
        """De onde o ultimo pick tirou o objeto que esta na garra, se a base
        nao saiu do lugar desde entao (ORIGIN_MAX_*); senao None."""
        o = self.origin
        if o is None or o['name'] != self.holding or o['center'] is None or o['table'] is None:
            return None
        x, y, yaw = self.pose2d()
        x0, y0, yaw0 = o['pose']
        moved, turned = math.hypot(x - x0, y - y0), abs(wrap(yaw - yaw0))
        if moved > ORIGIN_MAX_MOVE or turned > ORIGIN_MAX_TURN:
            self.log(f'a base andou {moved:.2f} m e girou {math.degrees(turned):.0f} graus desde a pega: '
                     'procurando um lugar livre')
            return None
        return o

    def place_reach(self, table, info):
        """Ate onde o braco alcanca para apoiar o objeto no tampo (arm_reach)."""
        z = table.height + info['height'] + PLACE_CLEARANCE
        return arm_reach(z, z + self.lift_for(table, self.holding, info['height'], PLACE_CLEARANCE),
                         info['tilt'])

    def place_pose(self, spot, table, info, yaw):
        """Base da garra com o objeto apoiado em `spot` (base_link), quanto
        levantar antes de descer e as direcoes da garra (p) e da mesa (n)."""
        tilt, height = info['tilt'], info['height']
        offset = grasp_offset(self.radius(self.holding))
        p = np.array([math.cos(tilt) * math.cos(yaw), math.cos(tilt) * math.sin(yaw), -math.sin(tilt)])
        n = np.array([math.cos(yaw), math.sin(yaw), 0.0])
        ee = spot + [0.0, 0.0, height + PLACE_CLEARANCE] - offset * p
        # numa estante, entra mais baixo para o objeto nao bater na prateleira de cima
        lift = self.lift_for(table, self.holding, height, PLACE_CLEARANCE)
        return ee, lift, p, n

    def visible_objects(self, seconds=2.0):
        """Objetos que a visao ve (posicao em odom), menos o que esta na garra."""
        self.objects_msgs.clear()
        self.sleep(seconds)
        hand = self.lookup(ODOM, EE_LINK)[:3, 3]
        found = []
        for raw in list(self.objects_msgs):
            data = json.loads(raw.data)
            frame = data.get('frame_id') or CAMERA
            for obj in data.get('objects', []):
                xyz = obj.get('xyz')
                if not xyz or obj['class_name'] in ('dining table', 'person'):
                    continue
                p = self.to_frame(ODOM, frame, [xyz['x'], xyz['y'], xyz['z']])
                if np.linalg.norm(p - hand) < 0.2:
                    continue
                if all(np.linalg.norm(p - q) > 0.06 for q in found):
                    found.append(p)
        return found

    def free_spot(self, table, obstacles, drive):
        """Lugar livre na mesa, perto da frente do braco (em odom)."""
        n, t = table.normal, table.along
        margin = 0.08
        x, y, _ = self.pose2d()
        base_s = float((np.array([x, y]) - table.edge_mid) @ t)
        # onde o objeto fica quando o robo esta de frente: TARGET_Y ao lado
        s0 = base_s + TARGET_Y
        # do mais perto para o mais longe, ate as pontas da mesa (com a base
        # andando, qualquer ponto serve; so ate 30 cm, a estante com 4
        # objetos deixados ficou "sem lugar" com o outro lado livre)
        steps = int((table.s_max - table.s_min) / PLACE_STEP) + 1
        candidates = [s0 + k * PLACE_STEP for k in [0] + [j * sign for j in range(1, steps + 1) for sign in (-1, 1)]]
        for s in candidates:
            if not table.s_min + margin <= s <= table.s_max - margin:
                continue
            xy = table.edge_mid + PLACE_INSIDE * n + s * t
            spot = np.array([xy[0], xy[1], table.height])
            if any(np.linalg.norm(spot[:2] - q[:2]) < PLACE_FREE_RADIUS for q in obstacles):
                continue
            if not drive:
                b = self.to_frame(BASE, ODOM, spot)
                if b[0] > MAX_REACH_X or not -0.35 <= b[1] <= 0.05:
                    continue
            self.log(f'lugar livre em odom {np.round(spot, 2)}')
            return spot
        raise ManipulationError('no_free_space', 'Nao achei lugar livre na mesa ao alcance do braco')

    def check_holding(self):
        """Confere se o objeto continua na garra (dedos nao fecharam ate o fim).

        No Gazebo, uma garrafa escapou no caminho e o robo "deixou" a garra
        vazia, contando como entregue. Na garra real (drop_check vision/none) os dedos
        ficam em "fechada" mesmo segurando uma garrafa macia: nao da para conferir aqui.
        """
        if self.drop_check != 'fingers':
            return
        if self.fingers and min(self.fingers[0]) > -0.05:
            name, self.holding = self.holding, ''
            raise ManipulationError('object_dropped', f'{name} caiu da garra no caminho')

    def release_on_table(self, spot, table, info, obstacles=()):
        """Apoia o objeto em `spot` (odom) e solta.

        A garra vai de onde o braco esta (postura de transporte) direto para
        PLACE_DIRECT_LIFT acima do lugar e desce so isso. Saindo da posicao de
        viagem (ombro para o lado, 2026-11-20), vai em linha reta, sem girar a
        garra: o objeto fica em pe e nao desce no meio do caminho (o MoveIt nao
        conhece o objeto na garra). Se a linha nao der, pelo planejador; se o
        MoveIt nao achar esse caminho, chega pela frente do lugar (RETREAT
        antes, na mesma altura) e avanca em linha reta.
        Depois de soltar e recuar, levanta o ombro para o lado (LATERAL), com
        o objeto apoiado na cena do MoveIt, em vez de ir para a READY; o
        finish desce dali para a home (pedido do Joao, 2026-11-20: a volta e a
        pega ao contrario). obstacles: os outros objetos da mesa (odom).
        """
        self.check_holding()
        yaw = wrap(table.yaw - self.base_yaw())
        ee, lift, p, n = self.place_pose(self.to_frame(BASE, ODOM, spot), table, info, yaw)
        lift = min(lift, PLACE_DIRECT_LIFT)
        above = ee + [0.0, 0.0, lift]
        orientations = upright(gripper_orientations(yaw, info['tilt']), info.get('up'))
        self.stage('placing', 'indo direto para cima do lugar...')
        there = False  # garra ja em cima do lugar
        if self.arm_at(CARRY):
            there = self.move_line(above - self.lookup(BASE, EE_LINK)[:3, 3], min_fraction=0.9)
            if not there:
                self.get_logger().warn('Nao deu em linha reta da posicao de viagem; pelo planejador')
        there = there or any(self.move_pose(above, q) for q in orientations)
        if not there:
            self.get_logger().warn('Nao achei caminho direto ate o lugar; chegando pela frente dele')
            self.stage('placing', 'indo para a frente do lugar...')
            if not any(self.move_pose(above - RETREAT * n, q) for q in orientations):
                raise ManipulationError('planning_failed', 'Nao achei caminho ate o lugar de apoiar')
            self.stage('placing', 'avancando...')
            # de onde a garra esta ate em cima do lugar (a linha tambem corrige
            # o erro de parada da base)
            if not self.move_line(above - self.lookup(BASE, EE_LINK)[:3, 3]):
                raise ManipulationError('planning_failed', 'Nao consegui avancar sobre a mesa')
        self.stage('placing', 'descendo...')
        if not self.move_line([0.0, 0.0, -lift], min_fraction=0.8):
            # Numa prateleira a descida e curta (2-3 cm): o MoveIt recusou, mas
            # a garrafa ja estava apoiada no tampo (conferido no Gazebo).
            # Faltando ate MAX_DROP, solta assim mesmo.
            if lift + PLACE_CLEARANCE > MAX_DROP:
                raise ManipulationError('planning_failed', 'Nao consegui descer ate a mesa')
            self.get_logger().warn(f'Nao desci os ultimos {lift * 100:.0f} cm: soltando assim mesmo')
        self.stage('releasing', 'abrindo a garra...')
        before = list(self.fingers[0])
        self.open_gripper()
        # so recua com os dedos abertos: na estante, recuando com eles ainda
        # encostados, a garra arrastou a garrafa para fora e ela caiu no chao
        start = time.time()
        while (time.time() - start < 6.0
               and max(now - was for now, was in zip(self.fingers[0], before)) > -RELEASE_OPEN):
            self.sleep(0.1)
        self.log(f'dedos em {self.fingers[0][0]:+.2f} e {self.fingers[0][1]:+.2f} rad (antes '
                 f'{before[0]:+.2f} e {before[1]:+.2f})')
        self.stage('releasing', 'recuando...')
        if not self.move_line(-(PRE_GRASP_BACK + 0.02) * p, min_fraction=0.5):
            self.get_logger().warn('Recuo parcial')
        # tira a garra de cima da mesa (o finish recua e recolhe o braco)
        self.stage('moving', 'tirando a garra de cima da mesa...')
        # como a pega ao contrario: sobe STRETCH_UP em linha reta (onde a
        # garra estava na pega, antes de descer ate a pre-pega) e dali vai
        # para o ombro para o lado, pelo caminho que o braco fez na pega. O
        # objeto apoiado entra na cena do MoveIt. Sem subir antes, o
        # planejador sorteava um caminho por cima da garrafa (fake_arm).
        self.set_scene(table, list(obstacles) + [self.placed_obstacle(table, spot)])
        if not self.move_line([0.0, 0.0, STRETCH_UP], min_fraction=0.5):
            self.get_logger().warn('Nao consegui subir a garra antes de ir para o lado')
        if self.move_joints(LATERAL):
            return
        self.get_logger().warn('Nao consegui levantar o ombro para o lado; indo para a READY')
        if not self.move_joints(READY):
            self.get_logger().warn('Nao consegui ir para a postura pronta')

    @staticmethod
    def placed_obstacle(table, spot):
        """Objeto recem-apoiado em `spot` (odom), como obstaculo do set_scene
        (que poe o cilindro 4,5 cm atras do ponto: a visao da a frente do objeto)."""
        return np.array([spot[0], spot[1], table.height + 0.05]) - 0.045 * np.append(table.normal, 0.0)

    # ---------- fim da tarefa ----------
    def finish(self, drive, table=None, placed=None):
        """Volta para a posicao inicial, como o robo comeca: braco recolhido e
        garra vazia fechada sem apertar.

        O braco primeiro recolhe perto do corpo (FOLD) e so depois desce. Com
        a mesa (table, em odom) perto, o robo recua antes. Sem poder recuar, o
        braco recolhe e desce com a mesa e o objeto recem-apoiado (placed, em
        odom) na cena do MoveIt, se a borda estiver a FOLD_CLEARANCE ou mais;
        mais perto que isso, fica na postura de transporte. Devolve "" ou um
        aviso para juntar ao resultado.

        Com o braco ja com o ombro para o lado (LATERAL, depois de apoiar,
        2026-11-20), desce dali direto para a home, como a pega ao contrario:
        o braco subiu por esse caminho na pega, com a base no mesmo lugar. Vale
        tambem com a mesa a menos de FOLD_CLEARANCE; o MoveIt confere o tampo e
        o objeto apoiado. Se nao achar caminho, fica na postura de transporte.
        """
        near = False  # mesa perto e base parada
        side = self.arm_at(LATERAL)
        if table is not None:
            try:
                self.clear_table(drive, table)
            except ManipulationError as exc:
                if exc.code != 'table_too_close':
                    raise
                near = True
            if near and not side and self.edge_distance(table) < FOLD_CLEARANCE:
                return self.stay_in_carry(f'borda da mesa a menos de {FOLD_CLEARANCE:.2f} m da base')
        if near:
            # a garra fica bem atras do objeto apoiado; o MoveIt confere assim mesmo
            self.set_scene(table, [] if placed is None else [self.placed_obstacle(table, placed)])
        else:
            self.clear_scene()
        if side:
            self.stage('moving', 'voltando para a posicao inicial (ombro para o lado)...')
            home = self.move_home()
            self.clear_scene()
            if not home:
                if near:
                    return self.stay_in_carry('nao achei caminho do ombro para o lado ate a home')
                self.get_logger().warn('Nao consegui recolher o braco')
                return ' (nao consegui recolher o braco)'
            self.stage('moving', 'fechando a garra...')
            self.rest_gripper()
            return ''
        if not self.arm_at([0.0] * 7):
            self.stage('moving', 'recolhendo o braco...')
            if not self.move_joints(FOLD):
                self.get_logger().warn('Nao consegui recolher o braco perto do corpo')
                if near:
                    return self.stay_in_carry('nao consegui recolher o braco perto do corpo')
        self.stage('moving', 'voltando para a posicao inicial...')
        home = self.move_home()
        self.clear_scene()
        if not home:
            self.get_logger().warn('Nao consegui recolher o braco')
            return ' (nao consegui recolher o braco)'
        self.stage('moving', 'fechando a garra...')
        self.rest_gripper()
        return ''

    def stay_in_carry(self, why):
        """Fim da tarefa sem descer o braco: postura de transporte (finish)."""
        self.get_logger().warn(f'Mesa perto e a base nao pode recuar ({why}): o braco fica na postura de transporte')
        self.stage('moving', 'postura de transporte...')
        # com o ombro para o lado (LATERAL) a garra ja esta fora da mesa: vai direto
        self.move_carry(via_ready=not self.arm_at(LATERAL))
        self.rest_gripper()
        return ' (mesa perto e a base nao pode recuar: braco na postura de transporte)'

    # ---------- seguranca ----------
    def clear_table(self, drive, table=None):
        """Recua para o braco se mexer sem bater na mesa.

        Com a mesa ja conhecida (em odom), mede a distancia pela odometria (a
        camera pode estar tapada pelo braco); sem ela, pela camera.
        """
        if table is None:
            return self.keep_clear_of_table(drive)
        distance = self.edge_distance(table)
        self.log(f'borda da mesa a {distance:.2f} m da base')
        if distance >= ARM_CLEARANCE:
            return
        if not drive:
            raise ManipulationError(
                'table_too_close',
                'Mesa perto demais: o braco bateria nela (deixe a base recuar com allow_base_motion)')
        self.stage('approaching', 'afastando da mesa para o braco nao bater...')
        self.back_up(ARM_CLEARANCE - distance + 0.05)

    def keep_clear_of_table(self, drive):
        """Recua se houver uma mesa perto demais para o braco se mexer."""
        for _ in range(3):
            try:
                _, xy = self.table_top()
            except ManipulationError as exc:
                if exc.code != 'table_not_found':
                    raise  # sem camera nao da para saber se o braco bate
                return  # nada na frente
            # ponto do tampo mais perto, na frente do robo (nao depende do
            # angulo da borda, que sai errado com o braco tapando a camera)
            ahead = xy[np.abs(xy[:, 1]) < 0.5, 0]
            if len(ahead) < 50:
                return
            near, far = (float(v) for v in np.percentile(ahead, [2, 98]))
            if far - near < TABLE_MIN_DEPTH:
                return  # nao e mesa (parede, pessoa)
            distance = near
            self.log(f'tampo da mesa a {distance:.2f} m da base')
            if distance >= ARM_CLEARANCE:
                return
            if not drive:
                raise ManipulationError(
                    'table_too_close',
                    'Mesa perto demais: o braco bateria nela (deixe a base recuar com allow_base_motion)')
            # perto demais a borda de verdade fica escondida: recua o passo inteiro
            step = TABLE_BACK_UP if distance < TABLE_BLIND else ARM_CLEARANCE - distance + 0.05
            self.stage('approaching', 'afastando da mesa para o braco nao bater...')
            self.back_up(step)
        raise ManipulationError('table_too_close', 'Nao consegui me afastar da mesa')


def main():
    rclpy.init()
    node = ManipulationServer()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.stop()
        executor.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
