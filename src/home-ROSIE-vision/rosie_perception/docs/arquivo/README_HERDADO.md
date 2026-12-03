# Archived perception documentation

Code review baseline: commit `579636669125` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

This directory marks documentation inherited from the earlier `vision_teste` implementation. It is historical material, not the current installation or API guide.

Use the current [rosie_perception README](../../README.md) and [repository README](../../../README.md) for startup and integration. The old README text remains available in the repository's Git history.

## Changes that invalidate old examples

| Historical reference | Current source |
| --- | --- |
| Package name `vision_teste` | `rosie_perception` |
| Default nano ONNX ReID | Medium TensorRT ReID configured; engine is external |
| Main PT detector plus custom detector always active | TensorRT main detector; custom detector disabled by default |
| Text commands and result topics | ROS actions/services; old command topics removed |
| `FindObject`/`RegisterPerson` service examples | Action-only endpoints |
| One-command Gazebo integration from old workspaces | Historical Bringup simulator launches absent from the local repository set |

## Supporting historical notes

- [Following](../SEGUIMENTO.md)
- [Identity and tracking](../IDENTIDADE_E_TRACKING.md)
- [Camera calibration](../CALIBRACAO_CAMERA.md)
- [Validation](../VALIDACAO.md)
- [Training](../TREINAMENTO.md)
- [Analysis and changes](../ANALISE_E_ALTERACOES.md)

Those files retain their original scope and results. They were not updated in this README-only revision. Treat their test counts, machine paths and API examples as historical until checked against the current code.
