"""Manda os mesmos comandos ao .ino real (compilado no PC) e ao fake_arm e compara as respostas."""
import os, re, select, subprocess, sys, termios, time
from rosie_arm_bridge.fake_arm import Firmware

def run_ino(cmds, env):
    p = subprocess.Popen([os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ino_host')], stdout=subprocess.PIPE, env={**os.environ, **env, 'WAIT': '300'})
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
    out = [('(boot)', collect(1.0))]
    for c in cmds:
        if isinstance(c, float):
            time.sleep(c); out.append((f'(espera {c})', collect(0.05))); continue
        os.write(fd, c.encode() + b'\n')
        out.append((c, collect(0.45)))
    p.kill(); os.close(fd)
    return out

def run_fake(cmds, hand):
    fw = Firmware(hand=hand)
    out = [('(boot)', fw.take()[0].decode().splitlines())]
    for c in cmds:
        if isinstance(c, float):
            time.sleep(c); fw.tick(); out.append((f'(espera {c})', fw.take()[0].decode().splitlines())); continue
        rest = fw.feed(c.encode() + b'\n')
        while rest:
            rest = fw.feed(rest)
        text, busy = fw.take()
        time.sleep(busy); fw.tick()
        more = fw.take()[0]
        out.append((c, (text + more).decode().splitlines()))
    return out

def norm(line):
    # float de 32 bits no C, 64 no Python: o tempo pode dar 1 ms de diferenca
    return re.sub(r'(\d+) ms$', lambda m: f'{int(m.group(1))//4*4}~ms', line)

BASE = ['STATUS', 'J3:POS', 'J1:POS', 'J8:POS', 'J3:V10', 'J3:A115', 0.7, 'J3:POS', 'J1:A75', 'ARM', 'CONFIRMHOME', 'ARM', 'ARM',
        'CONFIRMHOME', 'J1:V10,J1:A75', 0.7, 'J1:POS', 'J2:V10,J2:A25', 0.7, 'J6:A101', 'J3:V0', 'J3:V300', 'J3:V2,J3:A0', 'J3:V30',
        'J9:POS', 'J0:POS', 'J:POS', 'J3', 'PING', 'J3:X1', 'J3:Aabc', 'J3:A', 'J3:V', 'J3:POSX', 'j3:pos', '  STATUS  ', 'status,j4:pos',
        'J3:A1e2', 0.6, 'J3:POS', 'J4:A45,J5:A85', 0.5, 'J4:POS,J5:POS', 'X' * 128 + 'J3:POS', 'X' * 127, 'J3:A50000', 'J3:Anan', 'J3:Ainf']
TAIL = ['STOP', 'J3:A100', 'J1:POS', 'STATUS', 'J3:POS', 'J3:A100', 0.5, 'DISARM', 'J1:A70', 'J1:POS', 'STATUS', 'ARM', 'CONFIRMHOME', 'ARM', 'J1:POS']
total = bad = 0
for label, cmds, hand in (('sem a mao', BASE + ['HOME', 'SHUTDOWN'] + TAIL, False),
                          ('com a mao', BASE + ['J8:A45', 1.8, 'J8:POS', 'HOME', 11.0, 'SHUTDOWN', 1.0, 'STATUS', 'ARM'] + TAIL, True)):
    a = run_ino(cmds, {'HAND': '1'} if hand else {})
    b = run_fake(cmds, hand)
    for (ca, ra), (cb, rb) in zip(a, b):
        total += 1
        if [norm(x) for x in ra] != [norm(x) for x in rb]:
            bad += 1
            print(f'[{label}] DIFERENTE em {ca!r}\n  .ino: {ra}\n  fake: {rb}')
    print(f'[{label}] {len(a)} passos comparados')
print(f'total {total}, diferentes {bad}')
sys.exit(1 if bad else 0)
