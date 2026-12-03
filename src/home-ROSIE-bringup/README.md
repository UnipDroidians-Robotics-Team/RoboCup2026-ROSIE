# ROSIE Bringup

## Description

Startup and integration for the ROSIE base, SLAM, Nav2 and obstacle processing. The ROS package is `launch_rosie`; it combines Python launch files and C++ costmap/depth components.

Code review baseline: commit `8dad0455e1a6` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

## Status

* [ ] Planning
* [x] In development
* [ ] Testing
* [ ] Completed
* [ ] Archived

Active development repository; the competition snapshot is identified by `robocup2026-final`.

## Related project

* [ ] Line-following robot
* [ ] Sumo robot
* [x] Social robot
* [ ] GitHub organization
* [ ] Other

ROSIE — UnipDroidians Robotics Team service robot.

## Technologies used

ROS 2 Humble, Python, C++, Nav2, SLAM Toolbox and RViz.

## Repository structure

```text
launch_rosie/
├── launch/          # integrated startup and diagnostic launches
├── params/          # Nav2, SLAM, sensors, depth and governor configuration
├── behaviors/       # Nav2 behavior trees without automatic backup
├── launch_rosie/    # Python localization and ground-filter helpers
├── src/             # C++ costmap layers and depth memory
├── rviz/
└── test/
```

## Build dependencies

Internal dependencies include `arduino_bridge`, `safety_governor`, `rosie_description`, `rosie_map_interfaces` and `rosie_map_manager`. External requirements include ROS 2 Humble, Nav2, SLAM Toolbox, `laser_filters`, SLAMTEC's `sllidar_ros2` and `spatio_temporal_voxel_layer` (STVL).

The manifest still declares the obsolete `rosie_interfaces` name, absent from this checkout set. Resolve that manifest issue separately if dependency installation reports it. The source build uses `rosie_map_interfaces`; do not invent a replacement package with the old name.

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
colcon build --base-paths src --packages-up-to launch_rosie --symlink-install
source install/setup.bash
```

## Available launches

| Launch | Starts |
| --- | --- |
| `rosie.launch.py` | Base serial bridge, governor, LiDAR/filter and fixed robot description |
| `mapping.launch.py` | Base, SLAM Toolbox and map manager |
| `navigation.launch.py` | Base, saved-map localization, Nav2, map manager and named-location navigator |
| `mapping_navigation.launch.py` | Base, online SLAM and Nav2 |
| `filter.launch.py` | LiDAR filter |
| `ground_filter.launch.py` | Depth ground-filter diagnostics or navigation output |
| `semantic_objects.launch.py` | References `object_memory` and `object_navigator`; these executables are absent from the local Navigation source |

Choose one integrated base launch; do not start multiple copies on the same serial devices/topics. Camera/perception startup belongs to `rosie_perception`. Historical `gazebo.launch.py`, `gazebo_manipulation.launch.py`, `teleop_system.launch.py` and `yolo_realsense.launch.py` files are not included here.

## Important defaults

| Setting | Default in the source |
| --- | --- |
| Saved-map navigation `use_depth` | `false` |
| Mapping with navigation `use_depth` | `true` |
| Base-only `use_depth_guard` | `false` |
| Navigation `use_semantic_objects` | `true`, but requires missing executables |
| Saved-map `auto_localization` | `true`; can request a full localization spin |
| Saved-map `map_name` | `PrimeiroTeste` |
| `maps_root` | `~/rosie_maps_data` |

For the current local module set, disable semantic-object startup. Example saved-map navigation, also disabling the automatic localization spin:

```bash
ros2 launch launch_rosie navigation.launch.py \
  map_name:=MAP_NAME use_semantic_objects:=false auto_localization:=false
```

Replace `MAP_NAME` with an existing map directory containing `map.yaml`, its image and semantic `regions.yaml`. With automatic localization disabled, initialize/verify localization before requesting motion.

Alternative mapping startup, when depth inputs are available:

```bash
ros2 launch launch_rosie mapping_navigation.launch.py use_semantic_objects:=false
```

For base-only or mapping-only startup, use `rosie.launch.py` or `mapping.launch.py`. A separate `teleop_twist_keyboard` process can command the base after startup.

## Velocity path and hardware

Without depth: `/cmd_vel` → governor → `/cmd_vel_safe` → serial bridge. With depth enabled by the integrated navigation launches: `/cmd_vel` → `depth_memory` → `/cmd_vel_depth_safe` → governor → `/cmd_vel_safe`.

The governor configuration allows 0.30 m/s and 2.0 rad/s; the depth gate still limits translation to 0.16 m/s when enabled. See the [package README](launch_rosie/README.md) for the full configuration and diagnostics.

`rosie.launch.py` hardcodes the LiDAR's USB identifier, 460800 baud and `laser_frame`. Check the actual device identifiers before startup. The base bridge has its own serial parameters. The base description publisher and the manipulation real-arm publisher use different models and require deliberate TF integration.

## Contribution and license

Follow the [team contribution guide](https://github.com/UnipDroidians-Robotics-Team/.github/blob/main/CONTRIBUTING.md): separate branch, English commit/PR text and review before merge. [LICENSE](LICENSE) contains MIT; `launch_rosie/package.xml` still has a TODO license declaration.
