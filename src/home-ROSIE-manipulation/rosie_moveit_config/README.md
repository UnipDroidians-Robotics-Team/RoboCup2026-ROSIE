# rosie_moveit_config

Code review baseline: commit `db7d11d58e16` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

MoveIt configuration, articulated robot model and the right-arm manipulation server. Both-arm planning is supported through the real-arm configuration; high-level object and bag routines remain right-arm routines.

## Contents

| Path | Purpose |
| --- | --- |
| `urdf/rosie_full.urdf`, `meshes/` | Model used by this package and real-arm startup |
| `config/` | SRDF, kinematics, joint limits, controllers and RViz configuration |
| `launch/move_group.launch.py` | MoveIt and optional RViz |
| `launch/manipulation.launch.py` | MoveIt plus `manipulation_server.py` |
| `scripts/manipulation_server.py` | Object pickup, table placement, drop and task actions |
| `scripts/manipulation_client.py` | Command-line action client |
| `scripts/right_arm_demo.py`, `pick_object.py`, `bag_task.py` | Arm utilities and manipulation routines |
| `worlds/`, `maps/` | Simulation assets; not a complete simulator launch |

## Build and startup

Build `rosie_manipulation_interfaces` and this package with MoveIt/ROS controller dependencies installed. The [repository README](../README.md) gives the combined build command.

For real hardware, prefer `rosie_arm_bridge/real_arm.launch.py`: it prepares the actual model geometry and joint limits from the selected serial-bridge configuration and can start this server with `server:=true`.

If a compatible robot/controller stack is already running, start MoveIt and the server explicitly:

```bash
ros2 launch rosie_moveit_config manipulation.launch.py use_sim_time:=false rviz:=true
```

This does not start the camera, base or serial bridge. `/joint_states`, controller actions, camera/base TF and perception inputs must already be available. Do not start another copy when the real-arm launch already includes them.

`manipulation.launch.py` defaults to `use_sim_time=true`, `rviz=false`; standalone `move_group.launch.py` defaults to `use_sim_time=true`, `rviz=true`. The latter also accepts `urdf` and `joint_limits` overrides. The legacy `handover_timeout` launch parameter remains declared but does not restore handover support in the current server.

## Server API

`manipulation_server.py` serves `/rosie/manipulation` (`ManipulationTask`) and `/pick_object`, `/place_object`, `/drop_object` beneath that namespace. Basket actions run in `rosie_arm_bridge`, not this server.

Supported task commands are `pick`, `place`, `receive_bag`, `place_bag`, `open`, `close`, `home` and `carry`. `PlaceObject.target` accepts `table` or empty only. Combined pick/place actions, `person` placement, handover and whole-sentence parsing are no longer supported.

The [interface README](../rosie_manipulation_interfaces/README.md) defines goals, results and cancellation. An example using the client, after startup and hardware preparation:

```bash
ros2 run rosie_moveit_config manipulation_client.py pick_object bottle --no-drive
ros2 run rosie_moveit_config manipulation_client.py place_object table --no-drive
```

These are sequential physical requests: inspect pickup completion before sending placement. The client also accepts `--id` for a Vision track ID. Default requests can permit base motion; `--no-drive` disables that permission.

## Perception and geometry

Object observations arrive on `/rosie/vision/objects`; the real-arm profile selects `/rosie/manipulation/depth/points` as its point-cloud input. Use Vision's `manipulation_depth.launch.py` alongside perception when required. Calibrate camera transforms and select the firmware-matching arm configuration before using measured depth for motion.

MoveIt plans against the model and planning scene. It cannot establish that the physical scene, held object or shoulder position matches those assumptions. Bag reception, grasp detection and fixed basket behavior have additional limitations described by their implementations.

## Simulation and historical results

The repository retains simulation worlds and helper scripts, including `sim_bag_guest.py`. The older `launch_rosie/gazebo.launch.py` and `gazebo_manipulation.launch.py` are **not present** in the local Bringup snapshot. A compatible Gazebo robot/controller/camera setup must be supplied separately before using `use_sim_time=true`.

Earlier README revisions recorded October/November experiments, including commands removed from the current API. Those records remain in Git history and are not current execution instructions or a new validation result. This documentation review did not execute simulation or physical motion.

## License

The package manifest declares Proprietary. Consult the repository [LICENSE](../LICENSE) and resolve inconsistent declarations with the maintainers before publication.
