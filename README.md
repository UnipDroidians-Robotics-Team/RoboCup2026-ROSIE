# ROSIE — RoboCup@Home Brazil 2026

**UnipDroidians Robotics Team · Universidade Paulista (UNIP), Brazil**

ROSIE is a service robot developed to navigate indoor environments, perceive people and objects, interact through speech and an animated face, and perform manipulation tasks. This repository preserves the team's 2026 competition software as an independent time capsule.

## Competition record

| Item | Record |
| --- | --- |
| Robot | ROSIE |
| Team | UnipDroidians Robotics Team |
| Event | Competição Brasileira de Robótica (CBR Petrobras), within Robótica 2026 |
| Category | RoboCup@Home |
| Venue | Centro de Convenções de João Pessoa, Paraíba, Brazil |
| Event dates | November 23–29, 2026 |
| Result | **🥈 2nd place — National runner-up (vice-campeã nacional)** |
| Archive status | Preserved competition snapshot |
| Source snapshot | Eight `robocup2026-final` tags, captured on December 2, 2026 |

The [official CBR event page](https://cbr.robocup.org.br/) records the event dates and venue. See the [RoboCup@Home 2026 results](https://robocupathome.github.io/robocup-home-redesign/results?id=bo2026) for the competition standings. This source snapshot includes the README corrections merged after the competition.

## About this time capsule

All eight ROSIE modules are included as ordinary directories under [`src/`](src/). A clone contains their tracked source files, models and documentation. Access to the private development repositories is not required to read or build the included sources.

The private repositories remain the team's active development projects. Later changes there do not update this capsule. Source commit IDs, tag object IDs and individual file hashes are recorded in [`SOURCE_MANIFEST.json`](SOURCE_MANIFEST.json).

The collection preserves a software snapshot. Device calibration, arena maps, installed dependencies, ignored files and model caches must be supplied for a particular deployment. Module documentation describes implemented behavior and integration limits; the competition result does not establish completion of every procedure in the code.

## Competition hardware

The hardware record combines the team's design paper with the final computing and arm configuration confirmed by the team for this edition.

### Computing and perception

| Component | Configuration | Responsibility |
| --- | --- | --- |
| Intel NUC | 11th-generation Intel Core i3; 16 GB RAM | Base navigation, Interaction coordination, microphone capture, voice activity detection and speech output |
| Jetson Pandora | 8 GB memory | Perception and inference services for Whisper and Qwen |
| RGB-D camera | Intel RealSense | Color/depth observations for people, objects and obstacle processing |
| 2D laser scanner | SLAMTEC RPLIDAR C1 | Planar ranging for mapping, localization and navigation |

The documented software baseline is Ubuntu 22.04, ROS 2 Humble and Python 3.10. The archived launches distribute processing between the NUC and Pandora over the robot's local network. An animated face provides visual feedback, while microphone and speaker devices support spoken interaction.

### Mechanical platform, control and power

| Subsystem | Competition hardware record |
| --- | --- |
| Structure | Modular aluminum-profile platform; 400 × 400 mm base; approximately 1.27 m tall |
| Locomotion | Differential drive with two LK MG8016E-i6 actuators, 165 mm drive wheels and passive support wheels |
| Base motor interface | Arduino Uno with an MCP2515 CAN interface |
| Near-field sensing | Infrared proximity sensors and a JSN-SR04T ultrasonic sensor |
| Safety and indication | Physical emergency-stop button, dedicated Arduino I/O and RGB status LEDs |
| Power | One 12 V battery and two 20 V DeWalt batteries, with regulated supplies separating electronics, drive and computer power |
| Manipulation | Two arms based on the open-source OpenArm project, integrated with ROSIE's arm bridge and MoveIt configuration |

The physical wheel specification above follows the team's design paper. The archived [motor firmware](src/home-ROSIE-firmware/arduino/firmware/motor_can/motor_can.ino) contains a 150 mm wheel-diameter constant. The capsule preserves that difference; check the deployed firmware and calibration when reproducing base motion.

### OpenArm-based manipulation

ROSIE's arms are based on [OpenArm](https://openarm.dev/), an open-source project by Enactic. The team's integration is preserved in [the Manipulation module](src/home-ROSIE-manipulation/README.md), including its robot model, arm bridge, MoveIt configuration and task interfaces. Upstream designs and documentation are available in the [official OpenArm repository](https://github.com/enactic/openarm).

The capsule includes the Arduino sketch tracked by the team. Its dual-arm configuration also references `Rosie_16J_V7` firmware that was not present in the selected source commit. That external firmware is not included; see the [arm bridge documentation](src/home-ROSIE-manipulation/rosie_arm_bridge/README.md) for the available files and protocol assumptions.

## System architecture

The diagram summarizes the distribution in the archived launch files. Physical device models are recorded in the hardware section above.

```mermaid
flowchart LR
    MIC[Microphone] --> NUC["Intel NUC · i3 / 16 GB<br/>Interaction, VAD, TTS and navigation"]
    NUC --> SPEAKER[Speaker]
    CAMERA[RGB-D camera] --> PANDORA["Jetson Pandora · 8 GB<br/>Perception, Whisper and Qwen"]
    LIDAR[2D LiDAR] --> NUC
    NUC <-->|"ROS 2 / HTTP"| PANDORA
    NUC --> FACE["Face host and display"]
    PANDORA -->|"Gaze target"| FACE
    NUC --> GOVERNOR["Velocity governor"]
    SENSORS[IR and ultrasonic sensors] --> GOVERNOR
    GOVERNOR --> BRIDGE["Base serial bridge"]
    BRIDGE --> CAN["Arduino / CAN"]
    CAN --> DRIVE[Drive motors]
    NUC -->|"Task requests"| ARMS["Arm bridge / MoveIt"]
    PANDORA -->|"Object and depth observations"| ARMS
    ARMS --> CONTROLLER["Arm controller and servos"]
```

The optional depth-memory velocity gate adds a filtering stage before the governor when enabled. The physical emergency-stop circuit is separate from this software diagram. Navigation, perception, speech and manipulation require their respective hosts, models and devices to be configured together.

## Included modules

| Module | Contents | Documentation |
| --- | --- | --- |
| Bringup | Base startup, SLAM, Nav2 and obstacle-processing configuration | [README](src/home-ROSIE-bringup/README.md) |
| Description | Robot geometry, meshes, fixed frames and RViz configuration | [README](src/home-ROSIE-description/README.md) |
| Firmware | Base microcontroller firmware and ROS 2 serial bridge | [README](src/home-ROSIE-firmware/README.md) |
| Guide | Original workspace and integration documentation | [README](src/home-ROSIE-guide/README.md) |
| Interaction | Speech, intent handling, procedure coordination, evidence and face package | [README](src/home-ROSIE-interaction/README.md) |
| Manipulation | Arm bridge, MoveIt configuration, manipulation interfaces and basket actions | [README](src/home-ROSIE-manipulation/README.md) |
| Navigation | Velocity governor, semantic maps and named-location navigation | [README](src/home-ROSIE-navigation/README.md) |
| Vision | Detection, identity, tracking, visual actions and depth processing | [README](src/home-ROSIE-vision/README.md) |

Embedded documentation is preserved with its source snapshot. Its references to private repositories, historical paths and development status belong to those original modules. Use the local links above to browse this public collection.

## Repository structure

```text
RoboCup2026-ROSIE/
├── README.md
├── SOURCE_MANIFEST.json
├── NOTICE.md
├── COLCON_IGNORE
├── tools/
│   └── verify_snapshot.py
└── src/
    ├── home-ROSIE-bringup/
    ├── home-ROSIE-description/
    ├── home-ROSIE-firmware/
    ├── home-ROSIE-guide/
    ├── home-ROSIE-interaction/
    ├── home-ROSIE-manipulation/
    ├── home-ROSIE-navigation/
    └── home-ROSIE-vision/
```

`COLCON_IGNORE` prevents this nested copy from being discovered accidentally when stored inside another ROS workspace. For a build of the capsule itself, explicitly use its `src/` directory as the discovery base.

## Inspect and reproduce the snapshot

After cloning the public repository, enter its root and verify the included source files before building:

```bash
python3 tools/verify_snapshot.py
```

The verifier checks file contents, executable permissions and unexpected files within the eight source directories against the manifest. It does not require access to the private origins.

For ROS package discovery, in an environment with ROS 2 Humble and colcon installed:

```bash
source /opt/ros/humble/setup.bash
colcon list --base-paths src
```

Install the dependencies described by each module, then build the packages required for the target host. For example, the description package can be built separately:

```bash
colcon build --base-paths src --packages-select rosie_description --symlink-install
source install/setup.bash
```

Hardware launches require the deployment-specific serial paths, camera transforms, model files and ROS/network configuration documented by their modules. Source inspection and a successful build do not validate the physical robot.

### External dependencies and known boundaries

- SLAMTEC's `sllidar_ros2` driver remains an external dependency. Obtain it from [its upstream repository](https://github.com/Slamtec/sllidar_ros2) and preserve its license/history.
- Speech/LLM model installations, compiled inference servers, virtual environments, TensorRT engines and InsightFace model caches are external. Tracked PT/ONNX perception weights are included exactly as recorded in the source manifest.
- Bringup still declares the absent `rosie_interfaces` dependency. Semantic-object startup references absent executables; the module READMEs describe the required launch overrides.
- Some cross-module contracts remain incomplete: Navigation's custom action servers, Interaction's requested `FocusPerson` interface and older manipulation placement contracts are documented in the corresponding READMEs.
- Arena maps, face profiles, calibration and device-specific runtime files are not supplied by these tracked snapshots. The dual-arm firmware referenced above must be obtained separately.

## Preservation and attribution

This edition records the selected source state and its documentation. Future robot development belongs in the private module repositories; corrections to this archive should be explicit, reviewed and traceable.

Original license files and package declarations are preserved. They contain several inconsistencies and incomplete fields, and model assets have their own terms. See [`NOTICE.md`](NOTICE.md) and the notices in each module; this collection does not replace them with a blanket license.

Developed by the **UnipDroidians Robotics Team**, Universidade Paulista. Original author credits remain in the included source files and documentation.
