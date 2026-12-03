# ROSIE Description

## Description

Robot geometry, STL meshes, fixed frames and RViz configuration for the ROSIE base. The ROS package is `rosie_description`, version `0.5.0`.

Code review baseline: commit `287b3045d4a5` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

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

ROS 2 Humble, URDF, STL meshes, robot_state_publisher and RViz.

## Repository structure

| Path | Purpose |
| --- | --- |
| [rosie_description/urdf/rosie_rviz.urdf](rosie_description/urdf/rosie_rviz.urdf) | Fixed-joint model used by both package launches |
| [rosie_description/urdf/rosie_full.urdf](rosie_description/urdf/rosie_full.urdf) | Simulation-oriented variant with inertial properties and plugins |
| [rosie_description/urdf/rosie.urdf](rosie_description/urdf/rosie.urdf) | Alternative simplified simulation model |
| `rosie_description/meshes/` | Eight STL meshes |
| `rosie_description/launch/` | Description publisher and RViz launches |
| `rosie_description/rviz/` | RViz configuration |
| [Package README](rosie_description/README.md) | Frame conventions and verification commands |

`base_link` is the root at ground level. `base_footprint` is a fixed child at the same origin. `laser_frame` is approximately 0.317258 m above the ground. All joints in the launched `rosie_rviz.urdf` are fixed, so no joint-state publisher is required for that model.

`map → odom` and `odom → base_link` must come from localization/SLAM and base odometry. This package publishes neither transform.

## Build

Requirements are ROS 2 Humble, `robot_state_publisher`, RViz, launch/launch_ros and ament_index_python. The current launches read URDF directly; they do not require Xacro. Simulation needs its own runtime/plugins and startup configuration.

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
colcon build --base-paths src --packages-select rosie_description --symlink-install
source install/setup.bash
```

## Run

Start the description publisher:

```bash
ros2 launch rosie_description description.launch.py
```

In a second sourced terminal, start RViz:

```bash
ros2 launch rosie_description display.launch.py
```

**`display.launch.py` starts RViz only.** Although it reads the URDF file, it does not start `robot_state_publisher` or pass the model to a node. Keep the description publisher running. The supplied RViz fixed frame is `base_footprint`.

Integrated base bringup already starts `description.launch.py`. The real-arm launch in `home-ROSIE-manipulation` uses its own articulated model and publisher. Avoid overlapping publishers when combining the modules; the models are not interchangeable.

## Contributing

Follow the [team contribution guide](https://github.com/UnipDroidians-Robotics-Team/.github/blob/main/CONTRIBUTING.md). Work on a separate branch, use English branch names and commit/PR text, and request review before merging. Do not commit directly to `main`. Keep generated files and local environments out of Git.

## License

[LICENSE](LICENSE) contains MIT, while `rosie_description/package.xml` declares Proprietary. Maintainers need to resolve that discrepancy; this documentation change does not change licensing files.
