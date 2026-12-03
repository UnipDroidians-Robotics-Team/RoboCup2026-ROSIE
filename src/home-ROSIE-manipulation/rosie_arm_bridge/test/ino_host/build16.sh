#!/bin/bash
# Compila o firmware dos dois bracos (Rosie_16J_V4.ino) no PC, com os stubs do hardware.
# Uso: test/ino_host/build16.sh "<caminho do .ino>"  ->  test/ino_host/ino_host16
# Depois: PYTHONPATH=. python3 test/ino_host/compare16.py
set -e
here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
cp "$1" "$tmp/firmware.cpp"
g++ -std=c++17 -O1 -I"$here/stub" -include Arduino.h "$tmp/firmware.cpp" "$here/harness16.cpp" -lutil -o "$here/ino_host16"
rm -rf "$tmp"
echo "ok: $here/ino_host16"
