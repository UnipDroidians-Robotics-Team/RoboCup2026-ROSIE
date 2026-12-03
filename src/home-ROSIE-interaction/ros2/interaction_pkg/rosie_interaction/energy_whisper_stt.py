"""Second microphone backend; no Silero/ONNX model is loaded."""
from .silero_whisper_stt import rosie_listen_to_microphone


def listen(on_transcription):
    return rosie_listen_to_microphone(on_transcription, detector="energy")


def main():
    from . import stt_node
    print("[ROSIE] Energy/silence segmentation + remote Whisper + STTNode", flush=True)
    stt_node.main(listening_backend=listen)


if __name__ == "__main__":
    main()
