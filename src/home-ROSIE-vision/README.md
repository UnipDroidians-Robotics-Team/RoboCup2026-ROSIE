# ROSIE Vision

## Description

Perception and visual task interfaces for ROSIE: object/person detection, facial registration, tracking, pose, depth processing and person-approach/following actions.

Code review baseline: commit `579636669125` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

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

ROS 2 Humble, Python 3.10, RealSense, Ultralytics, PyTorch, TensorRT, ONNX and InsightFace.

## Repository structure

| Directory | Purpose |
| --- | --- |
| [rosie_perception](rosie_perception/README.md) | ROS nodes, launches, model configuration, evidence recording and tests |
| `rosie_vision_interfaces/` | Visual action and service definitions |
| [rosie_perception/models](rosie_perception/models/README.md) | Tracked PT/ONNX weights and model requirements |
| [rosie_perception/data](rosie_perception/data/README.md) | Runtime-data conventions; profiles/logs are not distributed |

## Environment and build

The reference deployment uses ROS 2 Humble and Python 3.10 on Pandora, with RealSense, Ultralytics, InsightFace, PyTorch and compatible inference runtimes. The documented historical environment used Ultralytics 8.4.173; tracker APIs are version-sensitive. Use a validated environment for the target architecture rather than copying another machine's virtual environment.

Vision also depends on `rosie_evidence_interfaces`, located in `home-ROSIE-interaction/ros2/rosie_evidence_interfaces`. It is needed to build/use the evidence sender even though the receiving Interaction node runs elsewhere.

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
# Activate this machine's prepared perception environment here, if applicable.
colcon build --base-paths src --packages-up-to rosie_perception --symlink-install
source install/setup.bash
```

The default detector and ReID configuration use TensorRT engines **not tracked in Git**. Prepare those engines for the deployment, or explicitly select compatible PT/ONNX/tracker alternatives before launching. InsightFace's model installation is also external. See the [model inventory](rosie_perception/models/README.md).

## Startup

```bash
ros2 launch rosie_perception perception.launch.py
```

This starts the camera, perception, person-control helper and depth publishing. It does not start Nav2 on the NUC. `camera:=false` reuses an existing camera driver. Run only one perception stack exposing the same endpoints.

The ordinary launch defaults to `navigation=false`, but includes a centering-capable person controller; this flag alone is not a universal hardware-motion isolation mechanism. Gesture-mode preview explicitly disables centering when navigation is disabled. Read the [package README](rosie_perception/README.md) before enabling movement modes.

`restaurant.launch.py` is a **motion test with simulated orders**, not the full Interaction restaurant procedure. It can repeatedly approach people and return to the initial pose while recording a fixed fictitious order.

## Integration limits

`FindObject` and `RegisterPerson` are actions, not services. `CountPeople` and `CountObject` are immediate services. The package offers a depth-based `WaitForDoorOpen`; it does not implement the Navigation IR-door action. `FocusPerson`, requested by the current Interaction Human alignment client, is absent from this interface set.

Navigation/localization, calibrated TF, model availability and compatible interfaces are prerequisites for physical tasks. Action acceptance does not establish arrival or completion.

## Contribution and licensing

Follow the [team contribution guide](https://github.com/UnipDroidians-Robotics-Team/.github/blob/main/CONTRIBUTING.md): separate branches, English commit/PR text and review before merge. Keep facial profiles and local evidence/logs out of source releases.

`rosie_perception/package.xml` declares Apache-2.0; `rosie_vision_interfaces/package.xml` still declares TODO. No repository-level LICENSE file is tracked in this checkout. Model assets have their own upstream terms; package metadata alone does not define rights for every model.
