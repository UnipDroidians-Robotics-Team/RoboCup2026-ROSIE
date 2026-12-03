# ROSIE Interaction

## Description

Speech input, intent handling, task coordination and spoken responses for ROSIE. Physical execution is delegated to Navigation, Vision and Manipulation through their ROS interfaces.

Code review baseline: commit `c19cc11d0b13` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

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

ROS 2 Humble, Python 3.10, Silero ONNX, whisper.cpp, Qwen3 through llama.cpp, Piper, SQLite, Pillow and ReportLab.

## Repository structure

```text
ros2/
├── interaction_pkg/           # rosie_interaction: speech, procedures and reports
├── rosie_evidence_interfaces/ # JPEG evidence service shared with Vision
└── rosie_face/                # Pygame display; separate executable/host
docs/                         # operational notes and historical checkpoints
tools/                        # model, evaluation and report utilities
external/                     # local dependencies/models; not shipped in Git
```

See the [workspace guide](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-guide) before integration.

## Current procedure scope

The procedure registry is [procedure_activation.py](ros2/interaction_pkg/rosie_interaction/procedure_activation.py). Registration means a procedure can be selected; it does not establish availability of all its external servers.

| Procedure | Implemented scope / dependency |
| --- | --- |
| `human`, `human_assisted` | Prepare at `human`, receive two guests through `Reception` and `TvRoom`, and finish after introductions. Bag/host-following phases are not part of the active flow |
| `gpsr` | Listen, interpret with Qwen and explain a grounded plan; not a general physical plan executor |
| `pick_and_place`, `laundry` | Arrival at the configured location |
| `security_inspection` | Door-conditioned entry, inspection and authorized exit; depends on the Navigation door contract |
| `personal_recognition` | Registration, waiting, turning, recognition/counting and evidence, subject to external capabilities |
| `navigation_follow` | Waypoint navigation and person following |
| `object_manipulation`, `object_recognition` | Object/evidence workflows; physical stages depend on compatible interfaces |
| `restaurant`, `restaurant_assisted` | Approach, order handling, location registration and configured transport mode |
| `verbal_interaction` | Six-question verbal session and reporting |

The Human preparation wait is ten seconds **after arrival** at `human`. Locations must exist in the active semantic map before starting. Older development checkpoints remain in `docs/`; they are historical evidence, not the current entry point.

## Cross-module limitations in this checkout set

- Navigation defines `NavigateToLocation` but lacks its custom server. Interaction can use `ResolveLocation` followed by Nav2 `NavigateToPose`; the interface package must still be built/importable.
- Navigation lacks `WaitForDoorOpen`, `object_memory` and `object_navigator`. Vision's depth-based door action is a different contract from the IR-door request.
- The Human alignment client expects `rosie_vision_interfaces/action/FocusPerson`, absent from the local Vision interface package. Do not treat the full Human procedure as deployable from these checkouts alone.
- Manipulation removed `PickAndPlace` and `PickAndPlaceMany`. Its current `PlaceObject` server accepts only `table` or an empty target, not `person` or `tray_point_N`. Older Interaction paths depending on those contracts need integration work.

An accepted request or a generated spoken response is not evidence that an action completed. Inspect terminal action status, result fields and runtime availability.

## Build

For an integrated workspace with the module interface packages present:

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
colcon build --base-paths src --packages-up-to rosie_interaction --symlink-install
source install/setup.bash
```

The manifest declares Vision, Manipulation and Map interfaces, as well as Nav2 behavior/lifecycle packages. Pure Python tests can exercise many components without these servers, but that does not make the full voice launch independent of its ROS dependencies.

The face is built separately with `--packages-select rosie_face`. See its [README](ros2/rosie_face/README.md). Build `rosie_evidence_interfaces` on both Vision and Interaction hosts.

## Speech deployment

```text
NUC microphone → Silero VAD → HTTP Whisper on Pandora → Interaction/Qwen
                                                       ↓
                                           ROS requests and Piper on NUC
```

| Launch | Responsibility |
| --- | --- |
| `interaction_nuc.launch.py` | TTS, Interaction, Silero capture and two Nav2 scan behavior servers |
| `interaction_nuc_emeet.launch.py` | Same stack with an EMEET PulseAudio source and independent YAMNet doorbell processing enabled by default |
| `interaction_pandora.launch.py` | Whisper HTTP server; optionally Qwen HTTP server; no microphone, TTS or perception |
| `interaction.launch.py`, `interaction_vad.launch.py` | Compatibility wrappers around `interaction_nuc.launch.py` |

The scan servers do not move automatically, but require Nav2 packages and appropriate costmap/TF inputs when used. The voice launches do not start the base, general navigation, camera or face.

### External files

The repository does not distribute voice/LLM model weights, compiled inference servers or virtual environments. Prepare the following paths, or override them with environment variables:

| Variable | Default / expected file |
| --- | --- |
| `ROSIE_VAD_PYTHON` | `~/ROSIE/src/home-ROSIE-interaction/external/rosie-vad/venv/bin/python` |
| `ROSIE_SILERO_MODEL` | `external/rosie-vad/models/silero_vad_v6.2.1.onnx` under the Interaction repository |
| `ROSIE_TTS_PYTHON` | `external/rosie-tts/venv/bin/python` under the same repository |
| `ROSIE_TTS_VOICE` | `external/rosie-tts/voices/en_US-amy-medium.onnx`, with its `.onnx.json` companion |
| `ROSIE_WHISPER_DIR` | Required on the inference host; must contain `build/bin/whisper-server` |
| `ROSIE_WHISPER_MODEL` | Pandora launch fallback: `ggml-small.en.bin` under the server's `models/` |
| `ROSIE_LLAMA_DIR` | Required on the Qwen host; must contain `build/bin/llama-server` |
| `ROSIE_QWEN_MODEL` | `Qwen3-1.7B-Q4_K_M.gguf` under the server's `models/` |

Whisper `base.en` appears in earlier team decisions; the current Pandora source fallback is `small.en`. Set `ROSIE_WHISPER_MODEL` explicitly to the model validated for the deployment. The environment on the server host determines the actual model, not the filename configured on the client.

On the NUC, prepare the VAD and TTS runtimes. This creates Python environments; the model files must still be supplied separately:

```bash
REPO="$HOME/ROSIE/src/home-ROSIE-interaction"
mkdir -p "$REPO/external/rosie-vad/models" \
  "$REPO/external/rosie-tts/voices" "$REPO/external/rosie-tts/samples"
python3 -m venv --system-site-packages "$REPO/external/rosie-vad/venv"
"$REPO/external/rosie-vad/venv/bin/python" -m pip install 'numpy==1.26.4' 'onnxruntime==1.23.2' requests
python3 -m venv "$REPO/external/rosie-tts/venv"
"$REPO/external/rosie-tts/venv/bin/python" -m pip install piper-tts
```

The NumPy/ONNX Runtime pins above come from the documented NUC CPU setup; they are not a lockfile for the full deployment or a Pandora GPU installation. Use the team's validated dependency versions when reproducing an existing robot. The VAD Python must import ROS modules from the sourced environment. The NUC also needs ALSA playback tools, PulseAudio capture tools for the default backend, Pillow and ReportLab. The EMEET doorbell branch needs its own model/runtime; see [DOORBELL.md](docs/DOORBELL.md).

On Pandora, use compatible whisper.cpp and llama.cpp builds with CUDA for GPU inference. The NUC does not need a local Whisper build. A local Qwen installation is needed only with `ROSIE_QWEN_ON=nuc`.

### Start the inference host

In a sourced Pandora workspace, set paths to existing server installations. This example uses `~/Rosie`; adjust it to the machine:

```bash
source /opt/ros/humble/setup.bash
source "$HOME/Rosie/install/setup.bash"
export ROSIE_WHISPER_DIR="$HOME/Rosie/src/home-ROSIE-interaction/external/whisper.cpp"
export ROSIE_LLAMA_DIR="$HOME/Rosie/src/home-ROSIE-interaction/external/llama.cpp"
export ROSIE_WHISPER_MODEL="ggml-small.en.bin"  # select the installed, validated model
export ROSIE_QWEN_MODEL="Qwen3-1.7B-Q4_K_M.gguf"
export ROSIE_QWEN_ON=pandora
ros2 launch rosie_interaction interaction_pandora.launch.py
```

**Set `ROSIE_QWEN_ON=pandora` explicitly on both hosts.** The NUC launch defaults to remote Qwen, while the Pandora launch defaults to `nuc` and would otherwise start Whisper only. Ports default to 8091 (Whisper) and 8080 (Qwen); `ROSIE_WHISPER_SERVER_PORT` and `ROSIE_QWEN_SERVER_PORT` override them. `ROSIE_SERVER_BIND_HOST` controls the server bind address (default `0.0.0.0`).

### Start capture and Interaction on the NUC

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=10
export ROS_LOCALHOST_ONLY=0
export ROSIE_QWEN_ON=pandora
export ROSIE_PANDORA_HOST=192.168.0.30
ros2 launch rosie_interaction interaction_nuc.launch.py
```

Use `interaction_nuc_emeet.launch.py` instead for the EMEET profile. `ROSIE_EMEET_SOURCE` overrides its device-specific PulseAudio source. The regular profile uses `ROSIE_MIC_BACKEND` (default `pulse`) and can use `ROSIE_PULSE_SOURCE`. Do not start both capture launches together.

The NUC constructs its Whisper URL from host/port and does not start or restart Pandora remotely. The launch enables persistent Piper, with fallback if the worker cannot start. `ROSIE_RESTAURANT_PARAMS` and `ROSIE_HUMAN_PARAMS` select task-specific YAML files; defaults are not arena configuration.

For isolated ROS tests, set localhost/domain appropriately. This isolates ROS traffic only: the voice launch still makes HTTP requests to the configured inference host. There is no automatic offline-PC profile that starts Whisper locally.

## Speech and evidence interfaces

| Interface | Type / purpose |
| --- | --- |
| `/rosie/interaction/transcript` | `std_msgs/msg/String`, transcription |
| `/rosie/interaction/text` | `std_msgs/msg/String`, accepted input |
| `/rosie/interaction/say` | `std_msgs/msg/String`, speech request |
| `/rosie/interaction/say_timed` | `std_msgs/msg/String`, JSON speech request with ID |
| `/rosie/interaction/speaking` | `std_msgs/msg/Bool`, synthesis/playback activity |
| `/rosie/interaction/speech_finished` | `std_msgs/msg/String`, speech completion event |
| `/rosie/interaction/submit_evidence` | `rosie_evidence_interfaces/srv/SubmitEvidence` |
| `/rosie/interaction/export_reports` | `std_srvs/srv/Trigger` |

Procedures can be selected by recognized start commands or `/rosie/interaction/start_<procedure>` Trigger services. Starting a procedure can initiate physical requests when servers are available.

Reports are generated for completed executions with recorded activity; interrupted/failed executions can produce partial reports. Selecting a task alone does not establish activity or physical success. Default official PDFs go to the XDG Desktop's `ROSIE PDFs Oficiais/`; SQLite, images and diagnostics use `~/.local/share/rosie_interaction/reports/`. `ROSIE_REPORT_DIR` and `ROSIE_OFFICIAL_REPORT_DIR` override storage. Read [the evidence contract](ros2/rosie_evidence_interfaces/README.md) before integrating a sender.

## Tests and documentation

Pure Interaction unit tests, from this repository root:

```bash
env -u ROSIE_STT_COOLDOWN_SECONDS -u ROSIE_STT_VERBAL_COOLDOWN_SECONDS \
  PYTHONPATH=ros2/interaction_pkg python3 -B -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

These tests do not validate microphone acoustics, deployed models, hardware or complete cross-module procedures. Historical test counts in `docs/` refer to their recorded versions.

- [Human task](docs/HUMAN_TASK.md)
- [Safety inspection](docs/SAFETY_INSPECTION.md)
- [Doorbell processing](docs/DOORBELL.md)
- [Model inventory](docs/models/README.md)
- [Face package](ros2/rosie_face/README.md)

## Contribution and license

Follow the [team contribution guide](https://github.com/UnipDroidians-Robotics-Team/.github/blob/main/CONTRIBUTING.md): separate branch, English commits/PRs and review before merge. See [LICENSE](LICENSE). `rosie_interaction` still has TODO license metadata in its package/setup files; the evidence and face manifests declare MIT.
