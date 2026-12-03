"""Continuous restaurant test: perception + simulated orders + return to start."""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, EmitEvent, IncludeLaunchDescription, RegisterEventHandler
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    declarations = [DeclareLaunchArgument(name, default_value=value, description=description)
        for name, value, description in (
            ('model', PathJoinSubstitution([
                FindPackageShare('rosie_perception'), 'models', 'yolo26s.pt']),
             'Modelo de detecção de objetos/pessoas.'),
            ('camera', 'true', 'Iniciar o driver da câmera.'),
            ('publish_image', 'true', 'Publicar imagem anotada com pose.'),
            ('enable_face', 'true', 'Reconhecimento facial opcional; gesto não exige nome.'),
            ('pose_max_hz', '5.0', 'Frequência máxima da pose.'),
            ('data_dir', '', 'Vazio usa data dentro do pacote.'),
            ('log_enabled', 'true', 'Gravar localmente pessoas confirmadas e imagens de pedidos.'),
            ('log_interval_seconds', '1.0', 'Legado/ignorado: objetos somente uma vez por track.'),
            ('evidence_enabled', 'true', 'Enviar automaticamente os JPEGs salvos para Interaction.'),
            ('evidence_receiver', '/rosie/interaction/submit_evidence', 'Service receptor da Interaction.'),
            ('door', 'false', 'Disponibilizar observação de abertura por profundidade.'),
            ('order_seconds', '5.0', 'Pausa para simular a anotação de cada pedido.'),
            ('startup_timeout', '60.0', 'Prazo para aguardar actions e localização inicial.'),
            ('approach_timeout', '120.0', 'Prazo por tentativa de aproximação.'),
            ('return_timeout', '120.0', 'Prazo para retornar à posição inicial.'),
            ('distance', '1.0', 'Afastamento usado para calcular o destino; chegada é confirmada pelo Nav2.'),
        )]
    perception = IncludeLaunchDescription(PythonLaunchDescriptionSource(PathJoinSubstitution([
        FindPackageShare('rosie_perception'), 'launch', 'perception.launch.py'])),
        launch_arguments={
            **{name: LaunchConfiguration(name) for name in
               ('model', 'camera', 'publish_image', 'enable_face', 'pose_max_hz',
                'data_dir', 'log_enabled', 'log_interval_seconds', 'evidence_enabled', 'evidence_receiver', 'door')},
            'enable_pose': 'true', 'navigation': 'true',
            # Only restaurant_test sends goals; avoid two independent gesture owners.
            'follow_raised_hand': 'false', 'approach_raised_hand': 'false',
        }.items())
    runner = Node(package='rosie_perception', executable='restaurant_test',
        name='restaurant_test', output='screen',
        arguments=['--clients', '0', '--order-seconds', LaunchConfiguration('order_seconds'),
                   '--startup-timeout', LaunchConfiguration('startup_timeout'),
                   '--approach-timeout', LaunchConfiguration('approach_timeout'),
                   '--return-timeout', LaunchConfiguration('return_timeout'),
                   '--distance', LaunchConfiguration('distance')],
        # Leave time for cancellation acknowledgement before escalating shutdown.
        sigterm_timeout='35', sigkill_timeout='5')
    stop_when_runner_exits = RegisterEventHandler(OnProcessExit(target_action=runner,
        on_exit=[EmitEvent(event=Shutdown(reason='Ciclo de restaurante encerrado.'))]))
    return LaunchDescription([*declarations, perception, stop_when_runner_exits, runner])
