# Speech and language models

Code review baseline: commit `c19cc11d0b13` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

Model/runtime inventory for the current launch files. These assets are external dependencies and are not provided by this directory.

| Component | Source default | Host |
| --- | --- | --- |
| Silero VAD | `silero_vad_v6.2.1.onnx` | Capture host / NUC |
| Whisper | `ggml-small.en.bin` fallback in `interaction_pandora.launch.py` | Pandora |
| Qwen | `Qwen3-1.7B-Q4_K_M.gguf` | Pandora with `ROSIE_QWEN_ON=pandora`; optionally NUC |
| Piper | `en_US-amy-medium.onnx` plus `.onnx.json` | NUC |
| YAMNet | Separate doorbell model/runtime | EMEET capture profile; see [DOORBELL.md](../DOORBELL.md) |

See the [main README](../../README.md) for installation paths, overrides and host startup. Set model names on the host actually running the inference server. Changing the NUC's Qwen/Whisper filename variables does not replace remote weights.

Earlier team context selected Whisper `base.en`; the current Pandora launch's fallback is `small.en`. Neither a historical note nor a source default proves which file was loaded during the competition. Preserve the deployment's validated model and record its checksum/version when reproducing it.

`tools/install_qwen4b.sh` targets an earlier 4B model; it is not an installer for the current 1.7B default. Vosk `vosk-model-small-pt-0.3` belongs to older experiments and is not used by the current Silero/Whisper launches.
