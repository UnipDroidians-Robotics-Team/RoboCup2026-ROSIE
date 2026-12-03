// Stub so para compilar o .ino no PC: nada aqui vai para o Arduino.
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

// Registradores do Timer1 e pinos (firmware com PWM por hardware): so guardam o valor.
extern unsigned int TCCR1A, TCCR1B, TCNT1, ICR1, OCR1A, OCR1B;
#define _BV(b) (1u << (b))
#define WGM10 0
#define WGM11 1
#define COM1B1 5
#define COM1A1 7
#define WGM12 3
#define WGM13 4
#define CS11 1
#define OUTPUT 1
#define LOW 0
inline void pinMode(int, int) {}
inline void digitalWrite(int, int) {}

// Para o firmware PWMSYNC (pulsos por interrupcao do Timer1): no PC a interrupcao nunca roda.
extern unsigned char PORTB, TIMSK1, TIFR1, SREG;
extern unsigned char PORTD;          // pinos D0..D7 (ombro esquerdo em D6/D7, firmware dos dois bracos)
#define OCIE1A 1
#define OCF1A 1
#define ISR(vector) static void isr_##vector()
inline void cli() {}
inline void sei() {}
