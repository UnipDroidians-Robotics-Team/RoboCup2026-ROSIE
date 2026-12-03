// Firmware v7 (Rosie_16J_V7.ino, NeoSWSerial e Timer1 do sketch): igual ao harness16.cpp, com os
// bytes para a Hiwonder chegando um por vez (NeoSWSerial::write) e o TCNT1 andando com o relogio.
// Firmware dos dois bracos (Rosie_16J_V4.ino, 2026-11-25) no PC: igual ao harness.cpp,
// com os servos da controladora Hiwonder nos IDs 3..8 (braco direito) e 11..16 (esquerdo).
// HAND=1: a mao direita (ID 8) responde; LHAND=1: a mao esquerda (ID 16); LEFTBUS=none:
// nenhum servo do esquerdo responde.
#include "Arduino.h"
#include "EEPROM.h"
#include "NeoSWSerial.h"
#include <fcntl.h>
#include <termios.h>
#include <unistd.h>
#include <cstdlib>
#include <ctime>
#include <deque>
#include <pty.h>
HardwareSerialStub Serial;
uint16_t TCCR1A, TCCR1B, OCR1A;
unsigned char PORTB, PORTD, DDRB, DDRD, TIMSK1, TIFR1, SREG;
Tcnt1 TCNT1;
EEPROMStub EEPROM;
static int fd;
static std::deque<byte> in;
static double now_s() { timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
unsigned long millis() { static double t0 = now_s(); return (unsigned long)((now_s() - t0) * 1000.0); }
Tcnt1::operator uint16_t() const { static double t0 = now_s(); return (uint16_t)((long)((now_s() - t0) * 2e6) % 40000); }
void HardwareSerialStub::out(const std::string &s) { (void)!::write(fd, s.data(), s.size()); }
int HardwareSerialStub::available() { byte b[256]; int n = ::read(fd, b, sizeof b); for (int i = 0; i < n; i++) in.push_back(b[i]); return in.size(); }
int HardwareSerialStub::read() { byte b = in.front(); in.pop_front(); return b; }
// servos (unidades 0..1000); HOME do Rosie_16J_V4.ino
static double from[17], to[17], t0[17], dur[17];
static bool present(int id) {
  if (id >= 3 && id <= 7) return true;
  if (id == 8) return getenv("HAND");
  bool left = !(getenv("LEFTBUS") && !strcmp(getenv("LEFTBUS"), "none"));
  if (id >= 11 && id <= 15) return left;
  if (id == 16) return left && getenv("LHAND");
  return false;
}
static double at(int id) { double f = dur[id] > 0 ? (now_s() - t0[id]) / dur[id] : 1; if (f > 1) f = 1; return from[id] + (to[id] - from[id]) * f; }
static byte frame[32]; static int flen = 0;
static size_t frame_done(const byte *d, size_t n);
size_t NeoSWSerial::write(uint8_t b) {
  usleep(1042);                            // 9600 baud
  if (flen == 0 && b != 0x55) return 1;
  frame[flen++] = b;
  if (flen == 2 && frame[1] != 0x55) { flen = 0; return 1; }
  if (flen >= 3 && flen == frame[2] + 2) { frame_done(frame, flen); flen = 0; }
  if (flen >= (int)sizeof frame) flen = 0;
  return 1;
}
static std::deque<byte> *bus_rx;
static size_t frame_done(const byte *d, size_t n) {
  if (n == 10 && d[3] == 0x03) {           // 55 55 08 03 01 tL tH id pL pH
    int id = d[7]; double ms = d[5] | (d[6] << 8); double p = d[8] | (d[9] << 8);
    if (id < 17 && present(id)) { from[id] = at(id); to[id] = p; t0[id] = now_s(); dur[id] = ms / 1000.0; }
  } else if (n == 6 && d[3] == 0x15) {     // 55 55 04 15 01 id
    int id = d[5];
    if (id < 17 && present(id)) { unsigned p = (unsigned)round(at(id)); byte r[] = {0x55,0x55,0x06,0x15,0x01,(byte)id,lowByte(p),highByte(p)}; for (byte b : r) bus_rx->push_back(b); }
  }
  return n;
}
extern NeoSWSerial bus;
void setup(); void loop();
int main(int, char **) {
  const double home[17] = {0,0,0,110,40,80,20,80,84,0,0,67,60,85,25,80,80};
  for (int i = 1; i <= 16; i++) from[i] = to[i] = home[i] * 1000.0 / 240.0;
  int slave; char name[128];
  if (openpty(&fd, &slave, name, nullptr, nullptr)) return 1;
  termios t; tcgetattr(slave, &t); cfmakeraw(&t); tcsetattr(slave, TCSANOW, &t);
  fcntl(fd, F_SETFL, O_NONBLOCK);
  printf("%s\n", name); fflush(stdout);
  if (getenv("WAIT")) usleep(atoi(getenv("WAIT")) * 1000);
  bus_rx = &bus.rx;
  setup();
  for (;;) { loop(); usleep(200); }
}
