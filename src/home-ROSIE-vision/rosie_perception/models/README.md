# Perception models

Code review baseline: commit `579636669125` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

Model assets and source defaults for `rosie_perception`. CMake installs the files present in this directory into `share/rosie_perception/models`; installation does not generate missing engines or supply the external InsightFace model cache.

## Tracked assets versus generated engines

| File | Tracked here | Role |
| --- | --- | --- |
| `yolo26l.pt` | Yes | Main detector weights / TensorRT export input |
| `best.pt` | Yes | Additional custom detector, disabled by default |
| `yolo26s.pt` | Yes | Restaurant-test detector default |
| `yolo26n-pose.pt` | Yes | Optional 17-keypoint person pose |
| `yolo26m-reid.onnx` | Yes | Medium body ReID export input / ONNX alternative |
| `yolo26n-reid.onnx` | Yes | Earlier nano body ReID alternative |
| `yolo26l.engine` | No | Default main detector engine in the launch/config |
| `yolo26m-reid.engine` | No | Default ReID engine in `botsort_rosie.yaml` |

The default model is **not** the tracked `.pt` file, and the default ReID model is **not** the nano ONNX file. A fresh checkout therefore needs model configuration or generated engines before default startup.

## Deployment choices

Prepare TensorRT engines on a compatible target runtime/GPU, or explicitly choose alternatives. Engine compatibility must be checked after runtime/hardware changes. Historical references to `build_yolo_tensorrt.sh` and `build_reid_tensorrt.sh` describe scripts outside this repository; they are not shipped installers.

`model:=yolo26l.pt` selects the tracked detector but does not change the tracker model. For a tracked configuration without ReID, use the supplied ByteTrack configuration explicitly:

```bash
ros2 launch rosie_perception perception.launch.py model:=yolo26l.pt \
  tracker:="$(ros2 pkg prefix --share rosie_perception)/config/bytetrack_rosie.yaml"
```

This still requires a compatible detection runtime, camera stack and face model unless face identity is disabled. To keep BoT-SORT with ONNX ReID, supply a tracker YAML pointing to the intended ONNX file, using a path that resolves correctly from that configuration.

`custom_model:=best.pt` enables the additional detector. `enable_pose:=true` loads the pose model; gesture modes also enable pose. Neither body ReID nor pose assigns registered facial identity.

## Asset origins and reproducibility

YOLO/ReID/pose weights derive from Ultralytics assets; `best.pt` is the team's custom detector. Record the exact files/checksums and runtime versions used for a deployment. The former README's download dates and GPU timings were historical environment notes, not verification performed in this review.

Review upstream model terms separately from the package's code license. Face identity uses InsightFace `buffalo_m` through an external model installation. See the [package README](../README.md) for current configuration.
