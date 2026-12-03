import serial
import time

# ============================================================
# CONFIG
# ============================================================

PORTA = "/dev/ttyACM0"       # ajuste para sua porta
BAUDRATE = 115200

# ============================================================
# SERIAL
# ============================================================

ser = serial.Serial(PORTA, BAUDRATE)

time.sleep(2)  # espera Arduino reiniciar

# ============================================================
# LOOP
# ============================================================

while True:

    vel_linear  = 0.1   # m/s
    vel_angular = 0.0  # rad/s

    mensagem = f"{vel_linear:.4f},{vel_angular:.4f}\n"

    ser.write(mensagem.encode())

    #print("Enviado:", mensagem.strip())

    time.sleep(0.1)
