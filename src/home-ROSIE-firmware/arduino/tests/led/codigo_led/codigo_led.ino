//LEDS
#include <Adafruit_NeoPixel.h>
#define PIN1 8
#define PIN2 11
#define NUMPIXELS 30

Adafruit_NeoPixel pixels1(NUMPIXELS, PIN1, NEO_GRB + NEO_KHZ800);
Adafruit_NeoPixel pixels2(NUMPIXELS, PIN2, NEO_GRB + NEO_KHZ800);

// ULTRASSOM
#include <SoftwareSerial.h>
#define rxPin 13
#define txPin 12

SoftwareSerial jsnSerial(rxPin, txPin);

// IR
#define sensorD 7
#define sensorE 6


long t_led_1 = 0;
long t_led_2 = 0;
int i1 = 0;
int i2 = 0;

int time_led_1 = 50;
int time_led_2 = 50;

float set_vel_md = 0; //setpoint do motor direito em rpm
float set_vel_me = 0; //setpoint do motor esquerdo em rpm

float vel_lin = 0;
float vel_ang = 0;

float diametro_roda = 0.150; //m
float dist_centros = 0.280; //m

int dist = 0;

void setup() {
  // put your setup code here, to run once:
  pixels1.begin();
  pixels2.begin();

  jsnSerial.begin(9600);

  pinMode(sensorD,INPUT);
  pinMode(sensorE,INPUT);
  for(int i =0; i<NUMPIXELS;i++){
    pixels1.setPixelColor(i, pixels1.Color(255, 255, 255));
    pixels2.setPixelColor(i, pixels2.Color(255, 255, 255));
  }
  pixels1.show();
  pixels2.show();
  while(1);
  Serial.begin(115200);
  delay(100);
}

void loop() {

  if (Serial.available()) {
    LerSerial();
    set_vel_md = (19.0986 / (diametro_roda * 1.0)) * (vel_lin + (dist_centros / 2.0) * vel_ang);
    set_vel_me = (19.0986 / (diametro_roda * 1.0)) * (-vel_lin + (dist_centros / 2.0) * vel_ang);
  }
  
  dist = getDistance();
  Serial.println(dist);

  uint32_t ledColor = getLedColor(dist);


  if ((millis() - t_led_1) > time_led_1) {
    i1++;
    pixels1.clear();
    if (set_vel_md > 0) {
      pixels1.setPixelColor(constrain(i1 - 7, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.025));
      pixels1.setPixelColor(constrain(i1 - 6, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.025));
      pixels1.setPixelColor(constrain(i1 - 5, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.05));
      pixels1.setPixelColor(constrain(i1 - 4, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.15));
      pixels1.setPixelColor(constrain(i1 - 3, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.25));
      pixels1.setPixelColor(constrain(i1 - 2, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.4));
      pixels1.setPixelColor(constrain(i1 - 1, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.5));
      pixels1.setPixelColor(i1, scaleColor(ledColor, 1.0));
    }
    else if (set_vel_md < 0) {
      pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 7), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.025));
      pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 6), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.025));
      pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 5), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.05));
      pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 4), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.15));
      pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 3), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.25));
      pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 2), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.4));
      pixels1.setPixelColor(constrain(NUMPIXELS - (i1 - 1), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.5));
      pixels1.setPixelColor(NUMPIXELS - i1, scaleColor(ledColor, 1.0));
    }
    pixels1.show();


    if (i1 > NUMPIXELS + 7) {
      i1 = 0;
    }
    t_led_1 = millis();
  }




  if ((millis() - t_led_2) > time_led_2) {
    i2++;
    pixels2.clear();

    if (set_vel_me < 0) {
      pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 7), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.025));
      pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 6), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.025));
      pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 5), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.05));
      pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 4), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.15));
      pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 3), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.25));
      pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 2), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.4));
      pixels2.setPixelColor(constrain(NUMPIXELS - (i2 - 1), 0, NUMPIXELS - 1), scaleColor(ledColor, 0.5));
      pixels2.setPixelColor(NUMPIXELS - i2, scaleColor(ledColor, 1.0));
    }
    else if (set_vel_me > 0) {
      pixels2.setPixelColor(constrain(i2 - 7, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.025));
      pixels2.setPixelColor(constrain(i2 - 6, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.025));
      pixels2.setPixelColor(constrain(i2 - 5, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.05));
      pixels2.setPixelColor(constrain(i2 - 4, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.15));
      pixels2.setPixelColor(constrain(i2 - 3, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.25));
      pixels2.setPixelColor(constrain(i2 - 2, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.4));
      pixels2.setPixelColor(constrain(i2 - 1, 0, NUMPIXELS - 1), scaleColor(ledColor, 0.5));
      pixels2.setPixelColor(i2, scaleColor(ledColor, 1.0));
    }
    pixels2.show();

    if (i2 > NUMPIXELS + 7) {
      i2 = 0;
    }
    t_led_2 = millis();
  }

}


void LerSerial() {
  String linha = Serial.readStringUntil('\n');
  int idx = linha.indexOf(',');
  if (idx != -1) {
    vel_lin = linha.substring(0, idx).toFloat();
    vel_ang = linha.substring(idx + 1).toFloat();
  }
}


int getDistance() {

  static int lastValidDistance = 0; // guarda a última leitura válida

  unsigned int distance;
  byte startByte, h_data, l_data, sum = 0;
  byte buf[3];

  // Se não há bytes suficientes, retorna a última válida
  if (jsnSerial.available() < 4) {
    return lastValidDistance;
  }

  startByte = (byte)jsnSerial.read();

  // Frame inválido -> retorna última válida
  if (startByte != 255) {
    return lastValidDistance;
  }

  // Lê os 3 bytes restantes
  if (jsnSerial.readBytes(buf, 3) != 3) {
    return lastValidDistance;
  }

  h_data = buf[0];
  l_data = buf[1];
  sum = buf[2];

  distance = (h_data << 8) + l_data;

  // Verifica checksum
  if (((startByte + h_data + l_data) & 0xFF) != sum) {
    //Serial.println("Invalid result");
    return lastValidDistance;
  }

  // Filtro opcional contra valores absurdos
  if (distance > 1300) {
    return lastValidDistance;
  }

  // Atualiza última leitura válida
  lastValidDistance = distance;

  return distance;
}

uint32_t getLedColor(int distance) {

  // > 1 metro = azul normal
  if (distance > 1000) {
    return pixels1.Color(0, 0, 200);
  }

  // entre 60 cm e 1 m = amarelo
  if (distance >= 800) {
    return pixels1.Color(200, 200, 0);
  }

  // < 60 cm = vermelho
  return pixels1.Color(200, 0, 0);
}

uint32_t scaleColor(uint32_t color, float scale) {

  uint8_t r = (color >> 16) & 0xFF;
  uint8_t g = (color >> 8) & 0xFF;
  uint8_t b = color & 0xFF;

  return pixels1.Color(
    r * scale,
    g * scale,
    b * scale
  );
}
