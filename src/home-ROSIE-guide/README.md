# ROSIE — workspace guide

## Description

ROSIE is the UnipDroidians Robotics Team service robot. This repository documents the shared workspace and the boundaries between its modules. The reference environment is Ubuntu 22.04, ROS 2 Humble and Python 3.10.

Code review baseline: commit `0349776b0c76` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

## Status

* [ ] Planning
* [x] In development
* [ ] Testing
* [ ] Completed
* [ ] Archived

Active workspace documentation maintained alongside the ROSIE modules.

## Related project

* [ ] Line-following robot
* [ ] Sumo robot
* [x] Social robot
* [ ] GitHub organization
* [ ] Other

ROSIE — UnipDroidians Robotics Team service robot.

## Technologies used

Markdown, Git, ROS 2 Humble, colcon and rosdep.

## Repository structure

```text
home-ROSIE-guide/
├── README.md       # workspace, integration and competition documentation
└── LICENSE         # repository license
```

## Module inventory

The workspace contains the following independent repositories. The commits below record the code inspected before the README revisions. Resolve `robocup2026-final^{commit}` in each repository to identify its tagged snapshot. Physical task completion requires deployment-specific evidence.

| Repository | Code review baseline | Responsibility |
| --- | --- | --- |
| [home-ROSIE-guide](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-guide) | `0349776` | Workspace and integration documentation |
| [home-ROSIE-description](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-description) | `287b304` | Base geometry, meshes and fixed transforms |
| [home-ROSIE-firmware](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-firmware) | `fb676b2` | Base firmware and serial bridge |
| [home-ROSIE-navigation](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-navigation) | `e09ad95` | Velocity governor, semantic maps and named-location navigation |
| [home-ROSIE-bringup](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-bringup) | `8dad045` | Base, SLAM, Nav2 and obstacle-processing startup |
| [home-ROSIE-interaction](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-interaction) | `c19cc11` | Speech, interpretation, procedures, reports and face package |
| [home-ROSIE-vision](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-vision) | `5796366` | Detection, identity, tracking, depth and visual actions |
| [home-ROSIE-manipulation](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-manipulation) | `db7d11d` | Arm firmware/bridge, MoveIt, manipulation and basket actions |

## Workspace layout

Examples use `~/ROSIE`. Some Pandora installations use `~/Rosie`; Linux paths are case-sensitive. Adjust paths to the destination machine and build there.

```text
~/ROSIE/
├── src/
│   ├── home-ROSIE-guide/
│   ├── home-ROSIE-description/
│   ├── home-ROSIE-firmware/
│   ├── home-ROSIE-navigation/
│   ├── home-ROSIE-bringup/
│   ├── home-ROSIE-interaction/
│   ├── home-ROSIE-vision/
│   ├── home-ROSIE-manipulation/
│   └── sllidar_ros2/          # external SLAMTEC driver
├── build/                   # generated locally
├── install/                 # generated locally
└── log/                     # generated locally
```

The guide has no ROS package. Keep the SLAMTEC driver as an independent upstream repository with its history and license.

## Obtain the sources

Access to the team's development repositories requires GitHub authorization. The following example uses SSH; clone only repositories that are not already present.

```bash
mkdir -p "$HOME/ROSIE/src"
cd "$HOME/ROSIE/src"
for module in guide description firmware navigation bringup interaction vision manipulation; do
  git clone "git@github.com:UnipDroidians-Robotics-Team/home-ROSIE-${module}.git"
done
git clone https://github.com/Slamtec/sllidar_ros2.git
```

For reproducibility, record each repository's commit, local changes and external model/runtime versions. A source archive does not include ignored files, uncommitted changes, installed dependencies or device calibration.

## Dependencies and build

Install ROS 2 Humble, colcon, rosdep and the compiler toolchain. Package manifests describe ROS dependencies; module READMEs describe additional models, Python runtimes, Arduino libraries and hardware requirements.

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
rosdep install --from-paths src --ignore-src -r -y
colcon build --base-paths src --symlink-install
source install/setup.bash
```

Known manifest issue: `launch_rosie/package.xml` still declares `rosie_interfaces`, which is absent from this source set. Dependency resolution may fail for that name. Current interfaces are split across `rosie_map_interfaces`, `rosie_vision_interfaces`, `rosie_manipulation_interfaces` and `rosie_evidence_interfaces`. The manifest requires a separate code-maintenance change; this documentation revision does not modify it.

For partial builds, `--packages-up-to PACKAGE` includes dependencies present in the workspace. `--packages-select PACKAGE` builds only the selected packages and assumes their dependencies are already available. Source the ROS installation and this workspace's `install/setup.bash` in each new terminal.

## Deployment profiles

| Component | Expected host and requirements |
| --- | --- |
| Base/Nav2 and Interaction | NUC; serial devices, microphone, speaker, Silero and Piper |
| Perception and Whisper | Pandora; camera, compatible GPU runtimes and local models |
| Qwen | Pandora in the NUC launch's default configuration; local NUC execution is optional |
| Face | Machine with the robot display, ROS 2, Pygame and a graphical session |
| Arms | Serial bridge with the matching firmware/configuration, MoveIt and perception inputs |

ROS nodes must use a common network/domain; the team's documented domain is `ROS_DOMAIN_ID=10`. Use `ROS_LOCALHOST_ONLY=0` for communication between hosts. Localhost ROS isolation does not disable HTTP requests to speech/LLM servers.

The NUC launch expects Whisper at `192.168.0.30:8091` and Qwen at `192.168.0.30:8080`. **Set `ROSIE_QWEN_ON=pandora` explicitly on both hosts:** the Pandora launch otherwise defaults to starting Whisper only, while the NUC defaults to remote Qwen. See the Interaction README for both commands.

Perception defaults to local TensorRT engines. PT/ONNX weights are tracked, but the engines and InsightFace model installation are not included. Base firmware needs external Arduino libraries; arm firmware is maintained in the manipulation repository.

## Integration boundaries

| Area | What this source set provides |
| --- | --- |
| Named locations | `map_manager` resolves names; `semantic_navigator` accepts a topic and calls Nav2. Interaction also has a `ResolveLocation` → `NavigateToPose` fallback |
| Map actions | `NavigateToLocation`, `NavigateToObject` and `SaveMap` definitions exist, but their custom action servers are absent from the local Navigation implementation. Map saving is available as a service |
| Semantic objects | Bringup references `object_memory` and `object_navigator`, absent from the local Navigation package. Use `use_semantic_objects:=false` with this source set |
| Door observation | Vision provides a depth-based `WaitForDoorOpen`. It is not the missing Navigation IR-door contract used by Interaction's safety inspection |
| Manipulation | Object pickup, table placement, drop and individual commands; basket actions run in a separate server. `PickAndPlace`, `PickAndPlaceMany` and handover-to-person are no longer supported |
| Robot model | Base description and real-arm startup each provide a robot state publisher. Resolve overlapping TF/model publishers before combined operation |

Choose one base bringup: the integrated base, mapping and navigation launches share nodes and serial ports. Saved-map navigation defaults to `use_depth=false`; mapping with navigation defaults to `true`. Saved-map navigation also enables an automatic localization spin by default.

Maps, face profiles, calibration, USB identifiers, microphone sources and external models must be supplied for the target installation. An accepted action is not evidence of physical completion: check its terminal status and result.

## Competition record

Salomão's supplied context records a national runner-up result with ROSIE. This source review does not establish per-task scores or the exact runtime configuration used at the event.

Development repositories retain their fixed `home-ROSIE-*` names. A separate public competition archive follows the team pattern `{COMPETICAO}{ANO}-{NOME-DO-ROBO}`, for example `RoboCup2026-ROSIE`. Record the confirmed official event name, city, country and dates in that archive's README and release description. Include only material authorized for external publication.

## Contributing

Follow the [team contribution guide](https://github.com/UnipDroidians-Robotics-Team/.github/blob/main/CONTRIBUTING.md). Work on a separate branch, use English branch names and commit/PR text, and request review before merging. Do not commit directly to `main`. Keep generated files and local environments out of Git.

## License

See [LICENSE](LICENSE). Each module and external dependency has its own license declarations; some package manifests still disagree with their repository-level license files.
