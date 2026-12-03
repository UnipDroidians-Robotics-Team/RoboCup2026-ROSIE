# rosie_description

Code review baseline: commit `287b3045d4a5` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

Fixed-transform robot description used by base bringup. See the [repository README](../README.md) for package contents and dependencies.

## Model and coordinate system

The launches load `urdf/rosie_rviz.urdf`: +X forward, +Y left and +Z upward. `base_link` is the root at ground level. The geometry is shifted upward by 0.074971 m so the wheels meet the ground plane. The six wheel joints are fixed.

```text
map                         # localization / SLAM
└── odom                    # base odometry below this frame
    └── base_link
        ├── base_footprint
        ├── left_wheel_link
        ├── right_wheel_link
        ├── front_left_caster_wheel_link
        ├── front_right_caster_wheel_link
        ├── rear_left_caster_wheel_link
        ├── rear_right_caster_wheel_link
        └── lidar_link
            └── laser_frame
```

The package supplies only the transforms below `base_link`. `laser_frame` is approximately 0.317258 m above the ground; the LiDAR driver must use the matching frame ID. No synthetic `/joint_states` are published.

## Build and inspect

From the workspace root:

```bash
source /opt/ros/humble/setup.bash
colcon build --packages-select rosie_description --symlink-install
source install/setup.bash
ros2 launch rosie_description description.launch.py
```

Keep that publisher running and open another sourced terminal:

```bash
ros2 launch rosie_description display.launch.py
```

The display launch starts only RViz and uses `base_footprint` as its fixed frame. Starting it alone does not publish the robot model. Both launches accept `use_sim_time`, default `false`.

Read-only checks in a sourced terminal:

```bash
ros2 run tf2_ros tf2_echo base_link base_footprint
ros2 run tf2_ros tf2_echo base_link laser_frame
```

With localization and odometry running, also check `map → base_link`. Geometry notes are in [docs/geometry_verification.txt](docs/geometry_verification.txt). The simulation variants are not loaded by these launches and require a separate simulation setup.
