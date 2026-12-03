# ROSIE Navigation

## Description

ROS 2 packages for named locations, semantic map storage and filtering base velocity commands. Nav2, SLAM Toolbox and localization are external components configured by `home-ROSIE-bringup`.

Code review baseline: commit `e09ad9563408` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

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

ROS 2 Humble, Python 3.10, YAML/PyYAML, Nav2 interfaces and TF2.

## Repository structure

| Directory / package | Installed executables or interfaces |
| --- | --- |
| `safety_governor/` | `safety_governor` |
| `rosie_map_manager/` | `map_manager`, `semantic_navigator`, `import_legacy_maps` |
| `rosie_map_interfaces/` | Map messages, services and action definitions |

## Build

Use the [workspace guide](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-guide). Requirements include ROS 2 Humble, Python 3.10, PyYAML, Nav2 messages, TF2 and the message-generation dependencies declared in the package manifests.

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
colcon build --base-paths src --packages-select \
  safety_governor rosie_map_interfaces rosie_map_manager --symlink-install
source install/setup.bash
```

## Velocity governor

```text
/cmd_vel → safety_governor → /cmd_vel_safe → arduino_bridge → base motors
```

Both velocity topics use `geometry_msgs/msg/Twist` and are configurable with `cmd_in_topic` and `cmd_out_topic`. Sensor inputs are `/ir_left` and `/ir_right` (`std_msgs/msg/Bool`) and `/ultrasonic` (`sensor_msgs/msg/Range`).

| Parameter | Standalone node default | Bringup override |
| --- | --- | --- |
| `max_linear` | 0.16 m/s | 0.30 m/s |
| `max_angular` | 1.0 rad/s | 2.0 rad/s |
| `stop_distance` | 0.60 m | 0.30 m |
| `cmd_timeout` | 0.5 s | 0.5 s |
| `sensor_timeout` | 0.5 s | 0.5 s |
| `rate` | 30 Hz | 30 Hz |

Expired commands produce zero velocity. IR detection, close ultrasonic returns and stale sensor data block forward motion; reverse and rotation remain available. This is not full collision coverage or a physical emergency stop. When bringup enables depth protection, the governor instead receives `/cmd_vel_depth_safe`; that upstream gate has its own 0.16 m/s default limit.

Sensor freshness uses one shared timestamp updated by any of the three sensor callbacks. It does not independently detect a stalled sensor while another sensor continues publishing.

## Semantic maps

Default runtime storage:

```text
~/rosie_maps_data/MAP_NAME/
├── map.yaml
├── map.pgm        # image extension can differ for imported maps
└── regions.yaml
```

`maps_root` selects another storage root and `active_map` selects a map. Maps and named locations are runtime data, not supplied arena configuration. Default frames are `map` and `base_footprint`.

### Map manager interfaces

| Service | Type |
| --- | --- |
| `/rosie/maps/save` | `rosie_map_interfaces/srv/SaveMap` |
| `/rosie/maps/add_location` | `rosie_map_interfaces/srv/AddLocation` |
| `/rosie/maps/begin_region` | `rosie_map_interfaces/srv/BeginRegion` |
| `/rosie/maps/set_region_goal` | `rosie_map_interfaces/srv/SetRegionGoal` |
| `/rosie/maps/finish_region`, `/rosie/maps/cancel_region`, `/rosie/maps/reload` | `std_srvs/srv/Trigger` |
| `/rosie/world/resolve_location` | `rosie_map_interfaces/srv/ResolveLocation` |
| `/rosie/world/get_context` | `rosie_map_interfaces/srv/GetSemanticContext` |
| `/rosie/world/classify_point` | `rosie_map_interfaces/srv/ClassifyPoint` |

Inputs: `/map` (`nav_msgs/msg/OccupancyGrid`, configurable) and `/clicked_point` (`geometry_msgs/msg/PointStamped`). Outputs: `/rosie/maps/markers` (`visualization_msgs/msg/MarkerArray`) and `/rosie/world/context` (`std_msgs/msg/String`).

### Named-location navigation

`semantic_navigator` receives a location name on `/rosie/navigation/request` (`std_msgs/msg/String`), resolves it with `ResolveLocation`, and sends a Nav2 `/navigate_to_pose` goal. It logs the terminal status; it does not expose a custom result topic or action server to the requesting topic publisher.

Names must resolve in the active map. Case/accent/underscore normalization does not make unrelated names equivalent: `StartHuman` and `human` are different destinations.

## Run

Integrated startup belongs to `launch_rosie`. For individual-node debugging, run these in separate sourced terminals only when equivalent nodes are not already active:

```bash
ros2 run safety_governor safety_governor
ros2 run rosie_map_manager map_manager --ros-args -p active_map:=MAP_NAME
ros2 run rosie_map_manager semantic_navigator
```

The map manager requires its map/TF inputs; navigation also requires an active Nav2 stack. A movement request to an existing location is:

```bash
ros2 topic pub --once /rosie/navigation/request std_msgs/msg/String "{data: 'kitchen'}"
```

Map import is a filesystem operation and can overwrite an existing map image/YAML of the same name. Inspect the destination before using it:

```bash
ros2 run rosie_map_manager import_legacy_maps /path/to/legacy/maps \
  --destination "$HOME/rosie_maps_data"
```

## Implemented interfaces versus missing servers

`rosie_map_interfaces` generates `NavigateToLocation`, `NavigateToObject` and `SaveMap` actions, plus `MappedObject` and `ObjectMap` messages. **This checkout does not implement those custom action servers.** Use the map-saving service for the implemented save operation.

The local package also lacks `object_memory`, `object_navigator`, `/rosie/world/objects` publication and the Navigation `WaitForDoorOpen` contract. Bringup enables semantic-object startup by default, so set `use_semantic_objects:=false` with this source set.

Interaction can fall back from the unavailable custom location server to `ResolveLocation` followed by Nav2 `NavigateToPose`. Its current client still requires the `NavigateToLocation` interface to be importable. Vision's depth-based `rosie_vision_interfaces/action/WaitForDoorOpen` is a separate contract from the missing Navigation IR-door action.

## Contribution and license

Use separate branches and reviewed PRs, following the [team contribution guide](https://github.com/UnipDroidians-Robotics-Team/.github/blob/main/CONTRIBUTING.md). Keep maps, build outputs and local configuration out of unrelated changes. See [LICENSE](LICENSE) for the repository's MIT license.
