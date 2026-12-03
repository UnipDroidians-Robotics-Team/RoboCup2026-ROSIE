from setuptools import setup

package_name = 'rosie_map_manager'

setup(
    name=package_name,
    version='0.1.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools', 'PyYAML'],
    zip_safe=True,
    maintainer='TODO',
    maintainer_email='TODO@example.com',
    description='Semantic map manager for Rosie',
    license='MIT',
    entry_points={
        'console_scripts': [
            'map_manager = rosie_map_manager.map_manager_node:main',
            'import_legacy_maps = rosie_map_manager.import_legacy_maps:main',
            'semantic_navigator = rosie_map_manager.navigator_node:main',
        ],
    },
)
