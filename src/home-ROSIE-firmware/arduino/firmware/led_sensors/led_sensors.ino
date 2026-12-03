/*
 * Arduino LEDs + sensores
 * - Le 2 IR digitais (dir/esq, com debounce) e 1 ultrassonico serial (JSN-SR04T)
 * - Filtra o ultrassonico (media movel curta + rejeicao de leitura invalida)
 * - Publica pro ROS por serial:  "ir_dir,ir_esq,dist_mm\n"
 * - Recebe do ROS por serial:    "vel_lin,vel_ang\n"   (velocidade SEGURA -> anima o LED)
 *
 * LEDs: <60cm OU IR -> pisca VERMELHO | 60-100cm -> AMARELO | >100cm -> AZUL
 *       (na faixa amarela/azul o "cometa" anda a VELOCIDADE FIXA; so' o SENTIDO
 *        de cada fita segue o sinal do rpm daquela roda)
 *
 * AVISO: NeoPixel.show() desliga interrupcoes e pode derrubar 1 byte do SoftwareSerial.
 *        O checksum + "repete a ultima leitura" no filtro absorvem isso.
 *        Se tiver UART de hardware sobrando (ex: Mega -> Serial1), prefira pro ultrassonico.
 */
#include <Adafruit_NeoPixel.h>
#include <SoftwareSerial.h>

#define PIN_LED_DIR 8
#define PIN_LED_ESQ 11
#define NUMPIXELS   30

#define PIN_US_RX   3
#define PIN_US_TX   2

#define PIN_IR_DIR  7
#define PIN_IR_ESQ  6

Adafruit_NeoPixel pixDir(NUMPIXELS, PIN_LED_DIR, NEO_GRB + NEO_KHZ800);
Adafruit_NeoPixel pixEsq(NUMPIXELS, PIN_LED_ESQ, NEO_GRB + NEO_KHZ800);
SoftwareSerial jsnSerial(PIN_US_RX, PIN_US_TX);

// ---- thresholds (mm) ----
const int DIST_PERIGO  = 600;    // <60cm   -> vermelho
const int DIST_ATENCAO = 1000;   // 60-100  -> amarelo ; >100 -> azul
const int DIST_MAX_VAL = 2000;   // satura "longe" pra nao bagunçar a media movel

// ---- filtro media movel ----
#define JANELA 5
int buf[JANELA];
uint8_t bufIdx = 0;
int ultimaValida = DIST_MAX_VAL;

// ---- debounce IR ----
const uint8_t IR_DEBOUNCE = 10;   // leituras seguidas no novo estado pra confirmar a mudanca
uint8_t cnt_ir_dir = 0;
uint8_t cnt_ir_esq = 0;

// ---- geometria (so' pra converter vel -> rpm de roda e definir o SENTIDO) ----
const float DIAMETRO_RODA = 0.150f;
const float DIST_CENTROS  = 0.280f;
float set_rpm_dir = 0.0f;
float set_rpm_esq = 0.0f;

// ---- animacao (VELOCIDADE FIXA) ----
long t_anim = 0;                 // 1 timer so' -> as duas fitas ficam em sincronia
int  head = 0;                   // 1 fase so' -> passo compartilhado pelas duas fitas
const int ANIM_MS = 60;          // ms por passo (FIXO). menor = mais rapido. ajuste a gosto
const int TAIL    = 8;           // tamanho do rastro do cometa
const float br[TAIL] = {1.0f, 0.5f, 0.4f, 0.25f, 0.15f, 0.05f, 0.025f, 0.025f};
const float RPM_PARADA = 0.5f;   // abaixo disso a roda esta "parada" -> fita apagada

// ---- blink de perigo ----
long t_blink = 0;
bool blinkOn = false;
const int BLINK_MS = 200;

// ---- envio pro ROS ----
long t_tx = 0;
const int TX_MS = 50;            // 20 Hz

// ---- parser serial ----
char rxBuf[32];
uint8_t rxIdx = 0;

bool irDir = false, irEsq = false;
int  distFiltrada = DIST_MAX_VAL;

void setup() {
  pixDir.begin(); pixEsq.begin();
  pixDir.clear(); pixEsq.clear();
  pixDir.show();  pixEsq.show();

  jsnSerial.begin(9600);
  jsnSerial.setTimeout(20);      // evita travar o loop esperando frame do ultrassonico

  pinMode(PIN_IR_DIR,INPUT_PULLUP);
  pinMode(PIN_IR_ESQ,INPUT_PULLUP);

  Serial.begin(115200);
  for (int i = 0; i < JANELA; i++) buf[i] = DIST_MAX_VAL;  // comeca "longe" (seguro)
  delay(100);
}

void loop() {
  lerSerial();                          // vel_lin,vel_ang -> set_rpm_*
  distFiltrada = lerUltrassonico();     // mm filtrado
  lerIr();                              // atualiza irDir / irEsq com debounce

  bool perigo = irDir || irEsq || (distFiltrada < DIST_PERIGO);
  uint32_t cor = corPorZona(distFiltrada, perigo);

  atualizaLeds(perigo, cor);
  enviaSensores();
}

// ---------- SENSOR IR (com debounce) ----------
void lerIr() {
  irDir = debounceIr(PIN_IR_DIR, irDir, cnt_ir_dir);
  irEsq = debounceIr(PIN_IR_ESQ, irEsq, cnt_ir_esq);
}

// ativo em LOW (INPUT_PULLUP): !digitalRead == detectou obstaculo.
// So' confirma a mudanca depois de IR_DEBOUNCE leituras seguidas no novo estado;
// se voltar antes disso, zera o contador (foi ruido).
bool debounceIr(uint8_t pino, bool estadoAtual, uint8_t &cnt) {
  bool leitura = !digitalRead(pino);
  if (leitura != estadoAtual) {
    cnt++;
    if (cnt >= IR_DEBOUNCE) {
      cnt = 0;
      return leitura;          // mudanca confirmada
    }
  } else {
    cnt = 0;                   // estavel -> reseta o contador
  }
  return estadoAtual;          // mantem o estado ate confirmar
}

// ---------- SENSOR ULTRASSONICO ----------
int lerUltrassonico() {
  if (jsnSerial.available() >= 4) {
    if ((byte)jsnSerial.read() == 0xFF) {     // sincroniza no inicio do frame
      byte b[3];
      if (jsnSerial.readBytes(b, 3) == 3) {
        if (((0xFF + b[0] + b[1]) & 0xFF) == b[2]) {   // checksum ok
          int d = (b[0] << 8) + b[1];
          if (d <= 0) {
            d = ultimaValida;                          // leitura maluca -> repete a ultima
          } else {
            if (d > DIST_MAX_VAL) d = DIST_MAX_VAL;     // "longe" saturado
            ultimaValida = d;
          }
          pushBuf(d);
        }
        // checksum ruim -> ignora o frame, mantem a media atual
      }
    }
  }
  return mediaBuf();
}

void pushBuf(int v) {
  buf[bufIdx] = v;
  bufIdx = (bufIdx + 1) % JANELA;
}

int mediaBuf() {
  long s = 0;
  for (int i = 0; i < JANELA; i++) s += buf[i];
  return (int)(s / JANELA);
}

// ---------- CORES ----------
uint32_t corPorZona(int dist, bool perigo) {
  if (perigo)               return pixDir.Color(200,   0,   0);  // vermelho
  if (dist < DIST_ATENCAO)  return pixDir.Color(200, 160,   0);  // amarelo
  return                           pixDir.Color(  0,   0, 200);  // azul
}

uint32_t escala(uint32_t c, float k) {
  uint8_t r = (c >> 16) & 0xFF, g = (c >> 8) & 0xFF, b = c & 0xFF;
  return pixDir.Color((uint8_t)(r * k), (uint8_t)(g * k), (uint8_t)(b * k));
}

// ---------- LEDS ----------
void atualizaLeds(bool perigo, uint32_t cor) {
  if (perigo) {                                  // pisca vermelho, sem animacao
    if (millis() - t_blink >= BLINK_MS) {
      t_blink = millis();
      blinkOn = !blinkOn;
      uint32_t c = blinkOn ? cor : 0;
      for (int i = 0; i < NUMPIXELS; i++) { pixDir.setPixelColor(i, c); pixEsq.setPixelColor(i, c); }
      pixDir.show(); pixEsq.show();
    }
    return;
  }

  // 1 timer, 1 fase -> as duas fitas avancam JUNTAS, no mesmo instante e mesmo passo.
  // So' redesenha quando o passo avanca (espaca os show() -> menos interrupcao desligada).
  if (millis() - t_anim < ANIM_MS) return;
  t_anim = millis();
  head++;
  if (head >= NUMPIXELS + TAIL) head = 0;

  desenhaLado(pixDir, set_rpm_dir, cor);
  desenhaLado(pixEsq, set_rpm_esq, cor);
}

// O sinal do rpm define SO' o sentido. A velocidade do cometa e' fixa (ANIM_MS).
void desenhaLado(Adafruit_NeoPixel &px, float rpm, uint32_t cor) {
  px.clear();
  if (fabs(rpm) < RPM_PARADA) { px.show(); return; }   // roda parada -> fita apagada

  bool frente = (rpm > 0);
  for (int k = 0; k < TAIL; k++) {
    int p = head - k;                          // posicao "canonica" (cresce com head)
    if (p < 0 || p >= NUMPIXELS) continue;     // fora da fita -> nao desenha (sem empilhar nas pontas)
    int pos = frente ? p : (NUMPIXELS - 1 - p);// espelha sem off-by-one
    px.setPixelColor(pos, escala(cor, br[k]));
  }
  px.show();
}

// ---------- I/O ROS ----------
void enviaSensores() {
  if (millis() - t_tx < TX_MS) return;
  t_tx = millis();
  Serial.print(irDir ? 1 : 0);
  Serial.print(',');
  Serial.print(irEsq ? 1 : 0);
  Serial.print(',');
  Serial.println(distFiltrada);
}

void lerSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      rxBuf[rxIdx] = '\0';
      char *v = strchr(rxBuf, ',');
      if (v) {
        *v = '\0';
        float vl = atof(rxBuf);
        float va = atof(v + 1);
        set_rpm_dir = (19.0986f / DIAMETRO_RODA) * ( vl + (DIST_CENTROS / 2.0f) * va);
        set_rpm_esq = (19.0986f / DIAMETRO_RODA) * (-vl + (DIST_CENTROS / 2.0f) * va);
      }
      rxIdx = 0;
    } else if (rxIdx < sizeof(rxBuf) - 1) {
      rxBuf[rxIdx++] = c;
    }
  }
}
