#pragma once
#include "Arduino.h"
#include <deque>
struct NeoSWSerial {
  NeoSWSerial(int, int) {}
  void begin(long) {}
  std::deque<byte> rx;
  int available() { return rx.size(); }
  int read() { byte b = rx.front(); rx.pop_front(); return b; }
  size_t write(uint8_t b);          // controladora Hiwonder de mentira (um byte por vez)
};
