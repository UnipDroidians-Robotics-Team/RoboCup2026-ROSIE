# launch_rosie — navigation and obstacle configuration

Code review baseline: commit `8dad0455e1a6` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

Technical reference for the launch files and configuration shipped in this package. See the [repository README](../README.md) for dependencies, build instructions and supported startup commands.

## Installed components

| Component | Installation |
| --- | --- |
| `auto_localization` | Python executable that requests localization reset and a Nav2 spin |
| `ground_filter_preview` | Python ground-filter node |
| `depth_memory` | C++ executable maintaining obstacle geometry and filtering velocity |
| `TemporalLidarLayer` | Costmap plugin for expiring LiDAR observations |
| `SemanticObjectLayer` | Costmap plugin consuming semantic object messages |
| `DepthMemoryLayer` | Costmap plugin consuming depth memory |

Sources and plugin registration: [CMakeLists.txt](CMakeLists.txt), [costmap_plugins.xml](costmap_plugins.xml) and [src](src).

## Launch configuration

`navigation.launch.py` uses [nav2_params.yaml](params/nav2_params.yaml), AMCL and an existing semantic-map folder. `mapping_navigation.launch.py` uses [nav2_mapping_params.yaml](params/nav2_mapping_params.yaml) with SLAM Toolbox. Both include base startup.

| Argument | Saved-map navigation | Mapping with navigation |
| --- | --- | --- |
| `use_depth` | `false` | `true` |
| `use_ground_filter` | `true`, effective only with depth enabled | Same |
| `use_semantic_objects` | `true` | `true` |
| `auto_localization` | `true` | Not declared |

`use_semantic_objects=true` includes a launch referencing executables absent from the local Navigation module. Set it to `false` with this source set. This does not disable the independent depth-memory path.

Saved-map navigation defaults to map `PrimeiroTeste` under `~/rosie_maps_data`. Missing `map.yaml` aborts launch setup. `auto_localization=true` requests a 2π spin after startup; set it to `false` for manual localization.

## Nav2 recovery behavior

Both navigation launches install the paths of [navigate_to_pose_no_backup.xml](behaviors/navigate_to_pose_no_backup.xml) and [navigate_through_poses_no_backup.xml](behaviors/navigate_through_poses_no_backup.xml). They retain replanning, costmap clearing, Spin and Wait, without BackUp. DWB uses `min_vel_x=0.0`.

This restricts Nav2 planning/recovery. Other velocity publishers, including teleoperation and manipulation, can still request reverse motion through the velocity filters.

## Depth, ground filtering and memory

With `use_depth=true`, [depth_navigation.py](launch_rosie/depth_navigation.py) enables local live depth, local/global geometry layers and the velocity gate. Global live depth and semantic collision layers remain disabled. With ground filtering enabled, local depth uses `/rosie/navigation/depth/filtered`; otherwise it uses `/rosie/navigation/depth/points`.

Perception must provide camera depth and TF. Its `/rosie/navigation/depth/classified` stream adds classification evidence; live depth does not require a successful object detector.

Key values from [depth_memory.yaml](params/depth_memory.yaml):

| Parameter | Value |
| --- | --- |
| Memory frame / base frame | `odom` / `base_footprint` |
| Voxel size | 0.05 m; must match costmap geometry layers |
| Memory radius / capacity | 3 m / 60,000 cells |
| Static confirmation | 3 observations over at least 2 s |
| Temporary obstacle lifetime | 3 s after the last measurement |
| Clearing confirmation | 3 observations |
| Sensor timeout / maximum TF age | 0.6 s / 0.5 s |
| Gate half-footprint | 0.23 m in X and Y |
| Self-filter half-width | 0.21 m in X and Y |
| Maximum linear / angular speed | 0.16 m/s / 2.0 rad/s |

People and unclassified points remain temporary. Repeated eligible non-person evidence can make geometry persistent. Memory clearing requires observed free-space evidence; missing detections alone do not prove a surface disappeared. Detector errors, occlusion, odometry drift and unobserved obstacles remain limitations.

The gate evaluates short-horizon translation, reverse motion and rotation. Stale depth/TF/commands block output; odometry jumps, clock resets and memory saturation require attention rather than an automatic assumption that space is clear. The governor's command watchdog also stops output if the gate stops publishing.

## Speed limits

| Stage | Linear limit | Angular limit |
| --- | --- | --- |
| Nav2 DWB | 0.30 m/s forward | 2.0 rad/s |
| Nav2 velocity smoother | ±0.50 m/s | ±2.0 rad/s |
| Depth gate, when enabled | 0.16 m/s | 2.0 rad/s |
| Bringup safety governor | 0.30 m/s | 2.0 rad/s |

The lowest active limit prevails. The governor also blocks forward motion for stale or obstructed base sensors, using `stop_distance=0.30 m`. Read [safety_params.yaml](params/safety_params.yaml) before changing limits. Runtime parameter changes alone do not refresh the governor's cached settings; restart after configuration changes.

The governor's sensor timeout uses a shared last-update timestamp, not independent freshness checks for each IR/ultrasonic input.

## Diagnostics

With the relevant nodes active:

```bash
ros2 topic echo /rosie/navigation/depth/memory_status
ros2 param get /safety_governor max_linear
ros2 param get /controller_server FollowPath.max_vel_theta
ros2 run tf2_ros tf2_echo base_link camera_color_optical_frame
```

Ground-filter preview:

```bash
ros2 launch launch_rosie ground_filter.launch.py rviz:=true
```

The memory reset service is `/rosie/navigation/depth/reset_memory` (`std_srvs/srv/Trigger`). Reset discards obstacle memory and is not evidence of clear space. The implementation requires the robot to be stopped before accepting it.

## Semantic-object integration limit

[semantic_objects.launch.py](launch/semantic_objects.launch.py) expects `rosie_map_manager` executables `object_memory` and `object_navigator`, as well as their world-object data flow. Those implementations are absent from the local Navigation snapshot. `MappedObject` and `ObjectMap` definitions alone do not provide a publisher or a working approach server.

## Verification resources

The [test directory](test) contains geometry, ground-filter and launch checks, plus ROS probes. Pure tests do not certify physical obstacle avoidance. ROS probes require their documented isolated environment; do not run them against an active robot by default.

For a configured build, use `colcon test --packages-select launch_rosie` and inspect `colcon test-result --verbose`. This README revision did not run the robot, camera, Nav2 or physical tests.
