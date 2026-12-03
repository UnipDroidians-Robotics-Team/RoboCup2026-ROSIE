#!/usr/bin/env python3
"""
fake_arm
--------
Arduino do braco "de mentira", para testar a ponte sem o braco. Imita o
firmware Braco8J_V3_HOME_Atualizado.ino numa serial virtual: as mesmas
respostas, os limites, a posicao "desconhecida", CONFIRMHOME/ARM, o HOME que
desiste sem o J8 e a linha com mais de 127 caracteres.

Tambem imita o tempo: cada mensagem para os servos prende o Arduino (9600
baud por software) e o que chegar pelo USB nesse tempo se perde. Quem nao
espera a resposta antes de mandar a proxima linha perde comandos, como no
braco real.

  ros2 run rosie_arm_bridge fake_arm                     # sem a mao, como o braco de hoje
  ros2 run rosie_arm_bridge fake_arm --hand              # com a mao (J8)
  ros2 run rosie_arm_bridge fake_arm --hand --object -20 # objeto na mao a -20 graus do dedo
  ros2 run rosie_arm_bridge fake_arm --stuck 4           # J4 travado (J3..J8)
  ros2 run rosie_arm_bridge fake_arm --sag 4:5           # J4 cede 5 graus com o peso
  ros2 run rosie_arm_bridge fake_arm --arms both --hand  # dois bracos (Rosie_16J_V4.ino)
  ros2 run rosie_arm_bridge fake_arm --arms v7 --hand    # dois bracos, firmware v7.1 (o do both_arms.yaml)

Sinais, para testar o que acontece no meio do caminho:
  kill -USR1 <pid>   # o Arduino reinicia (J1/J2 sem PWM ate um novo enable)
  kill -USR2 <pid>   # monta ou tira a mao

Depois: ros2 launch rosie_arm_bridge real_arm.launch.py port:=<porta mostrada>
"""
import argparse
import math
import os
import pty
import re
import select
import signal
import time
import tty

from rosie_arm_bridge import protocol

LIM = (0, 270, 210, 200, 155, 175, 84, 175, 90)   # J8 (mao) 0-90 desde 2026-11-06; J6 0-100 desde 2026-11-20
HOME = (0, 70, 20, 110, 40, 80, 50, 95, 2)
BUS_BYTE = 10.0 / 9600.0      # segundos por byte falando com os servos
READ_TIMEOUT = 0.25
MAX_LINE = 127
FIFO = 2                      # bytes que a UART guarda enquanto as interrupcoes estao desligadas


class Firmware:
    """As funcoes do .ino, com os mesmos nomes de mensagem. Sem serial: `feed` recebe
    os caracteres e `take` devolve o texto respondido e o tempo gasto com os servos."""

    def __init__(self, hand=False, stuck=None, eeprom_ok=False, stop=None, closing=1.0, clock=time.monotonic,
                 sag=None, bus=True):
        self.clock = clock
        self.bus = bus               # False: nenhum servo J3..J8 responde (placa/cabo sem servos)
        self.sag = dict(sag or {})   # {servo: graus que ele fica abaixo do pedido (peso)}
        self.hand = hand
        self.stuck = stuck
        self.eeprom_ok = eeprom_ok
        self.stop, self.closing = stop, closing   # angulo do J8 em que um objeto trava a mao
        self.elapsed = 0.0
        self.out = []
        # onde os servos estao de verdade (nao muda quando o Arduino reinicia)
        self.phys_from = [float(a) for a in HOME]
        self.phys_to = [float(a) for a in HOME]
        self.phys_t0 = [0.0] * 9
        self.phys_time = [0.0] * 9
        self.boot()

    def boot(self):
        """setup(): tambem a cada reinicio."""
        self.pos = [0.0] * 9
        self.start_pos = [0.0] * 9
        self.target = [0.0] * 9
        self.speed = [30.0] * 9
        self.t0 = [0.0] * 9
        self.move_time = [1.0] * 9
        self.known = [False] * 9
        self.moving = [False] * 9
        self.pwm = False
        self.shutdown_pending = False
        self.home_pending = False
        self.bus_uncertain = False
        self.line = ''
        self.say('BRACO 8 JUNTAS V3.0')
        self.say('STATUS | J3:POS | J3:V20 | J3:A30 | HOME | SHUTDOWN | STOP')
        self.say('J1/J2: CONFIRMHOME e ARM somente apos conferir HOME fisicamente.')
        self.say('Ultimo SHUTDOWN confirmado (nao prova posicao fisica)' if self.eeprom_ok
                 else 'Ultimo SHUTDOWN nao confirmado; PWM bloqueado')
        self.status()

    # ---------- tempo e servos ----------
    def now(self):
        return self.clock() + self.elapsed

    def say(self, text):
        self.out.append(text)

    def take(self):
        text = ''.join(t + '\r\n' for t in self.out).encode()
        busy = self.elapsed
        self.out, self.elapsed = [], 0.0
        return text, busy

    def present(self, j):
        return self.bus and (3 <= j <= 7 or (j == 8 and self.hand))

    def servo_at(self, j):
        """Onde o servo esta de verdade agora."""
        f = 1.0
        if self.phys_time[j] > 0:
            f = min((self.now() - self.phys_t0[j]) / self.phys_time[j], 1.0)
        a = self.phys_from[j] + (self.phys_to[j] - self.phys_from[j]) * f
        if (j == 8 and self.stop is not None
                and (self.phys_from[j] - self.stop) * self.closing <= 0 < (a - self.stop) * self.closing):
            a = self.stop
        return a

    def bus_move(self, j, a, ms):
        self.elapsed += 10 * BUS_BYTE
        if not self.present(j) or j == self.stuck:
            return
        self.phys_from[j] = self.servo_at(j)
        self.phys_to[j], self.phys_t0[j], self.phys_time[j] = a - self.sag.get(j, 0.0), self.now(), ms / 1000.0

    def read_bus(self, j):
        """A posicao do servo (a escala do firmware: 1000 unidades = 240 graus) ou None."""
        self.elapsed += 6 * BUS_BYTE
        if not self.present(j):
            self.elapsed += READ_TIMEOUT
            return None
        self.elapsed += 8 * BUS_BYTE + 0.001
        return round(self.servo_at(j) * 1000.0 / 240.0) * 240.0 / 1000.0

    # ---------- funcoes do .ino ----------
    @staticmethod
    def in_range(j, a):
        return 1 <= j <= 8 and math.isfinite(a) and 0 <= a <= LIM[j]

    def update_motion(self):
        now = self.now()
        for j in range(1, 9):
            if self.moving[j]:
                f = (now - self.t0[j]) / self.move_time[j]
                if f >= 1:
                    f = 1.0
                    self.moving[j] = False
                self.pos[j] = self.start_pos[j] + (self.target[j] - self.start_pos[j]) * f

    def mark_dirty(self):
        self.eeprom_ok = False
        self.shutdown_pending = False

    def print_position(self, j):
        text = f'J{j}: '
        if not self.known[j]:
            text += 'DESCONHECIDA'
        else:
            text += f'{self.pos[j]:.1f} graus ({"estimada" if j <= 2 else "ultima leitura/estimada"})'
        text += f' | max={LIM[j]} | V={self.speed[j]:.1f}'
        if self.moving[j]:
            text += ' | MOVENDO'
        self.say(text)

    def read_valid(self, j):
        a = self.read_bus(j)
        return a if a is not None and self.in_range(j, a) else None

    def status(self):
        self.update_motion()
        for j in range(3, 9):
            if not self.moving[j]:
                a = self.read_valid(j)
                if a is not None:
                    self.pos[j], self.known[j] = a, True
                else:
                    self.known[j] = False
                    self.say(f'Falha feedback J{j}')
        for j in range(1, 9):
            self.print_position(j)
        self.say(f'PWM habilitado: {"SIM" if self.pwm else "NAO"}')
        if self.bus_uncertain:
            self.say('ATENCAO: parada dos servos BUS nao confirmada')

    def move_joint(self, j, a):
        if not self.in_range(j, a):
            self.say('ERRO: angulo fora do limite')
            return False
        if not self.known[j]:
            self.say('ERRO: posicao desconhecida; consulte STATUS')
            return False
        if j <= 2 and not self.pwm:
            self.say('ERRO: envie ARM apos conferir J1/J2 fisicamente em HOME')
            return False
        self.update_motion()
        distance = abs(a - self.pos[j])
        if distance < 0.1:
            return True      # sem resposta nenhuma, como no .ino
        ms = max(math.ceil(distance * 1000.0 / self.speed[j]), 20)
        if j >= 3 and ms > 30000:
            self.say('ERRO: tempo > 30s; aumente V ou divida movimento')
            return False
        self.mark_dirty()
        self.start_pos[j], self.target[j], self.t0[j], self.move_time[j] = self.pos[j], a, self.now(), ms / 1000.0
        if j >= 3:
            self.bus_move(j, a, ms)
        self.moving[j] = True
        self.say(f'J{j} -> {a:.1f} graus, {ms} ms')
        return True

    def stop_request(self):
        self.update_motion()
        for j in (1, 2):
            self.moving[j] = False
            self.target[j] = self.pos[j]
        for j in range(3, 9):
            self.moving[j] = False
            self.known[j] = False
        self.home_pending = self.shutdown_pending = False
        self.bus_uncertain = True
        self.eeprom_ok = False
        self.say('STOP: J1/J2 mantidas na posicao estimada.')
        self.say('J3..J8: movimento pode CONTINUAR! Use E-STOP fisico se necessario.')

    def start_home(self, shutdown):
        self.update_motion()
        if not self.pwm:
            self.say('HOME requer ARM e verificacao fisica de J1/J2')
            return
        for j in range(3, 9):
            a = self.read_valid(j)
            if a is None:
                self.say(f'HOME abortado: leitura/limite J{j}')
                return
            self.pos[j], self.known[j], self.moving[j] = a, True, False
        old = list(self.speed)
        self.speed = [10.0] * 9
        ok = all([self.move_joint(j, HOME[j]) for j in range(1, 9)])
        self.speed = old
        self.home_pending, self.shutdown_pending = ok, ok and shutdown
        self.say('HOME iniciado; aguarde mensagem de conclusao' if ok
                 else 'HOME parcial: verifique estado antes de continuar')

    def check_home(self):
        if not self.home_pending or any(self.moving[1:]):
            return
        ok = True
        for j in range(3, 9):
            a = self.read_bus(j)
            if a is None or abs(a - HOME[j]) > 3.0:
                ok, self.known[j] = False, False
            else:
                self.pos[j], self.known[j] = a, True
        if ok:
            self.say('HOME concluido (J1/J2 somente estimados).')
            if self.shutdown_pending:
                self.eeprom_ok = True
                self.say('PRONTO PARA DESLIGAR manualmente, apos verificar J1/J2.')
        else:
            self.say('HOME NAO confirmado: confira feedback BUS.')
        self.home_pending = self.shutdown_pending = False

    def command_one(self, text):
        s = text.strip(' \t')
        if not s:
            return
        word = s.upper()
        if word == 'STATUS':
            self.status()
        elif word == 'HOME':
            self.start_home(False)
        elif word == 'SHUTDOWN':
            self.start_home(True)
        elif word == 'STOP':
            self.stop_request()
        elif word == 'CONFIRMHOME':
            if self.pwm:
                self.say('Desabilite PWM antes de confirmar HOME')
            else:
                self.eeprom_ok = True
                self.say('HOME fisico J1/J2 declarado pelo operador. Agora use ARM.')
        elif word == 'ARM':
            if not self.eeprom_ok:
                self.say('ARM recusado: desligamento anterior nao confirmado.')
            elif self.pwm:
                self.say('PWM ja habilitado')
            else:
                self.pwm = True
                self.known[1] = self.known[2] = True
                self.pos[1], self.pos[2] = float(HOME[1]), float(HOME[2])
                self.say('ARM: PWM habilitado. Posicao J1/J2 presumida HOME.')
        elif word == 'DISARM':
            self.pwm = False
            self.known[1] = self.known[2] = False
            self.eeprom_ok = False
            self.say('PWM desligado; motores podem perder torque')
        elif word[0] != 'J':
            self.say('Comando desconhecido')
        else:
            self.joint_command(word)

    def joint_command(self, word):
        m = re.match(r'J([+-]?\d+):(.*)$', word)
        if not m or not 1 <= int(m.group(1)) <= 8:
            self.say('Junta invalida')
            return
        j, rest = int(m.group(1)), m.group(2)
        if rest == 'POS':
            if j >= 3:
                a = self.read_valid(j)
                if a is not None:
                    self.pos[j], self.known[j], self.moving[j] = a, True, False
                else:
                    self.known[j] = False
            self.print_position(j)
            return
        if rest[:1] not in ('A', 'V'):
            self.say('Use Jx:A, Jx:V ou Jx:POS')
            return
        try:
            value = float(rest[1:])
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            self.say('Valor invalido')
        elif rest[0] == 'V':
            if value <= 0 or value > 270:
                self.say('Velocidade deve ser >0 e <=270')
            else:
                self.speed[j] = value
                self.say('Velocidade atualizada')
        else:
            self.move_joint(j, value)

    def process_line(self, line):
        for part in line.split(','):
            self.command_one(part)

    def feed(self, data):
        """loop(): junta os caracteres e executa cada linha. O que vier depois de uma
        linha que falou com os servos fica para a proxima chamada. Devolve o que sobrou."""
        for i, c in enumerate(data):
            c = chr(c)
            if c in '\r\n':
                if self.line:
                    line, self.line = self.line, ''
                    self.process_line(line)
                    if self.elapsed > 0:
                        return data[i + 1:]
            elif len(self.line) < MAX_LINE:
                self.line += c
            else:
                self.line = ''
                self.say('Linha longa demais')
        return b''

    def tick(self):
        self.update_motion()
        self.check_home()


# Rosie_16J_V4.ino (firmware dos dois bracos, do Joao, 2026-11-25): indices 1..16 como no .ino
# (1..8 = JD1..JD8, braco direito; 9..16 = JE1..JE8, esquerdo).
LIM16 = (0, 270, 210, 200, 155, 175, 84, 175, 87, 270, 220, 200, 155, 175, 84, 175, 84)
HOME16 = (0, 70, 20, 110, 40, 80, 20, 80, 84, 206, 215, 67, 60, 85, 25, 80, 80)
PWM16 = (1, 2, 9, 10)        # JD1/JD2 (D8/D9) e JE1/JE2 (D6/D7): pulso, sem leitura
MAX_LINE16 = 255             # line[256]; linha maior e jogada fora inteira


class Firmware16(Firmware):
    """Imita o Rosie_16J_V4.ino (--arms both). Mesmos tempos e servos de mentira da V4;
    a controladora Hiwonder tem os IDs 3..8 (direito) e 11..16 (esquerdo)."""

    def __init__(self, hand=False, left_hand=False, left_bus=True, eeprom_ok=False, clock=time.monotonic, **kw):
        self.left_hand, self.left_bus = left_hand, left_bus
        self.overflow = False
        super().__init__(hand=hand, eeprom_ok=eeprom_ok, clock=clock, **kw)

    def boot(self):
        n = 17
        self.phys_from = getattr(self, 'phys_from', None) or [float(a) for a in HOME16]
        self.phys_to = getattr(self, 'phys_to', None) or [float(a) for a in HOME16]
        if len(self.phys_from) != n:
            self.phys_from, self.phys_to = [float(a) for a in HOME16], [float(a) for a in HOME16]
            self.phys_t0, self.phys_time = [0.0] * n, [0.0] * n
        self.pos, self.start_pos, self.target = [0.0] * n, [0.0] * n, [0.0] * n
        self.speed, self.t0, self.move_time = [30.0] * n, [0.0] * n, [1.0] * n
        self.known, self.moving = [False] * n, [False] * n
        self.pwm = self.shutdown_pending = self.home_pending = self.bus_uncertain = False
        self.line, self.overflow = '', False
        self.say('ROSIE 16 JUNTAS V4.0')
        self.say('STATUS | JD3:POS | JE3:V20 | JE3:A30 | HOME | SHUTDOWN | STOP')
        self.say('JD1/JD2/JE1/JE2: CONFIRMHOME e ARM somente apos conferir HOME fisicamente.')
        self.say('Ultimo SHUTDOWN confirmado (nao prova posicao fisica)' if self.eeprom_ok
                 else 'Ultimo SHUTDOWN nao confirmado; PWM bloqueado')
        self.status()

    # ---------- servos ----------
    @staticmethod
    def is_pwm(j):
        return j in PWM16

    @staticmethod
    def name(j):
        return f'JD{j}' if j <= 8 else f'JE{j - 8}'

    def present(self, j):
        if 3 <= j <= 7:
            return True
        if j == 8:
            return self.hand
        if 11 <= j <= 15:
            return self.left_bus
        return j == 16 and self.left_bus and self.left_hand

    def bus_move(self, j, a, ms):
        # busUnits corta no limite do motor
        a = min(round(a * 1000.0 / 240.0), math.floor(LIM16[j] * 1000.0 / 240.0)) * 240.0 / 1000.0
        super().bus_move(j, a, ms)

    def read_bus(self, j):
        if self.is_pwm(j):
            return None
        return super().read_bus(j)

    # ---------- funcoes do .ino ----------
    @staticmethod
    def in_range(j, a):
        return 1 <= j <= 16 and math.isfinite(a) and 0 <= a <= LIM16[j]

    def update_motion(self):
        now = self.now()
        for j in range(1, 17):
            if self.moving[j]:
                f = (now - self.t0[j]) / self.move_time[j]
                if f >= 1:
                    f = 1.0
                    self.moving[j] = False
                self.pos[j] = self.start_pos[j] + (self.target[j] - self.start_pos[j]) * f

    def print_position(self, j):
        text = f'{self.name(j)}: '
        if not self.known[j]:
            text += 'DESCONHECIDA'
        else:
            text += f'{self.pos[j]:.1f} graus ({"estimada" if self.is_pwm(j) else "ultima leitura/estimada"})'
        text += f' | max={LIM16[j]} | V={self.speed[j]:.1f}'
        if self.moving[j]:
            text += ' | MOVENDO'
        self.say(text)

    def status(self):
        self.update_motion()
        for j in range(1, 17):
            if not self.is_pwm(j) and not self.moving[j]:
                a = self.read_valid(j)
                if a is not None:
                    self.pos[j], self.known[j] = a, True
                else:
                    self.known[j] = False
                    self.say(f'Falha feedback {self.name(j)}')
        for j in range(1, 17):
            self.print_position(j)
        self.say(f'PWM habilitado: {"SIM" if self.pwm else "NAO"}')
        if self.bus_uncertain:
            self.say('ATENCAO: parada dos servos BUS nao confirmada')

    def move_joint(self, j, a):
        if not self.in_range(j, a):
            self.say('ERRO: angulo fora do limite')
            return False
        if not self.known[j]:
            self.say('ERRO: posicao desconhecida; consulte STATUS')
            return False
        if self.is_pwm(j) and not self.pwm:
            self.say('ERRO: envie ARM apos conferir JD1/JD2/JE1/JE2 fisicamente em HOME')
            return False
        self.update_motion()
        distance = abs(a - self.pos[j])
        if distance < 0.1:
            return True
        ms = max(math.ceil(distance * 1000.0 / self.speed[j]), 20)
        if not self.is_pwm(j) and ms > 30000:
            self.say('ERRO: tempo > 30s; aumente V ou divida movimento')
            return False
        self.mark_dirty()
        self.start_pos[j], self.target[j], self.t0[j], self.move_time[j] = self.pos[j], a, self.now(), ms / 1000.0
        if not self.is_pwm(j):
            self.bus_move(j, a, ms)
        self.moving[j] = True
        self.say(f'{self.name(j)} -> {a:.1f} graus, {ms} ms')
        return True

    def stop_request(self):
        self.update_motion()
        for j in range(1, 17):
            if self.is_pwm(j):
                self.moving[j] = False
                self.target[j] = self.pos[j]
        for j in range(1, 17):
            if not self.is_pwm(j):
                self.moving[j] = False
                self.known[j] = False
        self.home_pending = self.shutdown_pending = False
        self.bus_uncertain = True
        self.eeprom_ok = False
        self.say('STOP: JD1/JD2/JE1/JE2 mantidas na posicao estimada.')
        self.say('JD3..JD8 e JE3..JE8: movimento pode CONTINUAR! Use E-STOP fisico se necessario.')

    def start_home(self, shutdown):
        self.update_motion()
        if not self.pwm:
            self.say('HOME requer ARM e verificacao fisica de JD1/JD2/JE1/JE2')
            return
        for j in range(1, 17):
            if self.is_pwm(j):
                continue
            a = self.read_valid(j)
            if a is None:
                self.say(f'HOME abortado: leitura/limite {self.name(j)}')
                return
            self.pos[j], self.known[j], self.moving[j] = a, True, False
        old = list(self.speed)
        self.speed = [10.0] * 17
        ok = all([self.move_joint(j, HOME16[j]) for j in range(1, 17)])
        self.speed = old
        self.home_pending, self.shutdown_pending = ok, ok and shutdown
        self.say('HOME iniciado; aguarde mensagem de conclusao' if ok
                 else 'HOME parcial: verifique estado antes de continuar')

    def check_home(self):
        if not self.home_pending or any(self.moving[1:]):
            return
        ok = True
        for j in range(1, 17):
            if self.is_pwm(j):
                continue
            a = self.read_bus(j)
            if a is None or abs(a - HOME16[j]) > 3.0:
                ok, self.known[j] = False, False
            else:
                self.pos[j], self.known[j] = a, True
        if ok:
            self.say('HOME concluido (JD1/JD2/JE1/JE2 somente estimados).')
            if self.shutdown_pending:
                self.eeprom_ok = True
                self.say('PRONTO PARA DESLIGAR manualmente, apos verificar JD1/JD2/JE1/JE2.')
        else:
            self.say('HOME NAO confirmado: confira feedback BUS.')
        self.home_pending = self.shutdown_pending = False

    def command_one(self, text):
        s = text.strip(' \t')
        if not s:
            return
        word = s.upper()
        if word == 'STATUS':
            self.status()
        elif word == 'HOME':
            self.start_home(False)
        elif word == 'SHUTDOWN':
            self.start_home(True)
        elif word == 'STOP':
            self.stop_request()
        elif word == 'CONFIRMHOME':
            if self.pwm:
                self.say('Desabilite PWM antes de confirmar HOME')
            else:
                self.eeprom_ok = True
                self.say('HOME fisico JD1/JD2/JE1/JE2 declarado pelo operador. Agora use ARM.')
        elif word == 'ARM':
            if not self.eeprom_ok:
                self.say('ARM recusado: desligamento anterior nao confirmado.')
            elif self.pwm:
                self.say('PWM ja habilitado')
            else:
                for j in PWM16:
                    self.known[j], self.pos[j], self.moving[j] = True, float(HOME16[j]), False
                self.pwm = True
                self.eeprom_ok = False           # o .ino novo marca DIRTY depois do ARM
                self.say('ARM: PWM habilitado. Posicao JD1/JD2/JE1/JE2 presumida HOME.')
        elif word == 'DISARM':
            for j in PWM16:
                self.known[j] = self.moving[j] = False
            self.pwm = self.home_pending = self.shutdown_pending = False
            self.eeprom_ok = False
            self.say('PWM desligado; motores podem perder torque')
        elif word[0] != 'J':
            self.say('Comando desconhecido')
        else:
            self.joint_command(word)

    def joint_command(self, word):
        if len(word) < 4 or word[1] not in 'DE' or not '1' <= word[2] <= '8' or word[3] != ':':
            self.say('Use JD1..JD8 ou JE1..JE8')
            return
        j = int(word[2]) + (8 if word[1] == 'E' else 0)
        rest = word[4:]
        if rest == 'POS':
            if not self.is_pwm(j):
                a = self.read_valid(j)
                if a is not None:
                    self.pos[j], self.known[j], self.moving[j] = a, True, False
                else:
                    self.known[j] = False
            self.print_position(j)
            return
        if rest[:1] not in ('A', 'V'):
            self.say('Use JDx/JEx com :A, :V ou :POS')
            return
        try:
            value = float(rest[1:])
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            self.say('Valor invalido')
        elif rest[0] == 'V':
            if value <= 0 or value > 270:
                self.say('Velocidade deve ser >0 e <=270')
            else:
                self.speed[j] = value
                self.say('Velocidade atualizada')
        else:
            self.move_joint(j, value)

    def feed(self, data):
        """loop() do .ino novo: linha de ate 255 caracteres; maior e jogada fora inteira."""
        for i, c in enumerate(data):
            c = chr(c)
            if c in '\r\n':
                line, overflow = self.line, self.overflow
                self.line, self.overflow = '', False
                if not overflow and line:
                    self.process_line(line)
                    if self.elapsed > 0:
                        return data[i + 1:]
            elif self.overflow:
                continue
            elif len(self.line) < MAX_LINE16:
                self.line += c
            else:
                self.line, self.overflow = '', True
                self.say('Linha longa demais')
        return b''


class Firmware7(Firmware16):
    """Imita o Rosie_16J_V7.ino (--arms v7; a v7.1 adaptada para a ponte por padrao).

    Mesmos pinos, limites e HOME do Firmware16 (JD2 mudou do D9 para o D3, o que nao aparece
    na serial). O que muda: a leitura de um servo nao trava o Arduino (fica num "job" e a
    resposta sai depois); durante um job, so STATUS, STOP e DISARM sao aceitos ("BUS
    ocupado"); STATUS nao le os servos (STATUS:REAL le); HOME em etapas. v70=True imita a v7.0
    original: JDx:POS com a junta em movimento mostra a estimativa, sem ler o servo.
    """

    QUERY_TX = 6          # bytes do pedido de posicao
    REPLY = 8             # bytes da resposta

    def __init__(self, hand=False, left_hand=False, left_bus=True, eeprom_ok=False, clock=time.monotonic,
                 v70=False, **kw):
        self.v70 = v70
        self.job = self.cursor = self.query = 0
        self.job_ok = True
        self.query_at = self.reply_at = 0.0
        super().__init__(hand=hand, left_hand=left_hand, left_bus=left_bus, eeprom_ok=eeprom_ok, clock=clock, **kw)

    def boot(self):
        n = 17
        if len(getattr(self, 'phys_from', [])) != n:
            self.phys_from, self.phys_to = [float(a) for a in HOME16], [float(a) for a in HOME16]
            self.phys_t0, self.phys_time = [0.0] * n, [0.0] * n
        self.pos, self.start_pos, self.target = [0.0] * n, [0.0] * n, [0.0] * n
        self.speed, self.t0, self.move_time = [30.0] * n, [0.0] * n, [1.0] * n
        self.known, self.moving = [False] * n, [False] * n
        self.pwm = self.shutdown_pending = self.home_pending = self.bus_uncertain = False
        self.line, self.overflow = '', False
        self.job = self.cursor = self.query = 0
        self.say('ROSIE 16 JUNTAS V7.0' if self.v70 else 'ROSIE 16 JUNTAS V7.1')
        self.say('STATUS | STATUS:REAL | JD3:POS | JE3:V20 | JE3:A30 | HOME | SHUTDOWN | STOP')
        self.say('JD1/JD2/JE1/JE2: CONFIRMHOME e ARM somente apos conferir HOME fisicamente.')
        self.say('Ultimo SHUTDOWN confirmado (nao prova posicao fisica)' if self.eeprom_ok
                 else 'Ultimo SHUTDOWN nao confirmado; PWM bloqueado')
        self.status(True)          # leitura inicial antes de habilitar PWM

    # ---------- leitura sem travar (beginQuery / pollQuery) ----------
    def begin_query(self, j):
        self.elapsed += self.QUERY_TX * BUS_BYTE      # mandar o pedido trava (NeoSWSerial)
        self.query, self.query_at = j, self.now()
        self.reply_at = self.query_at + 0.002 + self.REPLY * BUS_BYTE

    def poll_query(self):
        """0 esperando, (1, angulo) resposta, -1 sem resposta em 250 ms."""
        j, now = self.query, self.now()
        if self.present(j):
            if now < self.reply_at:
                return 0
            self.query = 0
            return 1, round(self.servo_at(j) * 1000.0 / 240.0) * 240.0 / 1000.0
        if now - self.query_at < READ_TIMEOUT:
            return 0
        self.query = 0
        return -1

    def status(self, real=False):
        self.update_motion()
        self.say('STATUS:REAL - leitura BUS das juntas paradas' if real
                 else 'STATUS - posicoes armazenadas/estimadas; sem consulta BUS')
        if real:
            self.job, self.cursor, self.job_ok = 1, 1, True
            return
        for j in range(1, 17):
            self.print_position(j)
        self.say(f'PWM habilitado: {"SIM" if self.pwm else "NAO"}')
        if self.bus_uncertain:
            self.say('ATENCAO: parada dos servos BUS nao confirmada')

    def job_step(self):
        """Uma volta do checkHome() do .ino. Devolve True se andou."""
        if not self.job:
            return False
        if self.job == 4:
            if any(self.moving[1:]):
                return False
            self.job, self.cursor, self.job_ok = 5, 1, True
            self.say('HOME: verificacao final')
            return True
        if self.job == 3:
            if self.cursor <= 16:
                j = self.cursor
                old, keep = self.speed[j], self.shutdown_pending
                self.speed[j] = 10.0
                ok = self.move_joint(j, HOME16[j])
                self.shutdown_pending, self.speed[j] = keep, old
                self.cursor += 1
                if not ok:
                    self.job = 0
                    self.home_pending = self.shutdown_pending = False
                    self.say('HOME parcial; verifique')
                return True
            self.job = 4
            return True
        if self.query:
            j = self.query
            r = self.poll_query()
            if r == 0:
                return False
            a = r[1] if r != -1 else None
            ok = a is not None and self.in_range(j, a) and (self.job != 5 or abs(a - HOME16[j]) <= 3)
            self.known[j] = ok
            if ok:
                self.pos[j] = a
            else:
                self.job_ok = False
                self.say(f'Falha feedback {self.name(j)}')
            if self.job == 6:
                self.print_position(j)
                self.job = 0
                return True
            if self.job == 2 and not ok:
                self.job = 0
                self.home_pending = self.shutdown_pending = False
                self.say('HOME abortado')
                return True
            self.cursor += 1
            return True
        while self.cursor <= 16 and (self.is_pwm(self.cursor) or (self.job == 1 and self.moving[self.cursor])):
            self.cursor += 1
        if self.cursor <= 16:
            self.begin_query(self.cursor)
            return True
        if self.job == 1:
            self.job = 0
            self.status(False)
        elif self.job == 2:
            self.job, self.cursor = 3, 1
            self.say('HOME: envio de movimentos')
        elif self.job == 5:
            if self.job_ok:
                self.say('HOME concluido (PWM estimados)')
                if self.shutdown_pending:
                    self.eeprom_ok = True
                    self.say('PRONTO PARA DESLIGAR manualmente apos conferir PWM')
            else:
                self.say('HOME NAO confirmado')
            self.job = 0
            self.home_pending = self.shutdown_pending = False
        return True

    def tick(self):
        # o loop() do Arduino da muitas voltas enquanto o PC espera: anda ate parar
        for _ in range(200):
            self.update_motion()
            if not self.job_step():
                break

    def check_home(self):
        pass

    # ---------- comandos ----------
    def move_joint(self, j, a):
        if self.in_range(j, a) and not self.known[j]:
            self.say('ERRO: posicao desconhecida; consulte STATUS:REAL ou :POS')
            return False
        return super().move_joint(j, a)

    def stop_request(self):
        super().stop_request()
        self.job = self.query = 0

    def start_home(self, shutdown):
        if not self.pwm:
            self.say('HOME requer ARM')
            return
        if any(self.moving[1:]):
            self.say('Aguarde movimentos antes de HOME')
            return
        self.job, self.cursor, self.job_ok = 2, 1, True
        self.home_pending, self.shutdown_pending = True, shutdown
        self.say('HOME: leitura inicial')

    def command_one(self, text):
        s = text.strip(' \t')
        if not s:
            return
        word = s.upper()
        if word == 'STATUS':
            self.status(False)
        elif self.job and word not in ('STOP', 'DISARM'):
            self.say('BUS ocupado; aguarde conclusao ou STOP')
        elif word == 'STATUS:REAL':
            self.status(True)
        elif word == 'DISARM':
            for j in PWM16:
                self.known[j] = self.moving[j] = False
            self.job = self.query = 0
            self.pwm = self.home_pending = self.shutdown_pending = False
            self.eeprom_ok = False
            self.say('PWM desligado; motores podem perder torque')
        else:
            super().command_one(text)

    def joint_command(self, word):
        if len(word) >= 4 and word[1] in 'DE' and '1' <= word[2] <= '8' and word[3] == ':' and word[4:] == 'POS':
            j = int(word[2]) + (8 if word[1] == 'E' else 0)
            if not self.is_pwm(j):
                if self.v70 and self.moving[j]:
                    self.say('Junta em movimento; exibindo estimativa')
                else:
                    self.job, self.cursor = 6, j
                    self.begin_query(j)
                    return
            self.print_position(j)
            return
        super().joint_command(word)


def run(fw, master, args):
    flags = {'reset': False, 'hand': False}
    signal.signal(signal.SIGUSR1, lambda *_: flags.update(reset=True))
    signal.signal(signal.SIGUSR2, lambda *_: flags.update(hand=True))
    busy_until = 0.0
    pending = b''
    fifo = b''
    dropped = 0
    angled = 0
    while True:
        ready, _, _ = select.select([master], [], [], 0.002)
        now = time.monotonic()
        if ready:
            data = os.read(master, 4096)
            if now < busy_until and not args.no_drop:
                # o Arduino esta falando com os servos: quase tudo se perde
                keep = data[:max(0, FIFO - len(fifo))]
                fifo += keep
                dropped += len(data) - len(keep)
                if args.verbose and len(data) > len(keep):
                    print(f'{now:.2f} PERDEU {len(data) - len(keep)} bytes (total {dropped})', flush=True)
            else:
                fifo += data
        if now < busy_until:
            continue
        if pending:
            os.write(master, pending)
            pending = b''
        if flags['reset']:
            flags['reset'] = False
            print('o Arduino reiniciou', flush=True)
            fw.boot()
        if flags['hand']:
            flags['hand'] = False
            fw.hand = not fw.hand
            print('mao montada' if fw.hand else 'mao retirada', flush=True)
        fw.tick()
        if fifo:
            if args.verbose:
                print(f'{now:.2f} <- {fifo!r}', flush=True)
            if args.corrupt and b':A' in fifo:
                angled += 1
                if angled % args.corrupt == 0:
                    i = fifo.index(b':A') + 2
                    fifo = fifo[:i] + fifo[i + 1:]
                    print(f'{now:.2f} CORROMPEU -> {fifo!r}', flush=True)
            fifo = fw.feed(fifo)
        pending, busy = fw.take()
        if args.verbose and pending:
            print(pending.decode(errors='ignore'), end='', flush=True)
        busy_until = now + busy


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default='', help='yaml do braco (padrao: o do pacote; so para --object)')
    parser.add_argument('--hand', action='store_true', help='a mao (J8) esta montada')
    parser.add_argument('--object', type=float, default=None,
                        help='angulo do dedo (graus da junta) em que um objeto trava a mao')
    parser.add_argument('--stuck', type=int, default=None, help='servo travado (3 a 8; J1/J2 nao tem leitura; com --arms both, 3..8 ou 11..16)')
    parser.add_argument('--sag', action='append', default=[], metavar='J:GRAUS',
                        help='servo que cede com o peso: fica GRAUS abaixo do pedido (ex.: --sag 4:5)')
    parser.add_argument('--eeprom-ok', action='store_true', help='o ultimo SHUTDOWN foi confirmado')
    parser.add_argument('--no-drop', action='store_true', help='nao perde o que chega com o Arduino ocupado')
    parser.add_argument('--corrupt', type=int, default=0,
                        help='a cada N linhas com angulo, perde uma letra (J3:A115 vira J3:A15)')
    parser.add_argument('--arms', choices=('right', 'both', 'v7'), default='right',
                        help='both: os dois bracos no mesmo Arduino (Rosie_16J_V4); v7: Rosie_16J_V7 '
                             '(v7.1, adaptada para a ponte; --v70 = a v7.0 original)')
    parser.add_argument('--v70', action='store_true', help='--arms v7: a v7.0 original (POS em movimento = estimativa)')
    parser.add_argument('--left-hand', action='store_true', help='--arms both: a mao do braco esquerdo (JE8, ID 16) responde')
    parser.add_argument('--left-bus', choices=('yes', 'none'), default='yes',
                        help='--arms both: none = nenhum servo do braco esquerdo (IDs 11..16) responde')
    parser.add_argument('--link', default='', help='cria um atalho com este nome para a porta')
    parser.add_argument('--verbose', action='store_true', help='mostra cada linha recebida e respondida')
    args = parser.parse_args()

    stop, closing = None, 1.0
    if args.object is not None:
        path = args.config
        if not path:
            from ament_index_python.packages import get_package_share_directory
            path = os.path.join(get_package_share_directory('rosie_arm_bridge'), 'config', 'right_arm.yaml')
        g = protocol.load(path).gripper
        stop = g.motor.to_motor(math.radians(args.object))
        closing = 1.0 if g.motor.to_motor(g.closed) > g.motor.to_motor(g.open) else -1.0

    master, slave = pty.openpty()
    tty.setraw(slave)   # sem eco nem troca de \n
    port = os.ttyname(slave)
    if args.link:
        if os.path.islink(args.link):
            os.remove(args.link)
        os.symlink(port, args.link)
        port = args.link
    arms = {'both': 'dois bracos, ', 'v7': 'dois bracos v7, '}.get(args.arms, '')
    print(f'fake_arm na porta {port} ({arms}{"com" if args.hand else "sem"} a mao), pid {os.getpid()}', flush=True)
    sag = {int(j): float(deg) for j, deg in (item.split(':') for item in args.sag)}
    if args.arms == 'v7':
        fw = Firmware7(args.hand, args.left_hand, args.left_bus == 'yes', args.eeprom_ok, v70=args.v70,
                       stuck=args.stuck, stop=stop, closing=closing, sag=sag)
    elif args.arms == 'both':
        fw = Firmware16(args.hand, args.left_hand, args.left_bus == 'yes', args.eeprom_ok,
                        stuck=args.stuck, stop=stop, closing=closing, sag=sag)
    else:
        fw = Firmware(args.hand, args.stuck, args.eeprom_ok, stop, closing, sag=sag)
    run(fw, master, args)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
