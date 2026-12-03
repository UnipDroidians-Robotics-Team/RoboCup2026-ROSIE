# rosie_face

Code review baseline: commit `c19cc11d0b13` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

Pygame display for ROSIE's eyes, blinking and approximate mouth animation. This package renders a face; perception and speech synthesis run in separate nodes/hosts. It does not capture images/audio or publish motion commands.

## Build and run

Requirements: ROS 2 Humble, Python with Pygame, and a graphical session on the display machine. Build on that machine rather than copying another host's `build/`, `install/` or virtual environment.

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
colcon build --base-paths src --packages-select rosie_face --symlink-install
source install/setup.bash
ros2 launch rosie_face face.launch.py
```

The launch starts only `face_node`. `fullscreen:=false` opens a window; Escape or Q closes it. `params_file` selects a different configuration. If using a virtual environment, make ROS modules and Pygame available to the Python used to build and run the package.

## Inputs

| Topic | Type | Use |
| --- | --- | --- |
| `/rosie/vision/eyes_target` | `std_msgs/msg/String` (JSON) | Preferred gaze target |
| `/rosie/vision/selected_person_id` | `std_msgs/msg/Int32`, transient local | Selected-person priority |
| `/rosie/vision/persons` | `std_msgs/msg/String` (JSON) | Closest valid-distance person when there is no selection |
| `/rosie/interaction/say` | `std_msgs/msg/String` | Text for approximate mouth shapes |
| `/rosie/interaction/say_timed` | `std_msgs/msg/String` (JSON) | Timed request text and request ID |
| `/rosie/interaction/speaking` | `std_msgs/msg/Bool` | Starts/stops mouth animation |

The selected person's face is preferred; eligible head-position estimates may be used when face data is missing. Ambiguous or lost selections do not immediately switch to another person. Stale/repeated data expire and gaze eventually returns to center.

Freshness uses local monotonic receipt time and message timestamp progression. The first packet's absolute network delay cannot be inferred without synchronized clocks. `require_synchronized_clock=true` additionally checks absolute ROS timestamps and requires clock synchronization.

Text alone does not animate speaking. The TTS boolean covers synthesis and playback, so this is approximate animation, not phoneme-accurate lip synchronization. With speaking active but no text, a generic shape sequence is used.

## Configuration

[config/face.yaml](config/face.yaml) controls window size, 30 FPS rendering, gaze smoothing, blinking, timeout handling, topic names and scale. `face_scale=2.0` is supported up to that maximum. `invert_gaze_x` and `invert_gaze_y` must match the display/camera orientation. Fullscreen uses the display's native resolution.

Use the same ROS domain/network as the publishers. The face does not start the perception follower or select a person itself. Older `/udh1_hri/*` and external phoneme publishers are not required.

## Tests

From the workspace root:

```bash
python3 -B -m unittest discover \
  -s src/home-ROSIE-interaction/ros2/rosie_face/test -p 'test_*.py' -v
```

`test/probe_face_ros.py` exercises ROS transport with a dummy SDL display in an isolated domain. Its results do not validate the physical screen, camera orientation or Raspberry Pi performance. The package manifest declares MIT and retains the original UDH1 drawing credits.
