// Stub so para compilar o firmware v7 (Rosie_16J_V7) no PC: nada aqui vai para o Arduino.
// Diferente do stub/: o TCNT1 anda com o relogio (o v7 so manda bytes para a Hiwonder na
// janela de 3 a 17 ms do quadro de 20 ms) e a serial dos servos e a NeoSWSerial.
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <strings.h>
#include <string>
using std::isfinite;
typedef uint8_t byte;
#define F(x) (x)
inline byte lowByte(unsigned v) { return v & 0xFF; }
inline byte highByte(unsigned v) { return (v >> 8) & 0xFF; }
unsigned long millis();
struct HardwareSerialStub {
  void begin(long) {}
  int available();
  int read();
  void out(const std::string &s);
  void print(const char *s) { out(s); }
  void print(char c) { out(std::string(1, c)); }
  void print(unsigned char v) { out(std::to_string((unsigned)v)); }
  void print(int v) { out(std::to_string(v)); }
  void print(long v) { out(std::to_string(v)); }
  void print(unsigned long v) { out(std::to_string(v)); }
  void print(float v, int d = 2) { char b[64]; snprintf(b, sizeof b, "%.*f", d, v); out(b); }
  void println() { out("\r\n"); }
  void println(const char *s) { print(s); println(); }
  void println(unsigned char v) { print(v); println(); }
};
extern HardwareSerialStub Serial;
// Timer1: TCNT1 = posicao no quadro de 20 ms (2 MHz), pelo relogio do PC. A interrupcao nunca
// roda no PC: frameStart fica true e highMask 0, entao a janela e so o TCNT1.
struct Tcnt1 { operator uint16_t() const; Tcnt1 &operator=(uint16_t) { return *this; } };
extern Tcnt1 TCNT1;
extern uint16_t TCCR1A, TCCR1B, OCR1A;
extern unsigned char PORTB, PORTD, DDRB, DDRD, TIMSK1, TIFR1, SREG;
#define _BV(b) (1u << (b))
#define PB0 0
#define PD3 3
#define PD6 6
#define PD7 7
#define CS11 1
#define OCF1A 1
#define OCIE1A 1
#define ISR(vector) static void isr_##vector()
inline void cli() {}
inline void sei() {}
