#!/bin/bash
# Compila o .ino real no PC, com os stubs do hardware (nada aqui vai para o Arduino).
# Uso: test/ino_host/build.sh "<caminho do .ino>"
# Depois: PYTHONPATH=. python3 test/ino_host/compare_firmware.py
# Rode de novo sempre que o firmware mudar: mostra o que o fake_arm precisa imitar.
set -e
here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
cp "$1" "$tmp/firmware.cpp"
g++ -std=c++17 -O1 -I"$here/stub" -include Arduino.h "$tmp/firmware.cpp" "$here/harness.cpp" -lutil -o "$here/ino_host"
rm -rf "$tmp"
echo "ok: $here/ino_host"
