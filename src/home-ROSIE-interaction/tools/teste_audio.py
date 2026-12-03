import pyaudio
import audioop

DEVICE_INDEX = 5
CHUNK = 1024
RATE = 16000

p = pyaudio.PyAudio()

stream = p.open(
    format=pyaudio.paInt16,
    channels=1,
    rate=RATE,
    input=True,
    input_device_index=DEVICE_INDEX,
    frames_per_buffer=CHUNK
)

print("[MIC] Monitorando volume... CTRL+C para sair")

try:
    while True:
        data = stream.read(CHUNK, exception_on_overflow=False)
        rms = audioop.rms(data, 2)

        barras = int(min(rms / 100, 50))
        print(f"\r[MIC] RMS={rms:5d} " + "█" * barras + " " * (50 - barras), end="")
except KeyboardInterrupt:
    print("\n[MIC] Fim.")
finally:
    stream.stop_stream()
    stream.close()
    p.terminate()
