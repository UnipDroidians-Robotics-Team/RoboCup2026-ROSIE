#!/usr/bin/env python3
"""Interactive, read-only camera mounting tilt measurement from a selected floor."""
from __future__ import annotations

import argparse
import json
import os
import time

import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import CameraInfo, Image
from tf2_ros import Buffer, TransformException, TransformListener
from cv_bridge import CvBridge

from depth import image_depth_array, fit_floor, quaternion_matrix, roi_points, summarize


def stamp_ns(msg):
    return msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec


class CameraSamples(Node):
    def __init__(self, options):
        super().__init__('camera_tilt_diagnostic')
        self.options = options
        self.depth = self.color = self.info = None
        self.last_stamp = -1
        self.status = 'Aguardando RGB, profundidade alinhada, CameraInfo e TF interno da RealSense.'
        self.bridge = CvBridge()
        self.tf = Buffer()
        self.listener = TransformListener(self.tf, self)
        for name, kind, topic in (
            ('depth', Image, options.depth_topic),
            ('color', Image, options.color_topic),
            ('info', CameraInfo, options.info_topic),
        ):
            self.create_subscription(kind, topic,
                                     lambda msg, key=name: setattr(self, key, msg), qos_profile_sensor_data)

    def next_frame(self):
        depth, color, info = self.depth, self.color, self.info
        if depth is None or color is None or info is None:
            return None
        stamp = stamp_ns(depth)
        age = (self.get_clock().now().nanoseconds-stamp)/1e9
        if stamp <= 0 or not -.1 <= age <= .75:
            self.status = 'Imagem de profundidade antiga ou relógios incompatíveis.'
            return None
        if stamp <= self.last_stamp:
            return None
        if abs(stamp-stamp_ns(color)) > 100_000_000:
            self.status = 'Aguardando RGB e profundidade com diferença menor que 0,1 s.'
            return None
        if (not depth.header.frame_id
                or depth.header.frame_id != info.header.frame_id
                or depth.header.frame_id != color.header.frame_id
                or (depth.width, depth.height) != (info.width, info.height)
                or (depth.width, depth.height) != (color.width, color.height)):
            self.status = 'RGB/depth/CameraInfo incompatíveis: use profundidade alinhada à cor.'
            return None
        try:
            transform = self.tf.lookup_transform(self.options.camera_frame, depth.header.frame_id, Time())
            rotation = quaternion_matrix(transform.transform.rotation)
            array = image_depth_array(depth.data, depth.width, depth.height, depth.step,
                                      depth.encoding, depth.is_bigendian)
            bgr = self.bridge.imgmsg_to_cv2(color, desired_encoding='bgr8')
        except TransformException:
            self.status = f'Aguardando TF interno: {self.options.camera_frame} <- {depth.header.frame_id}.'
            return None
        except (ValueError, TypeError, RuntimeError) as exc:
            self.status = f'Imagem/TF inválido: {exc}'
            return None
        self.last_stamp = stamp
        self.status = 'Imagens prontas.'
        return array, bgr, info, rotation


class Preview:
    """Tk preview: works with this workspace's headless OpenCV build."""
    def __init__(self, roi=None):
        import tkinter as tk
        from PIL import Image as PILImage, ImageTk
        self.tk, self.PILImage, self.ImageTk = tk, PILImage, ImageTk
        self.root = tk.Tk()
        self.root.title('Rosie — medir inclinação da câmera (somente leitura)')
        self.canvas = tk.Canvas(self.root, width=800, height=450, background='#202020', highlightthickness=0)
        self.canvas.pack()
        self.text = tk.StringVar(value='Aguardando câmera…')
        tk.Label(self.root, textvariable=self.text, wraplength=900, justify='left').pack(padx=10, pady=8)
        self.start_button = tk.Button(self.root, text='Medir região selecionada (Enter)', command=self.confirm)
        self.start_button.pack(pady=5)
        tk.Button(self.root, text='Fechar (Esc)', command=self.close).pack(pady=5)
        self.root.bind('<Return>', lambda event: self.confirm())
        self.root.bind('<Escape>', lambda event: self.close())
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.canvas.bind('<ButtonPress-1>', self.begin)
        self.canvas.bind('<B1-Motion>', self.drag)
        self.canvas.bind('<ButtonRelease-1>', self.end)
        self.closed = self.confirmed = False
        self.roi, self.origin, self.photo = roi, None, None
        self.scale, self.width, self.height = 1., 0, 0

    def close(self):
        if not self.closed:
            self.closed = True
            self.root.destroy()

    def confirm(self):
        if self.roi and self.width:
            self.confirmed = True
            self.start_button.configure(state='disabled')

    def point(self, event):
        return (max(0, min(self.width, int(event.x/self.scale))),
                max(0, min(self.height, int(event.y/self.scale))))

    def begin(self, event):
        if not self.confirmed and self.width:
            self.origin = self.point(event)

    def drag(self, event):
        if self.origin is not None and not self.confirmed:
            x, y = self.point(event)
            a, b = self.origin
            self.roi = (min(x, a), min(y, b), abs(x-a), abs(y-b))
            self.draw_roi()

    def end(self, event):
        self.drag(event)
        self.origin = None

    def draw_roi(self):
        self.canvas.delete('roi')
        if self.roi:
            x, y, w, h = self.roi
            self.canvas.create_rectangle(x*self.scale, y*self.scale, (x+w)*self.scale,
                                         (y+h)*self.scale, outline='#ffcc00', width=2, tags='roi')

    def show(self, bgr, pixels=None, inliers=None):
        import cv2
        self.height, self.width = bgr.shape[:2]
        self.scale = min(1., 1000/self.width, 650/self.height)
        view = bgr.copy()
        if pixels is not None:
            step = max(1, len(pixels)//1000)
            for (u, v), good in zip(pixels[::step], inliers[::step]):
                cv2.circle(view, (int(u), int(v)), 2, (0, 220, 0) if good else (0, 0, 255), -1)
        image = self.PILImage.fromarray(view[:, :, ::-1])
        image = image.resize((round(self.width*self.scale), round(self.height*self.scale)))
        self.photo = self.ImageTk.PhotoImage(image)
        self.canvas.configure(width=image.width, height=image.height)
        self.canvas.delete('image')
        self.canvas.create_image(0, 0, anchor='nw', image=self.photo, tags='image')
        self.canvas.tag_lower('image')
        self.draw_roi()

    def pump(self, message):
        if not self.closed:
            self.text.set(message)
            self.root.update()
        return not self.closed


def collect(node, options, preview):
    estimates = []
    started = last_fit = last_report = time.monotonic()
    measuring_since = None
    message = 'Arraste um retângulo SOMENTE sobre chão plano e pressione Enter. Rosie parada.'
    while rclpy.ok():
        rclpy.spin_once(node, timeout_sec=.02)
        if preview and not preview.pump(message):
            raise KeyboardInterrupt
        now = time.monotonic()
        selected = options.no_display or (preview and preview.confirmed)
        if selected and measuring_since is None:
            measuring_since = now
        if now - (measuring_since or started) > options.timeout:
            raise ValueError(f'Tempo esgotado. {message} {node.status}')
        if now-last_fit < .2:
            continue
        sample = node.next_frame()
        if sample is None:
            if now-last_report > 3:
                print(node.status, flush=True)
                last_report = now
            continue
        last_fit = now
        depth, bgr, info, rotation = sample
        if not selected:
            preview.show(bgr)
            continue
        roi = options.roi if options.no_display else preview.roi
        try:
            points, pixels = roi_points(depth, info.k, info.d, info.distortion_model, roi)
            estimate = fit_floor(points, rotation)
        except ValueError as exc:
            # Require a contiguous sequence of usable frames, not occasional
            # successful planes selected from an otherwise unreliable scene.
            estimates.clear()
            message = f'Medição rejeitada: {exc} Feche e selecione outra região para tentar novamente.'
            if preview:
                preview.show(bgr)
        else:
            estimates.append(estimate)
            message = (f'{len(estimates)}/{options.frames} frames | '
                       f'pitch {estimate["pitch_deg"]:+.2f}° | roll {estimate["roll_deg"]:+.2f}° | '
                       f'pontos do plano {estimate["inlier_fraction"]:.0%}. Verde: plano; vermelho: descartado.')
            if preview:
                preview.show(bgr, pixels, estimate['inlier_mask'])
            if len(estimates) >= options.frames:
                result = summarize(estimates)
                result.update(camera_frame=options.camera_frame, optical_frame=info.header.frame_id,
                              roi=list(roi), height_changed=False, urdf_changed=False,
                              yaw_estimated=False)
                return result
        if now-last_report > 1:
            print(message, flush=True)
            last_report = now
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--color-topic', default='/camera/camera/color/image_raw')
    parser.add_argument('--depth-topic', default='/camera/camera/aligned_depth_to_color/image_raw')
    parser.add_argument('--info-topic', default='/camera/camera/color/camera_info')
    parser.add_argument('--camera-frame', default='camera_link')
    parser.add_argument('--roi', type=int, nargs=4, metavar=('X', 'Y', 'WIDTH', 'HEIGHT'))
    parser.add_argument('--no-display', action='store_true', help='Exige --roi em pixels da imagem original.')
    parser.add_argument('--frames', type=int, default=30)
    parser.add_argument('--timeout', type=float, default=120.)
    options = parser.parse_args(argv)
    if options.frames < 20 or not np.isfinite(options.timeout) or options.timeout <= 0:
        parser.error('--frames deve ser >=20 e --timeout deve ser positivo e finito.')
    if options.no_display and options.roi is None:
        parser.error('--no-display exige --roi X Y WIDTH HEIGHT.')
    if not options.no_display and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        parser.error('Abra um terminal na sessão gráfica da Pandora, ou use --no-display --roi X Y WIDTH HEIGHT.')
    preview = node = None
    rclpy.init(args=[])
    try:
        if not options.no_display:
            preview = Preview(options.roi)
        node = CameraSamples(options)
        print('SOMENTE LEITURA. Sem comandos de movimento, publicação de TF ou edição do URDF.', flush=True)
        print('Use piso plano com a Rosie parada e apoiada normalmente. O plano não mede yaw.', flush=True)
        result = collect(node, options, preview)
        print('\nRESULTADO — estimativa absoluta para base_link -> camera_link:')
        print(json.dumps(result, indent=2, ensure_ascii=False))
        print(f'Pitch: {result["pitch_deg"]:+.2f} graus = {result["pitch_rad"]:+.6f} radianos')
        print(f'Roll:  {result["roll_deg"]:+.2f} graus = {result["roll_rad"]:+.6f} radianos')
        print('Pitch negativo = câmera para cima. Mantenha xyz e yaw atuais.')
        print('Variação 5–95% é repetibilidade, não garantia de exatidão. Repita em outra região do chão.')
        print('Nenhum arquivo alterado. Confira o resultado antes de aplicar ao URDF.')
        return 0
    except KeyboardInterrupt:
        print('Medição cancelada; nenhum arquivo alterado.')
        return 130
    except Exception as exc:
        print(f'Não foi possível concluir a calibração: {exc}', flush=True)
        return 1
    finally:
        if preview and not preview.closed:
            preview.close()
        if node:
            node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    raise SystemExit(main())
