#include <Servo.h>
#include <SoftwareSerial.h>
#include <EEPROM.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>

// Braco 8 juntas v3.0 - Arduino UNO
// J1/J2: PWM D8/D9; J3..J8: Hiwonder Bus Servo Controller UART 9600
// Arduino D10 (TX) -> Hiwonder RX; Arduino D11 (RX) <- Hiwonder TX; GND comum.
// J1/J2 nao tem feedback: somente habilite se estiverem fisicamente em HOME.
// HTS-35H: escala provisoria 0..240 graus = 0..1000 unidades.

Servo pwm1, pwm2;
SoftwareSerial bus(11, 10); // RX, TX
const float LIM[9] = {0,270,210,200,155,175,84,175,180};
const float HOME[9] = {0,70,20,110,40,80,50,95,90};
const float BUS_ESCALA = 240.0;
const int PWM_MIN_US = 500, PWM_MAX_US = 2500; // calibrar com DS51160
const unsigned long READ_TIMEOUT = 250;
const byte EEPROM_OK = 0xA5, EEPROM_DIRTY = 0x00;
float pos[9], startPos[9], target[9], speedDps[9];
unsigned long t0[9], moveMs[9];
bool known[9], moving[9], pwmEnabled = false;
bool shutdownPending = false, homePending = false, busStopUncertain = false;
char line[128]; byte used = 0;

bool inRange(byte j, float a) { return j >= 1 && j <= 8 && isfinite(a) && a >= 0 && a <= LIM[j]; }
int pwmPulse(float a) { return PWM_MIN_US + (int)round(a * (PWM_MAX_US-PWM_MIN_US)/270.0); }
void pwmWrite(byte j, float a) {
  if (!pwmEnabled) return;
  if (j == 1) pwm1.writeMicroseconds(pwmPulse(a));
  else pwm2.writeMicroseconds(pwmPulse(a));
}
unsigned int busUnits(float a) { return (unsigned int)round(a * 1000.0 / BUS_ESCALA); }
float busDegrees(unsigned int p) { return p * BUS_ESCALA / 1000.0; }
void busMove(byte j, float a, unsigned int ms) {
  unsigned int p = busUnits(a);
  byte frame[] = {0x55,0x55,0x08,0x03,0x01,lowByte(ms),highByte(ms),j,lowByte(p),highByte(p)};
  bus.write(frame, sizeof(frame));
}
// Lê resposta de um servo por vez, protocolo da controladora CMD 0x15.
// Retorno esperado: 55 55 06 15 01 ID POS_L POS_H
bool readBus(byte j, float &angle) {
  if (j < 3 || j > 8) return false;
  while (bus.available()) bus.read();
  byte req[] = {0x55,0x55,0x04,0x15,0x01,j};
  bus.write(req, sizeof(req));
  byte state=0, length=0, count=0, payload[20];
  unsigned long since=millis();
  while (millis()-since < READ_TIMEOUT) {
    while (bus.available()) {
      byte b=bus.read();
      if (state==0) { if (b==0x55) state=1; }
      else if (state==1) { state=(b==0x55)?2:0; }
      else if (state==2) { length=b; count=0; state=(length>=3 && length<=20)?3:0; }
      else {
        payload[count++]=b; // length includes length byte, so length-1 bytes follow
        if (count >= length-1) {
          if (payload[0]==0x15 && payload[1]==1 && payload[2]==j && length>=6) {
            unsigned int p=(unsigned int)payload[3] | ((unsigned int)payload[4]<<8);
            if (p<=1000) { angle=busDegrees(p); return true; }
          }
          state=0;
        }
      }
    }
  }
  return false;
}
void updateMotion() {
  unsigned long now=millis();
  for (byte j=1;j<=8;j++) if (moving[j]) {
    float f=(float)(now-t0[j])/(float)moveMs[j];
    if (f>=1) { f=1; moving[j]=false; }
    pos[j]=startPos[j]+(target[j]-startPos[j])*f;
    if (j<=2) pwmWrite(j,pos[j]);
  }
}
void markDirty() { EEPROM.update(0,EEPROM_DIRTY); shutdownPending=false; }
void printPosition(byte j) {
  Serial.print(F("J")); Serial.print(j); Serial.print(F(": "));
  if (!known[j]) Serial.print(F("DESCONHECIDA"));
  else { Serial.print(pos[j],1); Serial.print(F(" graus (")); Serial.print(j<=2?F("estimada"):F("ultima leitura/estimada")); Serial.print(')'); }
  Serial.print(F(" | max=")); Serial.print(LIM[j],0);
  Serial.print(F(" | V=")); Serial.print(speedDps[j],1);
  if (moving[j]) Serial.print(F(" | MOVENDO"));
  Serial.println();
}
void status() {
  updateMotion();
  for (byte j=3;j<=8;j++) if (!moving[j]) {
    float a;
    if (readBus(j,a) && inRange(j,a)) { pos[j]=a; known[j]=true; }
    else { known[j]=false; Serial.print(F("Falha feedback J")); Serial.println(j); }
  }
  for (byte j=1;j<=8;j++) printPosition(j);
  Serial.print(F("PWM habilitado: ")); Serial.println(pwmEnabled?F("SIM"):F("NAO"));
  if (busStopUncertain) Serial.println(F("ATENCAO: parada dos servos BUS nao confirmada"));
}
// Converte velocidade em duracao; para BUS limite do protocolo: 30000 ms.
bool moveJoint(byte j,float a) {
  if (!inRange(j,a)) { Serial.println(F("ERRO: angulo fora do limite")); return false; }
  if (!known[j]) { Serial.println(F("ERRO: posicao desconhecida; consulte STATUS")); return false; }
  if (j<=2 && !pwmEnabled) { Serial.println(F("ERRO: envie ARM apos conferir J1/J2 fisicamente em HOME")); return false; }
  updateMotion();
  float distance=fabs(a-pos[j]);
  if (distance<0.1) return true;
  unsigned long ms=(unsigned long)ceil(distance*1000.0/speedDps[j]);
  if (ms<20) ms=20;
  if (j>=3 && ms>30000UL) { Serial.println(F("ERRO: tempo > 30s; aumente V ou divida movimento")); return false; }
  markDirty();
  startPos[j]=pos[j]; target[j]=a; t0[j]=millis(); moveMs[j]=ms;
  if (j>=3) busMove(j,a,(unsigned int)ms);
  moving[j]=true;
  Serial.print(F("J"));Serial.print(j);Serial.print(F(" -> "));Serial.print(a,1);
  Serial.print(F(" graus, "));Serial.print(ms);Serial.println(F(" ms"));
  return true;
}
void stopRequest() {
  updateMotion();
  for (byte j=1;j<=2;j++) { moving[j]=false; target[j]=pos[j]; pwmWrite(j,pos[j]); }
  // A controladora nao documenta parada imediata de CMD_SERVO_MOVE.
  // Nao afirmar parada dos HTS-35H; nao desenergizar servos carregados.
  for (byte j=3;j<=8;j++) { moving[j]=false; known[j]=false; }
  homePending=false; shutdownPending=false; busStopUncertain=true;
  EEPROM.update(0,EEPROM_DIRTY);
  Serial.println(F("STOP: J1/J2 mantidas na posicao estimada."));
  Serial.println(F("J3..J8: movimento pode CONTINUAR! Use E-STOP fisico se necessario."));
}
void startHome(bool shutdownMode) {
  updateMotion();
  if (!pwmEnabled) { Serial.println(F("HOME requer ARM e verificacao fisica de J1/J2")); return; }
  for (byte j=3;j<=8;j++) {
    float a;
    if (!readBus(j,a) || !inRange(j,a)) {
      Serial.print(F("HOME abortado: leitura/limite J"));Serial.println(j);return;
    }
    pos[j]=a;known[j]=true;moving[j]=false;
  }
  float oldSpeed[9];
  for (byte j=1;j<=8;j++) { oldSpeed[j]=speedDps[j]; speedDps[j]=10.0; }
  bool ok=true;
  for (byte j=1;j<=8;j++) if (!moveJoint(j,HOME[j])) ok=false;
  for (byte j=1;j<=8;j++) speedDps[j]=oldSpeed[j];
  homePending=ok; shutdownPending=ok && shutdownMode;
  if (!ok) { shutdownPending=false; homePending=false; Serial.println(F("HOME parcial: verifique estado antes de continuar")); }
  else Serial.println(F("HOME iniciado; aguarde mensagem de conclusao"));
}
void checkHome() {
  if (!homePending) return;
  for (byte j=1;j<=8;j++) if (moving[j]) return;
  // Verificar fisicamente feedback BUS e tolerancia de 3 graus
  bool ok=true;
  for (byte j=3;j<=8;j++) {
    float a;
    if (!readBus(j,a) || fabs(a-HOME[j])>3.0) { ok=false;known[j]=false; }
    else {pos[j]=a;known[j]=true;}
  }
  if (ok) {
    Serial.println(F("HOME concluido (J1/J2 somente estimados)."));
    if (shutdownPending) {
      EEPROM.update(0,EEPROM_OK);
      Serial.println(F("PRONTO PARA DESLIGAR manualmente, apos verificar J1/J2."));
    }
  } else Serial.println(F("HOME NAO confirmado: confira feedback BUS."));
  homePending=false;shutdownPending=false;
}
void commandOne(char *s) {
  while (*s==' ' || *s=='\t') s++;
  size_t len=strlen(s); while (len && (s[len-1]==' ' || s[len-1]=='\t')) s[--len]=0;
  if (!len) return;
  if (!strcasecmp(s,"STATUS")) { status();return; }
  if (!strcasecmp(s,"HOME")) { startHome(false);return; }
  if (!strcasecmp(s,"SHUTDOWN")) { startHome(true);return; }
  if (!strcasecmp(s,"STOP")) { stopRequest();return; }
  if (!strcasecmp(s,"CONFIRMHOME")) {
    // Use somente apos posicionar e conferir fisicamente J1 e J2 em HOME.
    if (pwmEnabled) {Serial.println(F("Desabilite PWM antes de confirmar HOME"));return;}
    EEPROM.update(0,EEPROM_OK);
    Serial.println(F("HOME fisico J1/J2 declarado pelo operador. Agora use ARM."));return;
  }
  if (!strcasecmp(s,"ARM")) {
    if (EEPROM.read(0)!=EEPROM_OK) { Serial.println(F("ARM recusado: desligamento anterior nao confirmado."));return; }
    if (pwmEnabled) {Serial.println(F("PWM ja habilitado"));return;}
    pwm1.writeMicroseconds(pwmPulse(HOME[1]));
    pwm2.writeMicroseconds(pwmPulse(HOME[2]));
    pwm1.attach(8);pwm2.attach(9);
    pwmEnabled=true;
    known[1]=known[2]=true;pos[1]=HOME[1];pos[2]=HOME[2];
    Serial.println(F("ARM: PWM habilitado. Posicao J1/J2 presumida HOME."));return;
  }
  if (!strcasecmp(s,"DISARM")) {
    pwm1.detach();pwm2.detach();pwmEnabled=false;
    known[1]=known[2]=false;
    EEPROM.update(0,EEPROM_DIRTY);
    Serial.println(F("PWM desligado; motores podem perder torque"));return;
  }
  if (toupper(s[0])!='J') {Serial.println(F("Comando desconhecido"));return;}
  char *end; long j=strtol(s+1,&end,10);
  if (j<1 || j>8 || *end!=':') {Serial.println(F("Junta invalida"));return;}
  char op=toupper(end[1]); char *value=end+2;
  if (op=='P' && !strcasecmp(end+1,"POS")) {
    if (j>=3) {float a;if(readBus(j,a)&&inRange(j,a)){pos[j]=a;known[j]=true;moving[j]=false;}else known[j]=false;}
    printPosition(j);return;
  }
  if (op!='A' && op!='V') {Serial.println(F("Use Jx:A, Jx:V ou Jx:POS"));return;}
  float a=strtod(value,&end);
  if (end==value || *end || !isfinite(a)) {Serial.println(F("Valor invalido"));return;}
  if (op=='V') {
    if (a<=0 || a>270) {Serial.println(F("Velocidade deve ser >0 e <=270"));return;}
    speedDps[j]=a;Serial.println(F("Velocidade atualizada"));
  } else moveJoint(j,a);
}
void processLine(char *s) {
  // Separa comandos por virgula. Cada movimento BUS e emitido individualmente.
  char *p=s;
  while (p && *p) {
    char *comma=strchr(p,',');
    if (comma) *comma=0;
    commandOne(p);
    p=comma?comma+1:NULL;
  }
}
void setup() {
  Serial.begin(115200);bus.begin(9600);
  for (byte j=1;j<=8;j++) {speedDps[j]=30;known[j]=false;moving[j]=false;pos[j]=0;}
  Serial.println(F("BRACO 8 JUNTAS V3.0"));
  Serial.println(F("STATUS | J3:POS | J3:V20 | J3:A30 | HOME | SHUTDOWN | STOP"));
  Serial.println(F("J1/J2: CONFIRMHOME e ARM somente apos conferir HOME fisicamente."));
  Serial.println(EEPROM.read(0)==EEPROM_OK ? F("Ultimo SHUTDOWN confirmado (nao prova posicao fisica)") : F("Ultimo SHUTDOWN nao confirmado; PWM bloqueado"));
  status();
}
void loop() {
  updateMotion();checkHome();
  while (Serial.available()) {
    char c=Serial.read();
    if (c=='\n' || c=='\r') {
      if (used) {line[used]=0;processLine(line);used=0;}
    } else if (used<sizeof(line)-1) line[used++]=c;
    else {used=0;Serial.println(F("Linha longa demais"));}
  }
}
