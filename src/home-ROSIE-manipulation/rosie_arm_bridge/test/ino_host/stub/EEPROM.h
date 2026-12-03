#pragma once
#include "Arduino.h"
struct EEPROMStub { byte v = 0xFF; byte read(int) { return v; } void update(int, byte b) { v = b; } };
extern EEPROMStub EEPROM;
