from glob import glob

from setuptools import find_packages, setup

package_name = 'rosie_arm_bridge'

setup(
    name=package_name,
    version='0.1.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='ROSie Team',
    maintainer_email='user@example.com',
    description="Serial bridge between ROS 2 (MoveIt) and the Arduino of ROSIE's real right arm",
    license='Proprietary',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'arm_bridge = rosie_arm_bridge.arm_bridge_node:main',
            'arm_jog = rosie_arm_bridge.arm_jog:main',
            'fake_arm = rosie_arm_bridge.fake_arm:main',
            'arm_sequence = rosie_arm_bridge.arm_sequence:main',
        ],
    },
)
