#!/usr/bin/env python3
"""Gera o mapa 2D (.pgm + .yaml do map_server) a partir de um mundo do Gazebo.

Pinta de preto as caixas e cilindros de colisao dos modelos estaticos do
.world que ficam na altura do robo (paredes e mesas inteiras, nao so as pernas:
o robo bateria no tampo se passasse por baixo). O que fica dentro das paredes,
a partir do ponto inicial do robo, vira livre (branco); o resto fica
desconhecido (cinza), como num mapa feito pelo slam_toolbox.

  python3 world_to_map.py worlds/rosie_tables.world maps/rosie_tables

Opcoes: --min-height e --max-height (faixa de altura do robo, padrao 0.05 a
1.5 m; --min-height 0.32 --max-height 0.32 da so o que o LiDAR ve),
--resolution (padrao 0.05 m), --start x y (padrao 0 0).
"""
import argparse
import math
import os
import xml.etree.ElementTree as ET
from collections import deque


def parse_pose(element):
    tag = element.find('pose') if element is not None else None
    if tag is None or not tag.text:
        return [0.0] * 6
    values = [float(v) for v in tag.text.split()]
    return values + [0.0] * (6 - len(values))


def compose(parent, child):
    # So posicao e giro em z (yaw): o mapa e 2D.
    px, py, pz, _, _, pyaw = parent
    cx, cy, cz, _, _, cyaw = child
    c, s = math.cos(pyaw), math.sin(pyaw)
    return [px + c * cx - s * cy, py + s * cx + c * cy, pz + cz, 0, 0, pyaw + cyaw]


def obstacles(world_file, low, high):
    """Lista de ('box', x, y, yaw, sx, sy) e ('cyl', x, y, raio) na faixa."""
    root = ET.parse(world_file).getroot()
    found = []
    for model in root.iter('model'):
        static = model.find('static')
        if static is None or static.text.strip() not in ('1', 'true'):
            continue
        model_pose = parse_pose(model)
        for link in model.findall('link'):
            link_pose = compose(model_pose, parse_pose(link))
            for col in link.findall('collision'):
                pose = compose(link_pose, parse_pose(col))
                geometry = col.find('geometry')
                box = geometry.find('box')
                cyl = geometry.find('cylinder')
                if box is not None:
                    sx, sy, sz = (float(v) for v in box.find('size').text.split())
                    if pose[2] - sz / 2 <= high and pose[2] + sz / 2 >= low:
                        found.append(('box', pose[0], pose[1], pose[5], sx, sy))
                elif cyl is not None:
                    radius = float(cyl.find('radius').text)
                    length = float(cyl.find('length').text)
                    if pose[2] - length / 2 <= high and pose[2] + length / 2 >= low:
                        found.append(('cyl', pose[0], pose[1], radius))
    return found


def is_inside(obstacle, x, y):
    if obstacle[0] == 'box':
        _, ox, oy, yaw, sx, sy = obstacle
        c, s = math.cos(-yaw), math.sin(-yaw)
        lx = c * (x - ox) - s * (y - oy)
        ly = s * (x - ox) + c * (y - oy)
        return abs(lx) <= sx / 2 and abs(ly) <= sy / 2
    _, ox, oy, radius = obstacle
    return (x - ox) ** 2 + (y - oy) ** 2 <= radius ** 2


def bounds(obstacle):
    if obstacle[0] == 'box':
        _, ox, oy, yaw, sx, sy = obstacle
        c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
        hx, hy = (c * sx + s * sy) / 2, (s * sx + c * sy) / 2
    else:
        _, ox, oy, hx = obstacle
        hy = hx
    return ox - hx, oy - hy, ox + hx, oy + hy


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('world')
    parser.add_argument('output', help='caminho sem extensao (gera .pgm e .yaml)')
    parser.add_argument('--min-height', type=float, default=0.05)
    parser.add_argument('--max-height', type=float, default=1.5)
    parser.add_argument('--resolution', type=float, default=0.05)
    parser.add_argument('--start', type=float, nargs=2, default=[0.0, 0.0])
    parser.add_argument('--margin', type=float, default=0.5)
    args = parser.parse_args()

    found = obstacles(args.world, args.min_height, args.max_height)
    if not found:
        raise SystemExit('nenhum obstaculo entre %.2f e %.2f m'
                         % (args.min_height, args.max_height))
    boxes = [bounds(o) for o in found]
    x0 = min(b[0] for b in boxes) - args.margin
    y0 = min(b[1] for b in boxes) - args.margin
    x1 = max(b[2] for b in boxes) + args.margin
    y1 = max(b[3] for b in boxes) + args.margin
    res = args.resolution
    width = int(math.ceil((x1 - x0) / res))
    rows = int(math.ceil((y1 - y0) / res))

    # grid[linha][coluna]; linha 0 = y mais baixo (vira a ultima linha da imagem)
    occupied = [[False] * width for _ in range(rows)]
    for o in found:
        bx0, by0, bx1, by1 = bounds(o)
        for r in range(max(0, int((by0 - y0) / res)), min(rows, int((by1 - y0) / res) + 1)):
            for c in range(max(0, int((bx0 - x0) / res)), min(width, int((bx1 - x0) / res) + 1)):
                if is_inside(o, x0 + (c + 0.5) * res, y0 + (r + 0.5) * res):
                    occupied[r][c] = True

    # Livre = tudo o que o robo alcanca a partir do ponto inicial sem passar
    # por obstaculo. Se o mundo nao for fechado, o mapa inteiro vira livre.
    free = [[False] * width for _ in range(rows)]
    start = (int((args.start[1] - y0) / res), int((args.start[0] - x0) / res))
    queue = deque([start])
    free[start[0]][start[1]] = True
    while queue:
        r, c = queue.popleft()
        for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nr, nc = r + dr, c + dc
            if 0 <= nr < rows and 0 <= nc < width and not free[nr][nc] \
                    and not occupied[nr][nc]:
                free[nr][nc] = True
                queue.append((nr, nc))

    pixels = bytearray()
    for r in reversed(range(rows)):
        for c in range(width):
            pixels.append(0 if occupied[r][c] else 254 if free[r][c] else 205)

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output + '.pgm', 'wb') as f:
        f.write(b'P5\n%d %d\n255\n' % (width, rows))
        f.write(bytes(pixels))
    with open(args.output + '.yaml', 'w', encoding='utf-8') as f:
        f.write('image: %s.pgm\n' % os.path.basename(args.output))
        f.write('mode: trinary\n')
        f.write('resolution: %.3f\n' % res)
        f.write('origin: [%.3f, %.3f, 0.0]\n' % (x0, y0))
        f.write('negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.25\n')
    print('%s.pgm: %dx%d, %d obstaculos' % (args.output, width, rows, len(found)))


if __name__ == '__main__':
    main()
