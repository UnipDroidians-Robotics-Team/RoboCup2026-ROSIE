from launch import LaunchDescription
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory
import os

from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PythonExpression

def generate_launch_description():
    rosie_launch_dir = get_package_share_directory('launch_rosie')
    rosie_description_dir = get_package_share_directory('rosie_description')
    
    params_file_arg = DeclareLaunchArgument(
    	'params_file',
    	default_value = os.path.join(
    	    rosie_launch_dir,
    	    'params',
    	    'map_params.yaml'
    	)
    )
    
    params_file = LaunchConfiguration('params_file')
    
    arduino_bridge = Node(
        package='arduino_bridge',
        executable='arduino_bridge_node',
        name='arduino_bridge_node',
        output='screen'
    )

    safety_governor = Node(
        package='safety_governor',
        executable='safety_governor',
        name='safety_governor',
        output='screen',
        parameters=[os.path.join(rosie_launch_dir, 'params', 'safety_params.yaml'), {
            'cmd_in_topic': PythonExpression([
                "'/cmd_vel_depth_safe' if '", LaunchConfiguration('use_depth_guard'),
                "'.lower() == 'true' else '/cmd_vel'"])}]
    )
    
    lidar_node = Node(
    	package='sllidar_ros2',
    	executable='sllidar_node',
    	name='sllidar_node',
    	output='screen',
        parameters=[{
            'channel_type': 'serial',
            'serial_port': '/dev/serial/by-id/usb-Silicon_Labs_CP2102N_USB_to_UART_Bridge_Controller_825f97f4385aee118b608ddc8ffcc75d-if00-port0',
            'serial_baudrate': 460800,
            'frame_id': 'laser_frame',
            'inverted': False,
            'angle_compensate': True,
            'scan_mode': 'DenseBoost'
        }]
    )
    
    filter_launch = IncludeLaunchDescription(
    	PythonLaunchDescriptionSource(
    	    os.path.join(
    	        rosie_launch_dir,
    	        'launch',
    	        'filter.launch.py'
    	    )
    	)
    )
    
    description_launch = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(
                rosie_description_dir,
                'launch',
                'description.launch.py'
            )
        )
    )

    return LaunchDescription([
        DeclareLaunchArgument('use_depth_guard', default_value='false',
                              description='Require depth_memory velocity output before safety_governor.'),
    	params_file_arg,
    	description_launch,
        arduino_bridge,
        safety_governor,
        lidar_node,
        filter_launch
    ])
