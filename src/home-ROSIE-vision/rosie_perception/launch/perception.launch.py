from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution, PythonExpression
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    camera = LaunchConfiguration('camera')
    publish_image = LaunchConfiguration('publish_image')
    enable_face = LaunchConfiguration('enable_face')
    model = LaunchConfiguration('model')
    follow_raised_hand = LaunchConfiguration('follow_raised_hand')
    approach_raised_hand = LaunchConfiguration('approach_raised_hand')
    hand_mode = PythonExpression([
        "'", follow_raised_hand, "'.lower() in ('true', '1') or '",
        approach_raised_hand, "'.lower() in ('true', '1')"])
    pose_enabled = PythonExpression([
        "'", LaunchConfiguration('enable_pose'), "'.lower() in ('true', '1') or ", hand_mode])

    return LaunchDescription([
        DeclareLaunchArgument('camera', default_value='true'),
        DeclareLaunchArgument('follow_raised_hand', default_value='false',
                              description='Selecionar por mão levantada e seguir pelo ID, sem rosto.'),
        DeclareLaunchArgument('approach_raised_hand', default_value='false',
                              description='Restaurante: iniciar UMA action de aproximação e parar ao chegar.'),
        DeclareLaunchArgument('navigation', default_value=hand_mode,
                              description='Nav2 ativo por padrão no modo mão levantada.'),
        DeclareLaunchArgument('depth_navigation', default_value='true',
                              description='Publish compact depth points for Nav2 on the NUC.'),
        # TensorRT (build_yolo_tensorrt.sh). Para voltar ao PyTorch: model:=<share>/models/yolo26l.pt
        DeclareLaunchArgument('model', default_value=PathJoinSubstitution([
            FindPackageShare('rosie_perception'), 'models', 'yolo26l.engine'])),
        # best.pt desativado por padrão (detecta "monster" com erros). Para usar:
        # custom_model:=<share>/rosie_perception/models/best.pt
        DeclareLaunchArgument('custom_model', default_value='',
                              description='Modelo adicional; string vazia desativa.'),
        DeclareLaunchArgument('tracker', default_value=PathJoinSubstitution([
            FindPackageShare('rosie_perception'), 'config', 'botsort_rosie.yaml']),
            description='YAML do rastreador; BoT-SORT com ReID por padrão.'),
        DeclareLaunchArgument('publish_image', default_value='false'),
        DeclareLaunchArgument('data_dir', default_value='', description='Vazio usa data dentro do pacote.'),
        DeclareLaunchArgument('log_enabled', default_value='true'),
        DeclareLaunchArgument('log_interval_seconds', default_value='1.0',
                              description='Legado/ignorado: objetos somente uma vez por track; pessoas por confirmação facial.'),
        DeclareLaunchArgument('evidence_enabled', default_value='true'),
        DeclareLaunchArgument('evidence_receiver', default_value='/rosie/interaction/submit_evidence'),
        DeclareLaunchArgument('door', default_value='false', description='Observar abertura pela profundidade.'),
        DeclareLaunchArgument('enable_pose', default_value='false',
                              description='Adicionar pose COCO ao ID das pessoas.'),
        DeclareLaunchArgument('pose_model', default_value=PathJoinSubstitution([
            FindPackageShare('rosie_perception'), 'models', 'yolo26n-pose.pt'])),
        DeclareLaunchArgument('pose_max_hz', default_value='5.0'),
        DeclareLaunchArgument(
            'color_profile',
            default_value='1280x720x15',
            description='RealSense color profile WxHxFPS.',
        ),

        DeclareLaunchArgument(
            'enable_face',
            default_value='true',
            description='Face-only identity. If false, people are tracked but never named.',
        ),

        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(
                PathJoinSubstitution([
                    FindPackageShare('realsense2_camera'),
                    'launch',
                    'rs_launch.py'
                ])
            ),
            # Color at 1280x720 so distant faces keep enough pixels for recognition;
            # depth stays 640x480. Override with color_profile:=640x480x15.
            launch_arguments={
                'align_depth.enable': 'true',
                'rgb_camera.color_profile': LaunchConfiguration('color_profile'),
                'depth_module.depth_profile': '640x480x15',
            }.items(),
            condition=IfCondition(camera),
        ),

        Node(
            package='rosie_perception', executable='door_node', name='door_observer', output='screen',
            condition=IfCondition(LaunchConfiguration('door')),
            parameters=[PathJoinSubstitution([FindPackageShare('rosie_perception'), 'config', 'door.yaml'])],
        ),
        Node(
            package='rosie_perception', executable='depth_obstacles_node',
            name='depth_obstacles', output='screen',
            condition=IfCondition(LaunchConfiguration('depth_navigation')),
            parameters=[PathJoinSubstitution([
                FindPackageShare('rosie_perception'), 'config', 'depth_navigation.yaml'])],
        ),
        Node(
            package='rosie_perception', executable='follow_person_node',
            name='follow_person', output='screen',
            parameters=[PathJoinSubstitution([
                FindPackageShare('rosie_perception'), 'config', 'follow_person.yaml']),
                {'navigation_enabled': ParameterValue(LaunchConfiguration('navigation'), value_type=bool),
                 'follow_raised_hand': ParameterValue(follow_raised_hand, value_type=bool),
                 'approach_raised_hand': ParameterValue(approach_raised_hand, value_type=bool),
                 'pose_available': ParameterValue(pose_enabled, value_type=bool),
                 # Gesture preview with navigation:=false must not rotate the robot either.
                 'centering_enabled': ParameterValue(PythonExpression(['not (', hand_mode, ')']),
                                                    value_type=bool)}],
        ),
        Node(
            package='rosie_perception',
            executable='rosie_perception_node',
            name='rosie_perception',
            output='screen',
            parameters=[
                PathJoinSubstitution([
                    FindPackageShare('rosie_perception'),
                    'config',
                    'perception.yaml'
                ]),
                {
                    'model': ParameterValue(model, value_type=str),
                    'custom_model': ParameterValue(LaunchConfiguration('custom_model'), value_type=str),
                    'publish_image': ParameterValue(publish_image, value_type=bool),
                    'data_dir': ParameterValue(LaunchConfiguration('data_dir'), value_type=str),
                    'log_enabled': ParameterValue(LaunchConfiguration('log_enabled'), value_type=bool),
                    'log_interval_seconds': ParameterValue(LaunchConfiguration('log_interval_seconds'), value_type=float),
                    'evidence_enabled': ParameterValue(LaunchConfiguration('evidence_enabled'), value_type=bool),
                    'evidence_receiver': ParameterValue(LaunchConfiguration('evidence_receiver'), value_type=str),
                    'enable_face': ParameterValue(enable_face, value_type=bool),
                    'enable_pose': ParameterValue(pose_enabled, value_type=bool),
                    'pose_model': ParameterValue(LaunchConfiguration('pose_model'), value_type=str),
                    'pose_max_hz': ParameterValue(LaunchConfiguration('pose_max_hz'), value_type=float),
                    'tracker': ParameterValue(LaunchConfiguration('tracker'), value_type=str),
                }
            ]
        )
    ])
