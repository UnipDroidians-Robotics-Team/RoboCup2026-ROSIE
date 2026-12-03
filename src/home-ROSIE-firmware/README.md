# ROSIE Firmware

## Description

Base microcontroller firmware and the ROS 2 serial bridge. Arm firmware and arm control belong to `home-ROSIE-manipulation`.

Code review baseline: commit `fb676b223dfc` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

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

ROS 2 Humble, Python 3.10, PySerial, Arduino C++, SPI and CAN.

## Repository structure

```text
arduino/
├── firmware/led_sensors/     # LED and sensor firmware
├── firmware/motor_can/       # motor/CAN firmware
└── tests/                   # LED, motor/CAN and ultrasonic experiments
ros2/arduino_bridge/         # ROS 2 Python package
tools/envia_velocidade.py    # serial motion diagnostic
docs/                       # CAN wiring and motor protocol reference
```

## ROS interface

The `arduino_bridge_node` executable subscribes to `geometry_msgs/msg/Twist` and sends linear/angular velocity over serial. It also reads odometry and base sensors.

| Interface | Type | Direction |
| --- | --- | --- |
| `/cmd_vel_safe` | `geometry_msgs/msg/Twist` | Input, configurable with `cmd_topic` |
| `/odom` | `nav_msgs/msg/Odometry` | Output |
| `/ir_left`, `/ir_right` | `std_msgs/msg/Bool` | Output |
| `/ultrasonic` | `sensor_msgs/msg/Range` | Output |
| `odom` → `base_link` | TF | Output when `publish_tf=true` |

| Parameter | Node default |
| --- | --- |
| `port_can` | `/dev/ttyACM0` |
| `port_sensor` | `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0` |
| `baudrate` | `115200` |
| `send_rate` | `25.0` Hz |
| `cmd_timeout` | `0.5` s |
| `publish_tf` | `true` |
| `odom_frame`, `base_frame` | `odom`, `base_link` |

The command watchdog sends zero velocity when commands expire. It does not replace the upstream `safety_governor` or a physical emergency stop. Device identifiers must match the installed adapters; a `by-id` path is not necessarily unique for adapters without unique serial numbers.

## Requirements and build

Use Ubuntu 22.04 / ROS 2 Humble, Python 3.10 and PySerial. Arduino sketches additionally need a compatible board toolchain, `autowp-mcp2515` and `Adafruit_NeoPixel`; install those libraries separately. SPI and SoftwareSerial come from the Arduino environment.

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
colcon build --base-paths src --packages-select arduino_bridge --symlink-install
source install/setup.bash
```

For manual startup after checking the connected hardware:

```bash
ros2 run arduino_bridge arduino_bridge_node
```

Override the serial path if necessary, replacing the example with an actual device:

```bash
ros2 run arduino_bridge arduino_bridge_node --ros-args \
  -p port_sensor:=/dev/serial/by-id/YOUR_SENSOR_ADAPTER
```

`launch_rosie` starts this node during integrated operation. Do not open the same serial device with a second bridge or diagnostic program.

## Firmware and diagnostics

Flash the sketch matching the controller's role from `arduino/firmware/`. Check the board, wiring, serial device and library versions first. Files under `arduino/tests/` are diagnostic sketches, not interchangeable production firmware.

`tools/envia_velocidade.py` can send motion commands directly. Its execution is a hardware test, not a read-only connection check. CAN reference material is in [docs](docs).

## Contributing

Follow the [team contribution guide](https://github.com/UnipDroidians-Robotics-Team/.github/blob/main/CONTRIBUTING.md). Work on a separate branch, use English branch names and commit/PR text, and request review before merging. Do not commit directly to `main`. Keep generated files and local environments out of Git.

## License

[LICENSE](LICENSE) contains MIT. `ros2/arduino_bridge/package.xml` still has a TODO license, while `setup.py` declares Apache-2.0. Maintainers need to reconcile those declarations separately.
