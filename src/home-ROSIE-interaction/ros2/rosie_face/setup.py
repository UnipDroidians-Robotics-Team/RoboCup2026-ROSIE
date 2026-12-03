from setuptools import find_packages, setup
from glob import glob
import os

package_name = 'rosie_face'

setup(
    name=package_name,
    version='0.1.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml', 'README.md']),
        (os.path.join('share', package_name, 'launch'), glob('launch/*.launch.py')),
        (os.path.join('share', package_name, 'config'), glob('config/*.yaml')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='UDH1 Team',
    maintainer_email='maintainer@example.com',
    description='Pygame face displaying gaze supplied by Rosie perception.',
    license='MIT',
    entry_points={
        'console_scripts': [
            'face_node = rosie_face.face_node:main',
        ],
    },
)
