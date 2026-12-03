# rosie_evidence_interfaces

Code review baseline: commit `c19cc11d0b13` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

Standalone ROS 2 Humble service definition for annotated JPEG evidence. Build this package on both the Vision sender and Interaction receiver hosts. Images travel through ROS/DDS; a shared filesystem is not required.

Service name: `/rosie/interaction/submit_evidence`

Type: `rosie_evidence_interfaces/srv/SubmitEvidence`

## Request and response

| Request field | Meaning |
| --- | --- |
| `evidence_id` | Unique image identifier; reuse it on retries |
| `kind` | `person` or `object` |
| `label` | Human-readable description |
| `annotated` | Whether boxes and labels are already drawn; the receiver requires annotated evidence |
| `names`, `classes`, `ids` | Optional parallel string arrays, with identical lengths |
| `image` | `sensor_msgs/CompressedImage` containing JPEG bytes |

The response contains `success` and `message`. Use `image.format="jpeg"` or a compatible ROS compressed JPEG format string. The Interaction receiver validates JPEG data, limits payloads to 4 MiB and deduplicates `evidence_id` within its session. A successful reply indicates persistence by that receiver, not completion of a physical task. Prefer smaller JPEGs for LAN transfer.

The exact wire schema is [SubmitEvidence.srv](srv/SubmitEvidence.srv); validation/storage behavior is implemented in `rosie_interaction`, not in this interface-only package.

## Build

This package lives at `home-ROSIE-interaction/ros2/rosie_evidence_interfaces`. Vision needs this package's generated interface, not a running Interaction process on the Vision host. The receiving Interaction service must be reachable on the ROS network.

From the workspace root:

```bash
source /opt/ros/humble/setup.bash
colcon build --packages-select rosie_evidence_interfaces --symlink-install
source install/setup.bash
ros2 interface show rosie_evidence_interfaces/srv/SubmitEvidence
```

Use identical schema revisions on both hosts. Retry failed transfers with the same image ID to avoid duplicate evidence. See the [main README](../../README.md) for report storage and receiver startup. The package manifest declares MIT.
