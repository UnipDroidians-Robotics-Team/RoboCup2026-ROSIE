// Roda o .ino de verdade no PC, ligado a uma serial virtual, com uma controladora
// Hiwonder de mentira que entende os quadros CMD 0x03 (mover) e 0x15 (ler).
#include "Arduino.h"
#include "EEPROM.h"
#include "SoftwareSerial.h"
#include <fcntl.h>
#include <termios.h>
#include <unistd.h>
#include <cstdlib>
#include <ctime>
#include <deque>
#include <pty.h>
HardwareSerialStub Serial;
unsigned int TCCR1A, TCCR1B, TCNT1, ICR1, OCR1A, OCR1B;
unsigned char PORTB, TIMSK1, TIFR1, SREG;
EEPROMStub EEPROM;
static int fd;
static std::deque<byte> in;
static double now_s() { timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
unsigned long millis() { static double t0 = now_s(); return (unsigned long)((now_s() - t0) * 1000.0); }
void HardwareSerialStub::out(const std::string &s) { (void)!::write(fd, s.data(), s.size()); }
int HardwareSerialStub::available() { byte b[256]; int n = ::read(fd, b, sizeof b); for (int i = 0; i < n; i++) in.push_back(b[i]); return in.size(); }
int HardwareSerialStub::read() { byte b = in.front(); in.pop_front(); return b; }
// servos (unidades 0..1000); HOME do .ino: 110,40,80,36,95,2 graus (J8 0-90 desde 2026-11-06; J6 0-100 desde 2026-11-20)
static double from[9], to[9], t0[9], dur[9];
static bool present(int id) { return (id >= 3 && id <= 7) || (id == 8 && getenv("HAND")); }
static double at(int id) { double f = dur[id] > 0 ? (now_s() - t0[id]) / dur[id] : 1; if (f > 1) f = 1; return from[id] + (to[id] - from[id]) * f; }
size_t SoftwareSerial::write(const byte *d, size_t n) {
  if (n == 10 && d[3] == 0x03) {           // 55 55 08 03 01 tL tH id pL pH
    int id = d[7]; double ms = d[5] | (d[6] << 8); double p = d[8] | (d[9] << 8);
    if (present(id)) { from[id] = at(id); to[id] = p; t0[id] = now_s(); dur[id] = ms / 1000.0; }
  } else if (n == 6 && d[3] == 0x15) {     // 55 55 04 15 01 id
    int id = d[5];
    if (present(id)) { unsigned p = (unsigned)round(at(id)); byte r[] = {0x55,0x55,0x06,0x15,0x01,(byte)id,lowByte(p),highByte(p)}; for (byte b : r) rx.push_back(b); }
  }
  usleep(n * 1042);                        // 9600 baud
  return n;
}
void setup(); void loop();
int main(int, char **) {
  const double home[] = {110,40,80,36,95,2};
  for (int i = 3; i <= 8; i++) from[i] = to[i] = home[i-3] * 1000.0 / 240.0;
  int slave; char name[128];
  if (openpty(&fd, &slave, name, nullptr, nullptr)) return 1;
  termios t; tcgetattr(slave, &t); cfmakeraw(&t); tcsetattr(slave, TCSANOW, &t);
  fcntl(fd, F_SETFL, O_NONBLOCK);
  printf("%s\n", name); fflush(stdout);
  if (getenv("WAIT")) usleep(atoi(getenv("WAIT")) * 1000);
  setup();
  for (;;) {
    loop(); usleep(200);
    // PULSES=1: mostra (no stderr) os pulsos de J1/J2 que o Timer1 geraria, quando mudam
    static unsigned last = 0; unsigned now = (TCCR1A << 24) ^ (OCR1A << 12) ^ OCR1B;
    if (getenv("PULSES") && now != last) { last = now;
      fprintf(stderr, "PWM %s  J1(D10)=%u us  J2(D9)=%u us\n", (TCCR1A & 0xA0) ? "ligado " : "desligado", OCR1B / 2, OCR1A / 2); }
  }
}
