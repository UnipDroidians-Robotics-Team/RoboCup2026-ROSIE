# rosie_perception

Code review baseline: commit `579636669125` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

ROSIE perception package: detection, facial identity, tracking, optional pose, depth and ROS task endpoints. See the [repository README](../README.md) for build requirements.

## Current defaults

Defaults come from [perception.launch.py](launch/perception.launch.py), [perception.yaml](config/perception.yaml) and [botsort_rosie.yaml](config/botsort_rosie.yaml).

| Setting | Current source default |
| --- | --- |
| Main detector | `models/yolo26l.engine` |
| Additional detector | Disabled (`custom_model` is empty); `best.pt` remains available |
| Tracker | BoT-SORT; person ReID uses `models/yolo26m-reid.engine` |
| Face identity | Enabled, InsightFace `buffalo_m` |
| Pose | Disabled; `yolo26n-pose.pt`, maximum 5 Hz when enabled |
| Camera | Started; RGB `1280x720x15`, aligned depth `640x480x15` |
| Navigation | Disabled unless a hand-gesture mode enables it or it is explicitly requested |
| Navigation depth | Enabled |
| Annotated image | Disabled (`publish_image=false`) |
| Evidence/logging | Enabled |
| Door observer | Disabled |

The TensorRT engines are local generated assets and are not included in the tracked model set. Selecting a PT detector alone does not replace the ReID engine. See [models/README.md](models/README.md) for alternatives. Face identity is distinct from body ReID: body embeddings associate tracks, not registered names.

## Launches

```bash
ros2 launch rosie_perception perception.launch.py
```

Source the ROS installation, prepared Python environment and workspace first. Set `camera:=false` if the camera driver is already running. Configure `data_dir` when runtime data should live outside the installed package. Use one perception stack per set of endpoints.

| Launch | Purpose |
| --- | --- |
| `perception.launch.py` | Camera, perception, person-control helper and optional depth/door components |
| `depth_navigation.launch.py` | Camera/depth path for navigation |
| `manipulation_depth.launch.py` | Lightweight point cloud for arm manipulation; expects camera inputs |
| `restaurant.launch.py` | Continuous approach/return test with simulated orders |

Nav2 and localization must already run elsewhere for navigation-enabled person tasks. The ordinary follower can use centering even with `navigation=false`; do not use that flag as general motion isolation.

## ROS interfaces

### Actions

All types below belong to `rosie_vision_interfaces/action`.

| Endpoint | Type | Completion |
| --- | --- | --- |
| `/rosie/person/register` | `RegisterPerson` | Facial profile saved, or failure/cancellation |
| `/rosie/vision/find_object` | `FindObject` | Object found in a recent frame, or failure/cancellation |
| `/rosie/vision/approach_raised_hand` | `ApproachRaisedHand` | Current Nav2 target succeeds and control ends, or failure |
| `/rosie/vision/approach_person` | `ApproachPerson` | Finite approach to the selected person |
| `/rosie/vision/follow_person` | `FollowPerson` | Continuous following until cancellation, failure or timeout |
| `/rosie/vision/wait_for_door_open` | `WaitForDoorOpen` | Depth-based opening observation; enabled with `door=true` |

`FocusPerson` is not defined in this checkout. The door action is not the missing Navigation IR-door contract expected by Interaction's inspection requester.

### Services and topics

| Endpoint | Type / role |
| --- | --- |
| `/rosie/vision/count_people` | `rosie_vision_interfaces/srv/CountPeople` |
| `/rosie/vision/count_object` | `rosie_vision_interfaces/srv/CountObject` |
| `/rosie/vision/follow_person` | Legacy `rosie_vision_interfaces/srv/FollowPerson`; acceptance only |
| `/rosie/vision/stop_following` | `rosie_vision_interfaces/srv/StopFollowing` |
| `/rosie/vision/arm_raised_hand` | `std_srvs/srv/Trigger`, when the gesture mode is active |
| `/rosie/vision/persons`, `/objects`, `/detections`, `/poses` | JSON in `std_msgs/msg/String`, under `/rosie/vision/` |
| `/rosie/vision/image` | `sensor_msgs/msg/Image` |
| `/rosie/vision/selected_person_id` | `std_msgs/msg/Int32` |
| `/rosie/vision/eyes_target` | JSON gaze target for the face |

`FindObject` and `RegisterPerson` are exposed only as actions. The previous text-command topic and its result topic were removed. A legacy follow-service success means acceptance, not completion. Action and service endpoints with the same base name coexist through ROS action-specific transport names.

## Query objects and register people

These examples require the perception server to be active:

```bash
ros2 action send_goal --feedback /rosie/vision/find_object \
  rosie_vision_interfaces/action/FindObject \
  '{query: bottle, min_confidence: 0.5, timeout_seconds: 5.0}'
ros2 service call /rosie/vision/count_object \
  rosie_vision_interfaces/srv/CountObject '{query: bottle, min_confidence: 0.5}'
```

`FindObject` observes the scene without commanding base motion. `CountObject` is an immediate query: a valid frame with no matching object can return a successful zero count; stale/invalid input is a failure. Query freshness defaults to two seconds, including camera/inference age.

Registration persists a facial profile:

```bash
ros2 action send_goal --feedback /rosie/person/register \
  rosie_vision_interfaces/action/RegisterPerson \
  '{name: "Guest", track_id: -1, timeout_seconds: 60.0}'
```

`track_id<=0` selects an eligible nearby person. Cancellation can be refused after atomic profile saving starts. A `SAVE_TIMEOUT_UNKNOWN` result means saving may still finish; inspect the profile before repeating.

## Gesture following and finite approach

Gesture following selects a body track after a single person holds a wrist above the corresponding shoulder. It does not require a registered face. Multiple candidates delay selection; losing/ambiguously tracking the target stops navigation rather than choosing another person automatically.

To preview gesture selection with navigation and gesture centering disabled:

```bash
ros2 launch rosie_perception perception.launch.py \
  follow_raised_hand:=true navigation:=false publish_image:=true
```

With Nav2 ready, `follow_raised_hand=true` without that override enables continuous movement. `approach_raised_hand=true` instead sends one finite approach automatically during launch. Do not combine the two modes.

To expose approach actions without automatically requesting an approach:

```bash
ros2 launch rosie_perception perception.launch.py \
  enable_pose:=true navigation:=true publish_image:=true
```

Then a client can send `ApproachRaisedHand`. Arrival is based on the **current Nav2 goal's successful result**, not a fresh independent distance measurement. The requested distance sets the target offset; `tolerance` remains in the interface but does not decide arrival. Following never completes merely because the robot is close.

Check both action status and result success. `STOP_UNCONFIRMED` blocks new movement requests in the node until the situation is verified. Requesting cancellation or closing a client terminal is not proof of physical stop. `StopFollowing` disarms continuous gesture following; rearming requires the appropriate Trigger service or restart.

## Restaurant test

```bash
ros2 launch rosie_perception restaurant.launch.py
```

This launches perception and a coordinator that approaches a raised hand, waits five seconds to simulate an order, then returns to the initial `map → base_link` pose. The default detector is `yolo26s.pt`; pose and navigation are enabled. The cycle repeats without a client limit until cancellation/failure.

**Movement is real when connected to the robot; orders are fictitious.** It does not listen to customers, call Qwen or submit orders to Interaction. Logs go to `~/.local/share/rosie_restaurant_test/`. Do not run a second movement coordinator alongside this test. The separate `restaurant_test` executable offers finite-client options for an already-running perception stack.

## Depth and evidence

Navigation depth publishes `/rosie/navigation/depth/points` independently of detector inference and `/rosie/navigation/depth/classified` with temporal classification evidence. Bringup's depth memory consumes these streams. Camera TF, synchronized measurement association and fresh inputs are required; detector misses can still misclassify people as static geometry.

Arm depth is published as `/rosie/manipulation/depth/points`. Check camera/base calibration before using it for grasp planning.

Saved JPEGs can be sent to `/rosie/interaction/submit_evidence` using the shared `rosie_evidence_interfaces` package. Local data and recording rules are documented in [data/README.md](data/README.md); transfer details are in [INTEGRACAO_INTERACTION.md](docs/INTEGRACAO_INTERACTION.md).

## Tests and additional documentation

From this package directory with its Python dependencies installed:

```bash
python3 -B -m unittest discover -s test -v
```

Some tests use real model runtimes; ROS probes have separate isolated-domain requirements. They do not establish physical navigation or camera performance. Historical GPU benchmarks and test counts apply only to their recorded environment, not this documentation revision.

- [Tracking and identity](docs/IDENTIDADE_E_TRACKING.md)
- [Following](docs/SEGUIMENTO.md)
- [Camera calibration](docs/CALIBRACAO_CAMERA.md)
- [Validation notes](docs/VALIDACAO.md)
- [Archived documentation index](docs/arquivo/README_HERDADO.md)

These supporting documents were not revised with this README; check source/configuration when historical details disagree.
