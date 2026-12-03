#!/usr/bin/env python3
"""
arduino_bridge
--------------
Ponte serial "burra" pros dois Arduinos. NAO toma nenhuma decisao.

  /cmd_vel_safe --> escreve "vl,va\n" nos DOIS Arduinos
  Arduino CAN  --> le "v,w\n"          --> integra pose --> /odom (+ TF)
  Arduino sens --> le "ir_d,ir_e,mm\n" --> /ir_right /ir_left /ultrasonic

Watchdog: se /cmd_vel_safe sumir, manda parada (0,0) -> defesa em profundidade
(o safety_governor ja faz o dele; aqui e' redundancia).
"""
import math
import serial

import rclpy
from rclpy.node import Node
from geometry_msgs.msg import Twist, TransformStamped
from nav_msgs.msg import Odometry
from std_msgs.msg import Bool
from sensor_msgs.msg import Range
from tf2_ros import TransformBroadcaster


class ArduinoBridge(Node):
    def __init__(self):
        super().__init__('arduino_bridge')

        self.declare_parameter('port_can', '/dev/ttyACM0')
        self.declare_parameter('port_sensor', '/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0')
        self.declare_parameter('baudrate', 115200)
        self.declare_parameter('cmd_topic', '/cmd_vel_safe')
        self.declare_parameter('send_rate', 25.0)
        self.declare_parameter('cmd_timeout', 0.5)
        self.declare_parameter('publish_tf', True)
        self.declare_parameter('odom_frame', 'odom')
        self.declare_parameter('base_frame', 'base_link')

        self.baud = self.get_parameter('baudrate').value
        self.cmd_timeout = self.get_parameter('cmd_timeout').value
        self.publish_tf = self.get_parameter('publish_tf').value
        self.odom_frame = self.get_parameter('odom_frame').value
        self.base_frame = self.get_parameter('base_frame').value

        # timeout=0 -> leitura nao-bloqueante
        self.ser_can = serial.Serial(self.get_parameter('port_can').value, self.baud, timeout=0)
        self.ser_sen = serial.Serial(self.get_parameter('port_sensor').value, self.baud, timeout=0)
        self.buf_can = b''
        self.buf_sen = b''

        self.last_lin = 0.0
        self.last_ang = 0.0
        self.t_cmd = self.get_clock().now()

        # estado da odometria
        self.x = 0.0
        self.y = 0.0
        self.theta = 0.0
        self.t_odom = self.get_clock().now()

        self.sub = self.create_subscription(
            Twist, self.get_parameter('cmd_topic').value, self.cb_cmd, 10)

        self.pub_odom = self.create_publisher(Odometry, '/odom', 10)
        self.pub_ir_d = self.create_publisher(Bool, '/ir_right', 10)
        self.pub_ir_e = self.create_publisher(Bool, '/ir_left', 10)
        self.pub_us = self.create_publisher(Range, '/ultrasonic', 10)
        self.tf_broadcaster = TransformBroadcaster(self) if self.publish_tf else None

        self.create_timer(1.0 / self.get_parameter('send_rate').value, self.write_cb)
        self.create_timer(0.005, self.read_cb)   # 200 Hz: bombeia a leitura serial

        self.get_logger().info('arduino_bridge ok')

    # ---------- escrita (ROS -> Arduinos) ----------
    def cb_cmd(self, msg):
        self.last_lin = msg.linear.x
        self.last_ang = msg.angular.z
        self.t_cmd = self.get_clock().now()

    def write_cb(self):
        dt = (self.get_clock().now() - self.t_cmd).nanoseconds / 1e9
        if dt > self.cmd_timeout:
            vl, va = 0.0, 0.0
        else:
            vl, va = self.last_lin, self.last_ang
        msg = ('%.4f,%.4f\n' % (vl, va)).encode()
        for ser, nome in ((self.ser_can, 'CAN'), (self.ser_sen, 'sensor')):
            try:
                ser.write(msg)
            except serial.SerialException as e:
                self.get_logger().error('serial %s: %s' % (nome, e))

    # ---------- leitura (Arduinos -> ROS) ----------
    def read_cb(self):
        for linha in self._read_lines('ser_can', 'buf_can'):
            self._handle_odom(linha)
        for linha in self._read_lines('ser_sen', 'buf_sen'):
            self._handle_sensores(linha)

    def _read_lines(self, ser_attr, buf_attr):
        ser = getattr(self, ser_attr)
        try:
            data = ser.read(ser.in_waiting or 0)
        except serial.SerialException:
            return []
        if not data:
            return []
        buf = getattr(self, buf_attr) + data
        partes = buf.split(b'\n')
        setattr(self, buf_attr, partes[-1])          # guarda o pedaco incompleto
        return [p.decode(errors='ignore').strip() for p in partes[:-1]]

    def _handle_odom(self, linha):
        partes = linha.split(',')
        if len(partes) != 2:
            return
        try:
            v = float(partes[0])
            w = float(partes[1])
        except ValueError:
            return

        now = self.get_clock().now()
        dt = (now - self.t_odom).nanoseconds / 1e9
        self.t_odom = now
        if dt <= 0.0 or dt > 0.5:                    # descarta dt estranho
            return

        # integracao (Euler) - mesma convencao do firmware antigo
        self.x += v * math.cos(self.theta) * dt
        self.y += v * math.sin(self.theta) * dt
        self.theta += w * dt

        qz = math.sin(self.theta / 2.0)
        qw = math.cos(self.theta / 2.0)

        odom = Odometry()
        odom.header.stamp = now.to_msg()
        odom.header.frame_id = self.odom_frame
        odom.child_frame_id = self.base_frame
        odom.pose.pose.position.x = self.x
        odom.pose.pose.position.y = self.y
        odom.pose.pose.orientation.z = qz
        odom.pose.pose.orientation.w = qw
        odom.twist.twist.linear.x = v
        odom.twist.twist.angular.z = w
        self.pub_odom.publish(odom)

        if self.tf_broadcaster is not None:
            t = TransformStamped()
            t.header.stamp = now.to_msg()
            t.header.frame_id = self.odom_frame
            t.child_frame_id = self.base_frame
            t.transform.translation.x = self.x
            t.transform.translation.y = self.y
            t.transform.rotation.z = qz
            t.transform.rotation.w = qw
            self.tf_broadcaster.sendTransform(t)

    def _handle_sensores(self, linha):
        partes = linha.split(',')
        if len(partes) != 3:
            return
        try:
            ir_d = partes[0] == '1'
            ir_e = partes[1] == '1'
            dist_m = int(partes[2]) / 1000.0
        except ValueError:
            return

        self.pub_ir_d.publish(Bool(data=ir_d))
        self.pub_ir_e.publish(Bool(data=ir_e))

        r = Range()
        r.header.stamp = self.get_clock().now().to_msg()
        r.header.frame_id = 'ultrasonic_link'
        r.radiation_type = Range.ULTRASOUND
        r.field_of_view = 0.5
        r.min_range = 0.2
        r.max_range = 2.0
        r.range = dist_m
        self.pub_us.publish(r)

    # ---------- shutdown ----------
    def destroy_node(self):
        stop = b'0.0000,0.0000\n'
        for ser in (getattr(self, 'ser_can', None), getattr(self, 'ser_sen', None)):
            try:
                if ser is not None and ser.is_open:
                    ser.write(stop)
                    ser.close()
            except Exception:
                pass
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = ArduinoBridge()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
