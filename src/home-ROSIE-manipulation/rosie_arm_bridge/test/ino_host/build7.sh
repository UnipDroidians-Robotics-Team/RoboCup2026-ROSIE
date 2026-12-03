#!/bin/bash
# Compila o firmware v7 (Rosie_16J_V7.ino) no PC, com os stubs do stub7/.
# Uso: test/ino_host/build7.sh "<caminho do .ino>"  ->  test/ino_host/ino_host7
# Depois: PYTHONPATH=. INO_HOST=test/ino_host/ino_host7 FW=v7 python3 test/ino_host/compare16.py
set -e
here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
cp "$1" "$tmp/firmware.cpp"
g++ -std=c++17 -O1 -I"$here/stub7" -include Arduino.h "$tmp/firmware.cpp" "$here/harness7.cpp" -lutil -o "$here/ino_host7"
rm -rf "$tmp"
echo "ok: $here/ino_host7"
