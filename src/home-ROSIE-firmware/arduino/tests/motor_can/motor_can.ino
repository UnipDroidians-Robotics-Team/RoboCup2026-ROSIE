// Codigo do Arduino conectado ao módulo CAN

#include <SPI.h>
#include <mcp2515.h>

struct can_frame canMsg1; // velocidade

struct can_frame canMsgReceive; // Receber mensagem CAN

long rpm_max = 120;

MCP2515 mcp2515(10);

unsigned long tAtual = 0;

int vel_m1 = 0;
int vel_m2 = 0;

int tempo = 100;

int dps_lido = 0;
float rpm_lido = 0;

int tarefa = 0;

void setup() {

  canMsg1.can_id  = 0x141;
  canMsg1.can_dlc = 8;
  canMsg1.data[0] = 0xA2;
  canMsg1.data[1] = 0x00;
  canMsg1.data[2] = 0x00;
  canMsg1.data[3] = 0x00;
  canMsg1.data[4] = 0x00;
  canMsg1.data[5] = 0x00;
  canMsg1.data[6] = 0x00;
  canMsg1.data[7] = 0x00;

  mcp2515.reset();
  mcp2515.setBitrate(CAN_1000KBPS, MCP_8MHZ);
  mcp2515.setNormalMode();
  
  Serial.begin(9600);
  delay(100);
}

void loop() {
  
  if (millis() - tAtual >= tempo) {
    if (tarefa == 0) {
      envia_rpm(vel_m1, 1);
    }
    else if (tarefa == 1) {
      //envia_rpm(vel_m2, 2);
    }
    else if (tarefa == 2) {
      LerRpm();
      tarefa = -1;
    }
    tarefa++;
    tAtual = millis();
  }
  
}


void envia_rpm(long rpm, int ID) {
  
  canMsg1.can_id  = 0x140 + ID;

  rpm = constrain(rpm, -rpm_max, rpm_max);
  long acelerador = rpm * 3600;
  //Serial.println(acelerador);
  canMsg1.data[4] = acelerador & 0xFF;
  canMsg1.data[5] = (acelerador >> 8) & 0xFF;
  canMsg1.data[6] = (acelerador >> 16) & 0xFF;
  canMsg1.data[7] = (acelerador >> 24) & 0xFF;

  mcp2515.sendMessage(&canMsg1);
}

void LerRpm(){
  if (mcp2515.readMessage(&canMsgReceive) == MCP2515::ERROR_OK) {

    // Verifica se a mensagem recebida corresponde com a esperada
    if ((canMsgReceive.can_id == 0x141) &&
        (canMsgReceive.can_dlc == canMsg1.can_dlc) &&
        (canMsgReceive.data[0] == canMsg1.data[0]))
    {
      dps_lido = ((canMsgReceive.data[5] << 8) | canMsgReceive.data[4]);
      rpm_lido = dps_lido/36.0;
      Serial.println(rpm_lido);
    }
  }
}
