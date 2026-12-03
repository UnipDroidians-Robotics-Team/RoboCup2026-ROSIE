#pragma once
#include "Arduino.h"
#include <deque>
struct SoftwareSerial {
  SoftwareSerial(int, int) {}
  void begin(long) {}
  std::deque<byte> rx;
  int available() { return rx.size(); }
  int read() { byte b = rx.front(); rx.pop_front(); return b; }
  size_t write(const byte *data, size_t n);   // controladora Hiwonder de mentira
};
