#!/usr/bin/env python3
"""
safety_governor
---------------
ONDE TODA A DECISAO ACONTECE. Nenhum Arduino decide nada.

  /cmd_vel (teleop)  --+
                       |--> [satura + checa sensores] --> /cmd_vel_safe
  /ir_left /ir_right --+
  /ultrasonic --------+

Regras:
  - satura a velocidade linear em +-max_linear (teleop NUNCA passa disso)
  - se IR detecta OU distancia < stop_distance: trava SO' o movimento pra FRENTE
    (deixa re/giro pra o robo conseguir escapar)
  - watchdog: se o teleop sumir -> zera; se os sensores sumirem -> trata como obstaculo
"""
import rclpy
from rclpy.node import Node
from geometry_msgs.msg import Twist
from std_msgs.msg import Bool
from sensor_msgs.msg import Range


class SafetyGovernor(Node):
    def __init__(self):
        super().__init__('safety_governor')

        self.declare_parameter('cmd_in_topic', '/cmd_vel')
        self.declare_parameter('cmd_out_topic', '/cmd_vel_safe')
        self.declare_parameter('max_linear', 0.16)     # m/s  (LIMITE DURO)
        self.declare_parameter('max_angular', 1.0)     # rad/s
        self.declare_parameter('stop_distance', 0.60)  # m
        self.declare_parameter('cmd_timeout', 0.5)     # s (teleop sumiu)
        self.declare_parameter('sensor_timeout', 0.5)  # s (sensores sumiram)
        self.declare_parameter('rate', 30.0)

        self.max_lin = self.get_parameter('max_linear').value
        self.max_ang = self.get_parameter('max_angular').value
        self.stop_d = self.get_parameter('stop_distance').value
        self.cmd_timeout = self.get_parameter('cmd_timeout').value
        self.sensor_timeout = self.get_parameter('sensor_timeout').value

        self.lin = 0.0
        self.ang = 0.0
        self.t_cmd = self.get_clock().now()

        self.ir_dir = False
        self.ir_esq = False
        self.dist = float('inf')
        self.t_sensor = self.get_clock().now()

        self.pub = self.create_publisher(
            Twist, self.get_parameter('cmd_out_topic').value, 10)
        self.create_subscription(
            Twist, self.get_parameter('cmd_in_topic').value, self.cb_cmd, 10)
        self.create_subscription(Bool, '/ir_right', self.cb_ir_dir, 10)
        self.create_subscription(Bool, '/ir_left', self.cb_ir_esq, 10)
        self.create_subscription(Range, '/ultrasonic', self.cb_us, 10)

        self.create_timer(1.0 / self.get_parameter('rate').value, self.tick)
        self.get_logger().info(
            'safety_governor ativo | limite %.2f m/s | parada < %.2f m'
            % (self.max_lin, self.stop_d))

    def cb_cmd(self, msg):
        self.lin = msg.linear.x
        self.ang = msg.angular.z
        self.t_cmd = self.get_clock().now()

    def cb_ir_dir(self, msg):
        self.ir_dir = msg.data
        self.t_sensor = self.get_clock().now()

    def cb_ir_esq(self, msg):
        self.ir_esq = msg.data
        self.t_sensor = self.get_clock().now()

    def cb_us(self, msg):
        self.dist = msg.range
        self.t_sensor = self.get_clock().now()

    def _age(self, t):
        return (self.get_clock().now() - t).nanoseconds / 1e9

    def tick(self):
        out = Twist()

        # 1) watchdog do teleop
        if self._age(self.t_cmd) > self.cmd_timeout:
            lin, ang = 0.0, 0.0
        else:
            lin, ang = self.lin, self.ang

        # 2) saturacao dura: o teleop NUNCA ultrapassa esses limites
        lin = max(-self.max_lin, min(self.max_lin, lin))
        ang = max(-self.max_ang, min(self.max_ang, ang))

        # 3) sensores velhos -> trata como obstaculo (fail-safe)
        sensores_ok = self._age(self.t_sensor) < self.sensor_timeout
        obstaculo = (not sensores_ok) or self.ir_dir or self.ir_esq \
            or (self.dist < self.stop_d)

        # 4) bloqueio: trava SO' o movimento pra frente; re/giro continuam liberados
        if obstaculo and lin > 0.0:
            lin = 0.0

        out.linear.x = float(lin)
        out.angular.z = float(ang)
        self.pub.publish(out)


def main(args=None):
    rclpy.init(args=args)
    node = SafetyGovernor()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
