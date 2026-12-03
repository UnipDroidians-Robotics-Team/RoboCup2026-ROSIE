"""Firmware dos dois bracos: manda os mesmos comandos ao .ino real (compilado no PC) e ao
fake_arm e compara as respostas.
  Rosie_16J_V4: build16.sh -> ino_host16, fake Firmware16 (padrao)
  Rosie_16J_V7: build7.sh -> ino_host7, fake Firmware7: FW=v7 (v7.1) ou FW=v70 (v7.0 original)"""
import os, re, select, subprocess, sys, termios, time
from rosie_arm_bridge.fake_arm import Firmware16, Firmware7
FW = os.environ.get('FW', '')
HOST = 'ino_host7' if FW.startswith('v7') else 'ino_host16'


def run_ino(cmds, env):
    p = subprocess.Popen([os.environ.get('INO_HOST') or os.path.join(os.path.dirname(os.path.abspath(__file__)), HOST)],
                         stdout=subprocess.PIPE, env={**os.environ, **env, 'WAIT': '300'})
    name = p.stdout.readline().decode().strip()
    fd = os.open(name, os.O_RDWR | os.O_NOCTTY)
    t = termios.tcgetattr(fd); t[3] = 0; t[0] = 0; t[1] = 0; termios.tcsetattr(fd, termios.TCSANOW, t)

    def collect(quiet):
        buf = b''; last = time.monotonic()
        while time.monotonic() - last < quiet:
            r, _, _ = select.select([fd], [], [], 0.01)
            if r:
                buf += os.read(fd, 4096); last = time.monotonic()
        return buf.decode().splitlines()
    # o v7 le os 12 servos sem escrever nada ate o fim: espera mais
    out = [('(boot)', collect((3.0 if env.get('LEFTBUS') == 'none' else 1.0) + (2.0 if FW.startswith('v7') else 0.0)))]
    for c in cmds:
        if isinstance(c, float):
            time.sleep(c); out.append((f'(espera {c})', collect(0.05))); continue
        os.write(fd, c.encode() + b'\n')
        out.append((c, collect(0.45)))
    p.kill(); os.close(fd)
    return out


def spin(fw, dt):
    """O loop() do Arduino roda o tempo todo (o v7 le os servos aos poucos, volta a volta)."""
    end = time.monotonic() + dt
    while time.monotonic() < end:
        fw.tick()
        time.sleep(0.002)


def run_fake(cmds, hand, left_hand, left_bus):
    if FW.startswith('v7'):
        fw = Firmware7(hand=hand, left_hand=left_hand, left_bus=left_bus, v70=FW == 'v70')
        spin(fw, 3.0)            # a leitura inicial dos 12 servos
    else:
        fw = Firmware16(hand=hand, left_hand=left_hand, left_bus=left_bus)
    out = [('(boot)', fw.take()[0].decode().splitlines())]
    for c in cmds:
        if isinstance(c, float):
            if FW.startswith('v7'):
                spin(fw, c)
            else:
                time.sleep(c); fw.tick()
            out.append((f'(espera {c})', fw.take()[0].decode().splitlines())); continue
        rest = fw.feed(c.encode() + b'\n')
        while rest:
            rest = fw.feed(rest)
        text, busy = fw.take()
        # o run_ino espera 0,45 s sem resposta depois de cada comando: o relogio anda igual aqui
        if FW.startswith('v7'):
            time.sleep(busy); spin(fw, 0.45)
        else:
            time.sleep(busy + 0.45); fw.tick()
        more = fw.take()[0]
        out.append((c, (text + more).decode().splitlines()))
    return out


def norm(line):
    # float de 32 bits no C, 64 no Python: o tempo pode dar 1 ms de diferenca
    return re.sub(r'(\d+) ms$', lambda m: f'{int(m.group(1))//4*4}~ms', line)


BASE = ['STATUS', 'JD3:POS', 'JE3:POS', 'JD1:POS', 'JE1:POS', 'JD8:POS', 'JE8:POS', 'JD3:V10', 'JD3:A115', 0.7, 'JD3:POS',
        'JE3:V10,JE3:A60', 0.8, 'JE3:POS', 'JD1:A75', 'JE1:A200', 'ARM', 'CONFIRMHOME', 'ARM', 'ARM', 'CONFIRMHOME',
        'JD1:V10,JD1:A75', 0.7, 'JD1:POS', 'JE2:V10,JE2:A210', 0.7, 'JE2:POS', 'JE1:POS', 'JD6:A85', 'JE6:A85', 'JD8:A88',
        'JD3:V0', 'JD3:V300', 'JD3:V2,JD3:A0', 'JD3:V30', 'J3:POS', 'JD9:POS', 'JD0:POS', 'JX3:POS', 'JD:POS', 'JD3', 'PING',
        'JD3:X1', 'JD3:Aabc', 'JD3:A', 'JD3:V', 'JD3:POSX', 'jd3:pos', 'je4:pos', '  STATUS  ', 'status,jd4:pos',
        'JD3:A1e2', 0.6, 'JD3:POS', 'JD4:A45,JE4:A55', 0.5, 'JD4:POS,JE4:POS', 'X' * 300 + 'JD3:POS', 'X' * 255,
        'X' * 254 + ',', 'JD3:A50000', 'JD3:Anan', 'JD3:Ainf', 'JD3:V10.0,JD3:A100.0,JD4:V10.0,JD4:A41.0,JD1:POS']
TAIL = ['STOP', 'JD3:A100', 'JD1:POS', 'STATUS', 'JD3:POS', 'JD3:A100', 0.5, 'DISARM', 'JD1:A70', 'JD1:POS', 'JE1:POS',
        'STATUS', 'ARM', 'CONFIRMHOME', 'ARM', 'JD1:POS']
total = bad = 0
for label, cmds, env, hand, lhand, lbus in (
        ('sem as maos', BASE + ['HOME', 'SHUTDOWN'] + TAIL, {}, False, False, True),
        ('com as maos', BASE + ['JD8:A45', 1.8, 'JD8:POS', 'HOME', 12.0, 'SHUTDOWN', 1.0, 'STATUS', 'ARM'] + TAIL,
         {'HAND': '1', 'LHAND': '1'}, True, True, True),
        ('esquerdo sem servos', BASE[:30] + TAIL, {'HAND': '1', 'LEFTBUS': 'none'}, True, False, False)):
    a = run_ino(cmds, env)
    b = run_fake(cmds, hand, lhand, lbus)
    for (ca, ra), (cb, rb) in zip(a, b):
        total += 1
        if [norm(x) for x in ra] != [norm(x) for x in rb]:
            bad += 1
            print(f'[{label}] DIFERENTE em {ca!r}\n  .ino: {ra}\n  fake: {rb}')
    print(f'[{label}] {len(a)} passos comparados')
print(f'total {total}, diferentes {bad}')
sys.exit(1 if bad else 0)
