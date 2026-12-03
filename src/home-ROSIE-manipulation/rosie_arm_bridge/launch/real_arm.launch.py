"""Braco direito real: ponte com o Arduino do braco + MoveIt (sem Gazebo).

  ros2 launch rosie_arm_bridge real_arm.launch.py                          # braco na serial do yaml
  ros2 launch rosie_arm_bridge real_arm.launch.py dry_run:=true rviz:=true # sem braco: so mostra os comandos
  ros2 launch rosie_arm_bridge real_arm.launch.py port:=/dev/pts/5         # com o fake_arm
  ros2 launch rosie_arm_bridge real_arm.launch.py config:=both_arms        # firmware dos dois bracos (os dois se mexem)
  ros2 launch rosie_arm_bridge real_arm.launch.py server:=true             # + manipulation_server (precisa da visao)
  ros2 launch rosie_arm_bridge real_arm.launch.py server:=true static_odom:=true \
      camera_xyz:="0.10 0 0.60" camera_rpy:="0 0.35 0"                     # braco na bancada, camera ao lado

Visao em outro computador (Wi-Fi): o manipulation_server le a nuvem leve em
cloud_topic (padrao /rosie/manipulation/depth/points, do
manipulation_depth.launch.py da visao). Os objetos chegam em /rosie/vision/objects.

real_geometry:=true (padrao): o modelo (rosie_full.urdf, medidas do OpenArm)
ganha as medidas do braco e da camera reais (REAL_GEOMETRY, abaixo), no TF e no
MoveIt. false = o modelo como esta no rosie_moveit_config (o do simulador).

camera_xyz/camera_rpy: onde a camera (camera_link) esta em relacao ao
base_link do robo, em metros e radianos; vazio = a das medidas reais (ou a do
rosie_full.urdf com real_geometry:=false).
static_odom:=true publica odom -> base_link fixo e um /odom parado, para quando a
base nao esta ligada (a manipulacao faz as contas em odom); com a base ligada,
deixe false. Pedidos com a base parada levam --no-drive.

Os limites do MoveIt (angulo e velocidade de cada junta) sao gerados do
config/right_arm.yaml: o MoveIt nao planeja nada que o motor nao faz.

robot_state_publisher:=true publica o TF do robo com os bracos
(rosie_full.urdf). No robo completo, o rosie.launch.py (launch_rosie) ainda
sobe o rosie_rviz.urdf, sem os bracos: juntar os dois fica para a integracao.
"""
import os
import tempfile

import xacro
import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, ExecuteProcess, GroupAction, IncludeLaunchDescription,
                            OpaqueFunction)
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

from rosie_arm_bridge import protocol


def real_joint_limits(cfg, urdf_xml):
    """joint_limits.yaml do MoveIt com os limites do braco real (arquivo temporario)."""
    moveit = get_package_share_directory('rosie_moveit_config')
    with open(os.path.join(moveit, 'config', 'joint_limits.yaml'), encoding='utf-8') as f:
        data = yaml.safe_load(f)
    for joint, (lo, hi, vel) in protocol.joint_limits(cfg, protocol.urdf_limits(urdf_xml)).items():
        entry = data['joint_limits'].setdefault(joint, {})
        entry['min_position'] = float(lo)
        entry['max_position'] = float(hi)
        entry['has_velocity_limits'] = True
        entry['max_velocity'] = float(min(entry.get('max_velocity', vel), vel))
    out = tempfile.NamedTemporaryFile(
        'w', prefix='rosie_real_joint_limits_', suffix='.yaml', delete=False)
    yaml.safe_dump(data, out)
    out.close()
    return out.name


def move_camera(urdf_xml, xyz, rpy):
    """URDF com a camera (junta base_to_camera_mount) em outro lugar."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(urdf_xml)
    for joint in root.iter('joint'):
        if joint.get('name') == 'base_to_camera_mount':
            origin = joint.find('origin')
            if xyz:
                origin.set('xyz', ' '.join(f'{float(v):g}' for v in xyz.split()))
            if rpy:
                origin.set('rpy', ' '.join(f'{float(v):g}' for v in rpy.split()))
            return ET.tostring(root, encoding='unicode')
    raise RuntimeError('rosie_full.urdf sem a junta base_to_camera_mount')


# Medidas do robo real feitas pelo Joao (trena, de centro de giro a centro de giro;
# anotadas em ~/Documentos/droidians/staging/medidas_braco_real.md). Remedidas em
# 2026-11-26, depois de o robo ser desmontado e montado (ficou ~10 cm mais alto).
# base_link no meio da base (400 mm de frente a tras: frente em x = +0,200) e no chao.
#  - ombro (J1/J2): 1050 mm do chao, 255 mm atras da frente (x = -0,055), braco
#    pendurado 160 mm a direita do meio da camera (y = -0,010 - 0,160 = -0,170).
#    No modelo, o braco pendurado fica 0,1225 m a direita da junta de montagem.
#    (2026-11-16: 950 mm, 265 mm, 180 mm.)
#  - braco J2 -> J4: 220 mm (igual ao modelo); antebraco J4 -> J6: 220 mm (modelo
#    216: 0,0955 + 0,1205); J6 e J7 no mesmo ponto (igual ao modelo).
#  - dedos (garra nova de 18/11, conferida em 26/11): eixo 70 mm abaixo do J7
#    (modelo 68) e 150 mm do eixo ate a ponta (a malha do modelo vai ate ~102 mm):
#    caixa de colisao no pedaco que falta, para o MoveIt nao bater a ponta dos dedos
#    na mesa. Os eixos dos dois dedos reais ficam a 10 mm um do outro (dedos curvos);
#    o modelo continua com 36 mm, porque a malha e a dos dedos retos do OpenArm e,
#    com 10 mm, os dedos do modelo se cruzariam ao fechar.
#  - camera: meio a 1145 mm do chao, 225 mm atras da frente, 2 graus para baixo;
#    10 mm a direita do meio do robo (medido em 16/11, a confirmar); o camera_link do
#    URDF fica no sensor IR esquerdo, 47,5 mm a esquerda do meio.
#    (2026-11-16: 1040 mm, 260 mm, reta.)
CHEST = (-0.10, 0.0, 0.25)          # base_to_openarm_chest (rosie_full.urdf)
REAL_GEOMETRY = {
    'openarm_right_base_link_mount_joint': (-0.055 - CHEST[0], -0.170 + 0.1225, 1.050 - CHEST[2]),
    'openarm_right_joint6': (0.0, 0.0, -(0.220 - 0.0955)),
    'openarm_right_finger_joint1': (-0.00143, 0.018, -0.070),
    'openarm_right_finger_joint2': (-0.00143, -0.018, -0.070),
    # Braco esquerdo (se mexe desde 2026-11-25): espelho do direito. Mesmo tamanho do
    # direito (confirmado pelo Joao em 2026-11-28): ombro na mesma altura e na mesma
    # distancia da frente, braco/antebraco 220/220, dedos 70/150. A CONFIRMAR com trena
    # so a posicao de lado: ombro esquerdo suposto 170 mm a esquerda do meio do robo.
    'openarm_left_base_link_mount_joint': (-0.055 - CHEST[0], 0.170 - 0.1225, 1.050 - CHEST[2]),
    'openarm_left_joint6': (0.0, 0.0, -(0.220 - 0.0955)),
    'openarm_left_finger_joint1': (-0.00143, -0.018, -0.070),
    'openarm_left_finger_joint2': (-0.00143, 0.018, -0.070),
}
REAL_CAMERA_XYZ = '-0.025 0.0375 1.145'
REAL_CAMERA_RPY = '0 0.0349 0'      # 2 graus para baixo (pitch + = frente para baixo)
FINGER_MESH_END = 0.102              # m abaixo do eixo do dedo onde a malha do modelo acaba
FINGER_REAL_END = 0.150
FINGER_REAL_TIP = 0.070 + FINGER_REAL_END   # da base da garra (J7) ate a ponta dos dedos


def real_geometry(urdf_xml):
    """URDF com as medidas do braco real (REAL_GEOMETRY) e os dedos compridos."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(urdf_xml)
    # so as juntas do robo (o bloco ros2_control repete os nomes, sem <origin>)
    joints = {j.get('name'): j for j in root.findall('joint')}
    for name, xyz in REAL_GEOMETRY.items():
        if name not in joints:
            raise RuntimeError(f'rosie_full.urdf sem a junta {name}')
        joints[name].find('origin').set('xyz', ' '.join(f'{v:.4f}' for v in xyz))
    links = {link.get('name'): link for link in root.findall('link')}
    extra = FINGER_REAL_END - FINGER_MESH_END
    for name, y in (('openarm_right_ee_link1', 0.0015), ('openarm_right_ee_link2', -0.0015),
                    ('openarm_left_ee_link1', -0.0015), ('openarm_left_ee_link2', 0.0015)):
        col = ET.SubElement(links[name], 'collision')
        ET.SubElement(col, 'origin', xyz=f'0 {y} {-(FINGER_MESH_END + extra / 2):.4f}', rpy='0 0 0')
        geo = ET.SubElement(col, 'geometry')
        ET.SubElement(geo, 'box', size=f'0.055 0.039 {extra:.4f}')
    return ET.tostring(root, encoding='unicode')


def launch_setup(context):
    def arg(name):
        return LaunchConfiguration(name).perform(context)

    config = arg('config') or 'right_arm'
    if os.sep not in config and not config.endswith('.yaml'):
        # so o nome (right_arm, both_arms): o yaml do pacote
        config = os.path.join(get_package_share_directory('rosie_arm_bridge'), 'config', config + '.yaml')
    cfg = protocol.load(config)
    urdf_path = os.path.join(get_package_share_directory('rosie_moveit_config'), 'urdf', 'rosie_full.urdf')
    urdf_xml = xacro.process_file(urdf_path).toxml()
    limits = real_joint_limits(cfg, urdf_xml)
    real = arg('real_geometry') == 'true'
    camera_xyz = arg('camera_xyz') or (REAL_CAMERA_XYZ if real else '')
    camera_rpy = arg('camera_rpy') or (REAL_CAMERA_RPY if real else '')
    if real:
        urdf_xml = real_geometry(urdf_xml)
    if camera_xyz or camera_rpy:
        urdf_xml = move_camera(urdf_xml, camera_xyz, camera_rpy)
    # o MoveIt le o modelo de um arquivo: o mesmo do TF
    model = ''
    if real:
        out = tempfile.NamedTemporaryFile('w', prefix='rosie_real_arm_', suffix='.urdf', delete=False)
        out.write(urdf_xml)
        out.close()
        model = out.name

    bridge = Node(
        package='rosie_arm_bridge',
        executable='arm_bridge',
        name='arm_bridge',
        output='screen',
        parameters=[{
            'config': config,
            'port': arg('port'),
            'dry_run': arg('dry_run') == 'true',
            'echo': arg('echo') == 'true',
            'urdf': urdf_path,
        }],
    )
    rsp = Node(
        package='robot_state_publisher',
        executable='robot_state_publisher',
        name='robot_state_publisher',
        output='log',
        parameters=[{'robot_description': urdf_xml, 'use_sim_time': False}],
        condition=IfCondition(arg('robot_state_publisher')),
    )
    # GroupAction: no Humble os launch_arguments do include vazam para fora
    move_group = GroupAction([IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(
            get_package_share_directory('rosie_moveit_config'), 'launch', 'move_group.launch.py')),
        launch_arguments={
            'use_sim_time': 'false',
            'rviz': arg('rviz'),
            'joint_limits': limits,
            'urdf': model,
        }.items(),
    )], condition=IfCondition(arg('moveit')))
    server = Node(
        package='rosie_moveit_config',
        executable='manipulation_server.py',
        name='manipulation_server',
        output='screen',
        parameters=[{'use_sim_time': False, 'cloud_topic': arg('cloud_topic'),
                     # garra real: objeto fundo na garra (pick_object.GRASP_SURFACE)
                     'grasp_surface': float(arg('grasp_surface') or 0.0),
                     'finger_tip': FINGER_REAL_TIP if real else 0.0,
                     # altura maxima da pega acima do tampo (pick_object.GRASP_HEIGHT)
                     'grasp_height': float(arg('grasp_height') or 0.0),
                     # antes de pegar a base nao anda de re (pick_object.REVERSE_BEFORE_PICK)
                     'reverse_before_pick': arg('reverse_before_pick') == 'true',
                     # garra real: os dedos chegam em "fechada" mesmo segurando uma garrafa
                     # macia; quem diz se o objeto ficou na mesa e a visao (pick_object.dropped)
                     'drop_check': arg('drop_check')}],
        condition=IfCondition(arg('server')),
    )
    odom = Node(
        package='tf2_ros',
        executable='static_transform_publisher',
        name='static_odom',
        output='log',
        arguments=['--frame-id', 'odom', '--child-frame-id', 'base_link'],
        condition=IfCondition(arg('static_odom')),
    )
    # /odom parado: o manipulation_server le a pose da base por este topico (pose2d). So com o
    # TF fixo, ele ficava esperando para sempre depois de "pego!" e o pedido nunca terminava
    # (braco real, 2026-11-16)
    odom_topic = ExecuteProcess(
        cmd=['ros2', 'topic', 'pub', '-r', '10', '-p', '0', '/odom', 'nav_msgs/msg/Odometry',
             '{header: {frame_id: odom}, child_frame_id: base_link, pose: {pose: {orientation: {w: 1.0}}}}'],
        name='static_odom_topic',
        output='log',
        condition=IfCondition(arg('static_odom')),
    )
    return [bridge, rsp, move_group, server, odom, odom_topic]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('config', default_value='',
                              description='yaml do braco: caminho ou nome no pacote (vazio = right_arm; '
                                          'both_arms = firmware dos dois bracos, os dois se mexem)'),
        DeclareLaunchArgument('port', default_value='',
                              description='serial do Arduino do braco (vazio = a do yaml)'),
        DeclareLaunchArgument('dry_run', default_value='false',
                              description='true = nao abre a serial, so mostra os comandos'),
        DeclareLaunchArgument('echo', default_value='false',
                              description='true = mostra no log cada linha mandada ao Arduino'),
        DeclareLaunchArgument('moveit', default_value='true', description='Sobe o move_group'),
        DeclareLaunchArgument('rviz', default_value='false',
                              description='Abre o RViz com o painel MotionPlanning'),
        DeclareLaunchArgument('robot_state_publisher', default_value='true',
                              description='Publica o TF do robo com os bracos (rosie_full.urdf)'),
        DeclareLaunchArgument('server', default_value='false',
                              description='Sobe o manipulation_server (pick/place; precisa da visao)'),
        DeclareLaunchArgument('cloud_topic', default_value='/rosie/manipulation/depth/points',
                              description='Nuvem de pontos da camera para o manipulation_server'),
        DeclareLaunchArgument('real_geometry', default_value='true',
                              description='true = medidas do braco e da camera reais (2026-11-16); '
                                          'false = o modelo do simulador'),
        DeclareLaunchArgument('grasp_surface', default_value='0.05',
                              description='metros da base da garra (centro do motor laranja) ate o lado '
                                          'do objeto quando ele esta fundo na garra; 0 = garra do simulador. '
                                          '0.05 pegou a garrafa no braco real (2026-11-16)'),
        DeclareLaunchArgument('grasp_height', default_value='0.05',
                              description='altura maxima da pega (meio da garra) acima do tampo, em metros; '
                                          '0 = regra do simulador (70% da altura do centro do objeto: a '
                                          'garrafa de 19 cm era pega a 10 cm, alto demais, 2026-11-18)'),
        DeclareLaunchArgument('reverse_before_pick', default_value='false',
                              description='true = antes de pegar a base pode recuar para ver o objeto ou '
                                          'para ter espaco de girar (o do simulador); false = so anda para '
                                          'a frente ate pegar (pedido do Joao, 2026-11-18)'),
        DeclareLaunchArgument('drop_check', default_value='vision',
                              description='como saber se o objeto escapou da garra: vision (a visao ainda '
                                          've o objeto na mesa), fingers (dedos fechados, so no simulador) '
                                          'ou none'),
        DeclareLaunchArgument('camera_xyz', default_value='',
                              description='"x y z" da camera em base_link (vazio = a medida real)'),
        DeclareLaunchArgument('camera_rpy', default_value='',
                              description='"roll pitch yaw" da camera em rad (vazio = a medida real)'),
        DeclareLaunchArgument('static_odom', default_value='false',
                              description='true = odom -> base_link fixo (base desligada)'),
        OpaqueFunction(function=launch_setup),
    ])
