from glob import glob

from setuptools import find_packages, setup

package_name = 'rosie_interaction'

setup(
    name=package_name,
    version='0.0.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='salomao',
    maintainer_email='salomaonata@gmail.com',
    description='TODO: Package description',
    license='TODO: License declaration',
    extras_require={
        'test': [
            'pytest',
        ],
    },
    entry_points={
        'console_scripts': [
            'tts_node = rosie_interaction.tts_node:main',
            'interaction_node = rosie_interaction.interaction_node:main',
            'stt_node = rosie_interaction.stt_node:main',
            'procedure_request = rosie_interaction.procedure_request:main',
        ],
    },
)
