# rosie_arm_bridge

Code review baseline: commit `db7d11d58e16` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

Serial bridge between ROS 2 arm controllers and Arduino firmware. The package also provides manual jogging, a fake serial device and fixed basket sequences.

## Configuration and firmware

| Configuration | Intended protocol |
| --- | --- |
| [right_arm.yaml](config/right_arm.yaml) | Single arm, J1–J8 commands |
| [right_arm_v7.yaml](config/right_arm_v7.yaml) | Right arm using the dual-arm firmware naming |
| [both_arms.yaml](config/both_arms.yaml) | JD1–JD8 and JE1–JE8, with both arms enabled in the bridge |

The tracked Arduino file is `rosie_manipulation_arduino /Braco8J_V3_HOME_Atualizado.ino` at repository root. The dual-arm V7 firmware referenced by configuration is not included. Match protocol, HOME positions, motor IDs, direction, gear ratios and firmware limits to the actual controller; do not infer compatibility from a launch name alone.

PWM shoulders do not provide measured position. The firmware estimates them and assumes HOME when enabled. In the current YAML, right shoulder HOME values are 70° and 20°; `both_arms` documents left shoulder HOME as 206° and 215°. Physically verify these values against the installed firmware before enabling.

## ROS interface

The bridge publishes `/joint_states` and provides the right-arm `FollowJointTrajectory` controller interface, with left-arm support selected by configuration. Gripper command topics use the configured controller names.

Services include `/rosie/arm/status`, `/rosie/arm/enable` and `/rosie/arm/hold` (`std_srvs/srv/Trigger`). The `arm_jog` executable provides user-facing access to status, enabling, individual joints and stop requests.

The serial protocol is configuration-driven. It serializes requests, waits for responses, checks echoed motor commands and applies configured joint limits. Current `right_arm.yaml` sets `motion.max_speed=60.0` degrees/s; do not use older README values as current calibration. MoveIt limits are derived from the selected configuration and model.

## Build and dry run

From the workspace root, with ROS 2 Humble, MoveIt, Xacro, PySerial, NumPy and PyYAML available:

```bash
source /opt/ros/humble/setup.bash
colcon build --packages-select rosie_manipulation_interfaces \
  rosie_moveit_config rosie_arm_bridge --symlink-install
source install/setup.bash
ros2 launch rosie_arm_bridge real_arm.launch.py dry_run:=true rviz:=true
```

`dry_run=true` does not open the serial port. It is useful for inspecting commands, not for validating hardware motion or physical feedback.

## Real-arm launch

```bash
ros2 launch rosie_arm_bridge real_arm.launch.py config:=both_arms server:=true
```

| Argument | Default / purpose |
| --- | --- |
| `config` | Empty selects `right_arm`; a packaged name or explicit path can be supplied |
| `port` | Empty uses the YAML serial device |
| `dry_run`, `echo` | Both `false`; disable serial or log serial exchanges respectively |
| `moveit`, `robot_state_publisher` | Both `true` |
| `server`, `rviz` | Both `false` |
| `real_geometry` | `true`; applies the measured-geometry adjustments in the launch |
| `camera_xyz`, `camera_rpy` | Empty selects the configured geometry's camera transform |
| `static_odom` | `false`; use only for a stationary bench setup without a real odometry publisher |
| `cloud_topic` | `/rosie/manipulation/depth/points` |
| `grasp_surface`, `grasp_height` | 0.05 m each |
| `reverse_before_pick` | `false` |
| `drop_check` | `vision` |

The launch uses the model from `rosie_moveit_config`, not the base-only description. Avoid duplicate TF and robot-description publishers when integrating with base bringup. `static_odom=true` is not appropriate while the base moves.

Manual tools, after starting the matching bridge:

```bash
ros2 run rosie_arm_bridge arm_jog --config both_arms status
ros2 run rosie_arm_bridge arm_jog --config both_arms show
```

Enabling and jogging can move the hardware. `arm_jog enable` performs firmware HOME confirmation/enabling; inspect the physical posture first. `arm_jog stop` requests a software hold, not a physical emergency stop. Joint jogging and raw commands do not provide MoveIt collision avoidance.

## Basket sequences

```bash
ros2 launch rosie_arm_bridge basket.launch.py
```

This starts `arm_bridge` and `arm_sequence` without MoveIt, using `both_arms`, a device-specific `port`, and `auto_enable=true`. The first action can enable the shoulders automatically, which requires the physical HOME assumption to be correct. Override `port` for the actual device. Do not run another bridge on that port.

`arm_sequence` serves `PickBasket`, `CloseBasket` and `ReleaseBasket` separately. The motor-angle steps are in [arm_sequences.yaml](config/arm_sequences.yaml). They bypass model joint-limit planning and collision checks and do not stop merely because a joint lags. Only the firmware's own limits apply to those raw sequence commands. A completed sequence does not prove the basket was grasped.

See the [interface contract](../rosie_manipulation_interfaces/README.md) before sending actions. The basket server does not share the object server's task lock; coordinate ownership of the arms externally.

## Fake hardware and tests

`ros2 run rosie_arm_bridge fake_arm --hand` creates a virtual serial device and prints its path. `--arms v7` selects a dual-arm protocol emulation. Point a test bridge at the printed device instead of a real serial port. Options also simulate stuck joints, corrupted replies and missing feedback.

Pure tests from this package directory:

```bash
python3 -m pytest -p no:anyio test
```

The `test/ino_host/` tools can compare a selected Arduino sketch against emulation. They require the matching firmware source, which may be external for newer revisions. Simulation cannot validate shoulder position, motor torque, physical stop behavior, camera alignment or grip strength.

## Operational limits and license

PWM shoulder stalls cannot be detected from unavailable position feedback. A working joint/gripper command does not establish a secure grasp. Firmware STOP behavior, power loss and mechanical support require hardware procedures; software cancellation alone is insufficient.

Current configuration/source files supersede old experiment notes in Git history. The package manifest declares Proprietary; consult the repository [LICENSE](../LICENSE) before publication.
