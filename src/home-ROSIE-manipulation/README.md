# ROSIE Manipulation

## Description

ROS 2 arm control, manipulation actions, MoveIt configuration and serial integration for ROSIE. Object pickup, table placement and bag tasks use the right arm. The `both_arms` bridge configuration also supports the left arm; fixed basket sequences use both arms.

Code review baseline: commit `db7d11d58e16` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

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

ROS 2 Humble, Python 3.10, MoveIt 2, URDF/Xacro, PySerial and Arduino C++.

## Repository structure

| Directory | Responsibility |
| --- | --- |
| [rosie_moveit_config](rosie_moveit_config/README.md) | Articulated robot model, MoveIt configuration, object/bag scripts and manipulation server |
| [rosie_manipulation_interfaces](rosie_manipulation_interfaces/README.md) | Seven action definitions shared with clients |
| [rosie_arm_bridge](rosie_arm_bridge/README.md) | Real serial bridge, joint jogging, fake firmware and basket sequence server |
| [rosie_manipulation_arduino](rosie_manipulation_arduino%20/Braco8J_V3_HOME_Atualizado.ino) | Tracked single-arm Arduino sketch; the directory name has a trailing space |

The configuration references additional firmware revisions, including dual-arm `Rosie_16J_V7`. That dual-arm sketch is not tracked in this checkout: obtain the matching firmware separately before using `both_arms`.

## Build

Reference environment: Ubuntu 22.04 / ROS 2 Humble, Python 3.10, MoveIt 2, ROS controllers, Xacro, PySerial, NumPy and PyYAML. See the manifests and the [workspace guide](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-guide) for dependencies.

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
colcon build --base-paths src --packages-select \
  rosie_manipulation_interfaces rosie_moveit_config rosie_arm_bridge --symlink-install
source install/setup.bash
```

The real-arm stack uses the model in `rosie_moveit_config`; it does not need `rosie_description` to obtain that model.

## Startup profiles

Dry run, without opening the arm serial port:

```bash
ros2 launch rosie_arm_bridge real_arm.launch.py dry_run:=true rviz:=true
```

Real hardware with matching dual-arm firmware/configuration and perception available:

```bash
ros2 launch rosie_arm_bridge real_arm.launch.py config:=both_arms server:=true
```

Override `port` to match the actual Arduino. `server` defaults to `false`; `moveit` and `robot_state_publisher` default to `true`. Do not run another publisher of the same robot model/TF or another bridge on the same serial port.

Basket-only startup uses a separate profile:

```bash
ros2 launch rosie_arm_bridge basket.launch.py
```

This starts the bridge and `arm_sequence`, without MoveIt. It defaults to `both_arms` and `auto_enable=true`: the first action can enable the shoulder motors. Confirm the physical HOME positions and matching firmware before use. Do not run it alongside another bridge.

## Public manipulation API

| Endpoint | Action | Server |
| --- | --- | --- |
| `/rosie/manipulation` | `ManipulationTask` | `manipulation_server.py` |
| `/rosie/manipulation/pick_object` | `PickObject` | Same |
| `/rosie/manipulation/place_object` | `PlaceObject` | Same |
| `/rosie/manipulation/drop_object` | `DropObject` | Same |
| `/rosie/manipulation/pick_basket` | `PickBasket` | `arm_sequence` |
| `/rosie/manipulation/close_basket` | `CloseBasket` | `arm_sequence` |
| `/rosie/manipulation/release_basket` | `ReleaseBasket` | `arm_sequence` |

The current server accepts `PlaceObject.target` only as `table` or empty. It does not support `person`, handover, tray points, whole English sentences, `PickAndPlace` or `PickAndPlaceMany`. See the [interface contract](rosie_manipulation_interfaces/README.md) for fields and results.

## Perception, base and simulation

Object manipulation consumes `/rosie/vision/objects` and, in the real-arm profile, `/rosie/manipulation/depth/points`. Vision's `perception.launch.py` and `manipulation_depth.launch.py` provide these inputs. Valid camera/base TF and odometry are also required. Requests with `allow_base_motion=true` can move the base for final approach; `--no-drive` on the client disables that permission for supported commands.

The base and real-arm launches currently use different robot descriptions. Resolve overlapping TF publishers before combining them. Fixed basket sequences bypass MoveIt planning and collision checking; a completed sequence is not proof of a secure physical grasp.

Simulation worlds and models are included, but the historical `launch_rosie/gazebo_manipulation.launch.py` and `gazebo.launch.py` are absent from the local Bringup repository. This source set does not provide a complete one-command Gazebo startup.

## Contribution and license

Follow the [team contribution guide](https://github.com/UnipDroidians-Robotics-Team/.github/blob/main/CONTRIBUTING.md): separate branches, English commits/PRs and review before merge. See [LICENSE](LICENSE). The interface manifest declares MIT; arm bridge and MoveIt manifests declare Proprietary. Resolve licensing discrepancies with the maintainers before publication.
