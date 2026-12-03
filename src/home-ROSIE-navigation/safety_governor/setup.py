from setuptools import find_packages, setup

package_name = 'safety_governor'

setup(
    name=package_name,
    version='0.0.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='emily',
    maintainer_email='emily.costa@maua.br',
    description='ROS 2 safety layer for ROSIE motion command filtering and obstacle-aware velocity limiting',
    license='MIT',
    extras_require={
        'test': [
            'pytest',
        ],
    },
    entry_points={
        'console_scripts': [
            'safety_governor = safety_governor.safety_governor:main',
        ],
    },
)
