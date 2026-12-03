/*
 * Arduino CAN bridge - SOMENTE controle dos motores (sem decisao de seguranca)
 *
 * Recebe via serial (do ROS):  "vel_lin,vel_ang\n"   <- ja saturada/segura pelo ROS
 * Converte para rpm de cada roda e envia por CAN (comando 0xA2, speed closed-loop).
 * Le o feedback de velocidade dos motores e devolve por serial: "v,w\n" (medidos).
 *
 * A integracao da pose (x,y,theta) e' feita no ROS, que tem clock confiavel.
 * Aqui so' calculamos v e w instantaneos -> Arduino fica burro e simples.
 */
#include <SPI.h>
#include <mcp2515.h>

MCP2515 mcp2515(9);

struct can_frame txMsg;
struct can_frame rxMsg;

// ---- Geometria ----
const float DIAMETRO_RODA = 0.150f;   // m
const float DIST_CENTROS  = 0.280f;   // m (track width)

// ---- Saturacao de firmware (redundancia; o limite "de verdade" e' no ROS) ----
const float RPM_MAX = 25.0f;          // rpm de roda; ajuste ao seu motor/reducao

// ---- IDs CAN ----
const uint16_t ID_DIR = 0x141;        // motor direito  (+ = pra frente)
const uint16_t ID_ESQ = 0x142;        // motor esquerdo (- = pra frente)

// setpoints (rpm de roda)
float set_rpm_dir = 0.0f;
float set_rpm_esq = 0.0f;

// medidos (rpm de roda)
float meas_rpm_dir = 0.0f;
float meas_rpm_esq = 0.0f;

// ---- timing ----
unsigned long t_motor = 0;
unsigned long t_tx    = 0;
const unsigned long PERIODO_MOTOR = 5;    // ms -> alterna o envio entre os 2 motores
const unsigned long PERIODO_TX    = 40;   // ms -> ~25 Hz de odometria pro ROS

bool alterna = false;

// ---- parser serial nao-bloqueante (sem String, evita fragmentar o heap) ----
char rxBuf[32];
uint8_t rxIdx = 0;

void setup() {
  Serial.begin(115200);

  txMsg.can_dlc = 8;
  txMsg.data[0] = 0xA2;                 // speed closed-loop control
  for (uint8_t i = 1; i < 8; i++) txMsg.data[i] = 0x00;

  mcp2515.reset();
  mcp2515.setBitrate(CAN_1000KBPS, MCP_8MHZ);
  mcp2515.setNormalMode();

  delay(100);
}

void loop() {
  lerSerial();    // atualiza set_rpm_* quando chega "vel_lin,vel_ang"
  lerCAN();       // atualiza meas_rpm_* com o feedback dos motores

  unsigned long agora = millis();

  if (agora - t_motor >= PERIODO_MOTOR) {
    t_motor = agora;
    if (alterna) enviaRpm(set_rpm_dir, ID_DIR);
    else         enviaRpm(set_rpm_esq, ID_ESQ);
    alterna = !alterna;
  }

  if (agora - t_tx >= PERIODO_TX) {
    t_tx = agora;
    enviaOdometria();
  }
}

void setVelocidades(float vel_lin, float vel_ang) {
  // cinematica inversa (rpm de roda). 19.0986 = 60/pi
  // a roda esquerda usa -vel_lin porque "pra frente" no motor esquerdo e' negativo
  set_rpm_dir = (19.0986f / DIAMETRO_RODA) * ( vel_lin + (DIST_CENTROS / 2.0f) * vel_ang);
  set_rpm_esq = (19.0986f / DIAMETRO_RODA) * (-vel_lin + (DIST_CENTROS / 2.0f) * vel_ang);
}

void enviaRpm(float rpm, uint16_t id) {
  txMsg.can_id = id;
  rpm = constrain(rpm, -RPM_MAX, RPM_MAX);
  // rpm de roda -> LSB do comando (fator 3600 ja inclui a reducao 6:1 do seu motor)
  long acc = (long)(rpm * 3600.0f);
  txMsg.data[4] =  acc        & 0xFF;
  txMsg.data[5] = (acc >> 8)  & 0xFF;
  txMsg.data[6] = (acc >> 16) & 0xFF;
  txMsg.data[7] = (acc >> 24) & 0xFF;
  mcp2515.sendMessage(&txMsg);
}

void lerCAN() {
  if (mcp2515.readMessage(&rxMsg) != MCP2515::ERROR_OK) return;
  if (rxMsg.data[0] != 0xA2) return;                       // so' respostas de speed control

  // IMPORTANTE: speed e' int16 COM SINAL. Sem o cast, vel negativa virava numero gigante.
  int16_t dps = (int16_t)((rxMsg.data[5] << 8) | rxMsg.data[4]);
  float rpm_roda = dps / 36.0f;                            // dps(motor)->rpm(roda), reducao 6:1

  if      (rxMsg.can_id == ID_DIR) meas_rpm_dir = rpm_roda;
  else if (rxMsg.can_id == ID_ESQ) meas_rpm_esq = rpm_roda;
}

void enviaOdometria() {
  // cinematica direta -> v, w instantaneos medidos
  float wheel_dir = meas_rpm_dir * (PI / 30.0f) * (DIAMETRO_RODA / 2.0f); // m/s (conv. motor)
  float wheel_esq = meas_rpm_esq * (PI / 30.0f) * (DIAMETRO_RODA / 2.0f); // m/s (conv. motor)
  float v = (wheel_dir - wheel_esq) / 2.0f;
  float w = (wheel_dir + wheel_esq) / DIST_CENTROS;
  Serial.print(v, 4);
  Serial.print(',');
  Serial.println(w, 4);
}

void lerSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      rxBuf[rxIdx] = '\0';
      char *virg = strchr(rxBuf, ',');
      if (virg) {
        *virg = '\0';
        float vl = atof(rxBuf);
        float va = atof(virg + 1);
        setVelocidades(vl, va);
      }
      rxIdx = 0;
    } else if (rxIdx < sizeof(rxBuf) - 1) {
      rxBuf[rxIdx++] = c;
    }
  }
}