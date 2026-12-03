#!/usr/bin/env python3

import math
import time

import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient

from std_srvs.srv import Empty
from nav2_msgs.action import Spin
from action_msgs.msg import GoalStatus


class AutoLocalization(Node):

    def __init__(self):
        super().__init__('auto_localization')

        self.declare_parameter(
            'reinitialize_service',
            '/reinitialize_global_localization'
        )

        self.declare_parameter(
            'spin_action',
            '/spin'
        )

        # 2*pi = 360 graus
        self.declare_parameter(
            'spin_angle',
            2.0 * math.pi
        )

        self.declare_parameter(
            'time_allowance',
            60.0
        )

        self.declare_parameter(
            'startup_delay',
            3.0
        )

        self.declare_parameter(
            'delay_after_reinitialize',
            1.0
        )

        self.reinitialize_service = (
            self.get_parameter('reinitialize_service')
            .get_parameter_value()
            .string_value
        )

        self.spin_action_name = (
            self.get_parameter('spin_action')
            .get_parameter_value()
            .string_value
        )

        self.spin_angle = (
            self.get_parameter('spin_angle')
            .get_parameter_value()
            .double_value
        )

        self.time_allowance = (
            self.get_parameter('time_allowance')
            .get_parameter_value()
            .double_value
        )

        self.startup_delay = (
            self.get_parameter('startup_delay')
            .get_parameter_value()
            .double_value
        )

        self.delay_after_reinitialize = (
            self.get_parameter('delay_after_reinitialize')
            .get_parameter_value()
            .double_value
        )

        self.reinitialize_client = self.create_client(
            Empty,
            self.reinitialize_service
        )

        self.spin_client = ActionClient(
            self,
            Spin,
            self.spin_action_name
        )


    def run(self):

        self.get_logger().info(
            'Esperando AMCL ficar disponível...'
        )

        while rclpy.ok():

            if self.reinitialize_client.wait_for_service(
                timeout_sec=1.0
            ):
                break

            self.get_logger().info(
                f'Aguardando {self.reinitialize_service}...'
            )

        if not rclpy.ok():
            return False

        self.get_logger().info(
            'Serviço de localização global disponível.'
        )

        self.get_logger().info(
            'Esperando Behavior Server /spin...'
        )

        while rclpy.ok():

            if self.spin_client.wait_for_server(
                timeout_sec=1.0
            ):
                break

            self.get_logger().info(
                f'Aguardando action {self.spin_action_name}...'
            )

        if not rclpy.ok():
            return False

        self.get_logger().info(
            'Behavior Server disponível.'
        )

        if self.startup_delay > 0.0:

            self.get_logger().info(
                f'Aguardando {self.startup_delay:.1f}s '
                'antes da autolocalização...'
            )

            time.sleep(self.startup_delay)

        self.get_logger().info(
            'Iniciando localização global do AMCL...'
        )

        request = Empty.Request()

        future = self.reinitialize_client.call_async(request)

        rclpy.spin_until_future_complete(
            self,
            future
        )

        if future.exception() is not None:

            self.get_logger().error(
                'Erro ao chamar localização global: '
                f'{future.exception()}'
            )

            return False

        self.get_logger().info(
            'Partículas do AMCL reinicializadas.'
        )

        if self.delay_after_reinitialize > 0.0:

            self.get_logger().info(
                f'Aguardando '
                f'{self.delay_after_reinitialize:.1f}s...'
            )

            time.sleep(
                self.delay_after_reinitialize
            )

        degrees = math.degrees(self.spin_angle)

        self.get_logger().info(
            f'Iniciando giro de {degrees:.1f} graus...'
        )

        goal = Spin.Goal()

        goal.target_yaw = float(
            self.spin_angle
        )

        seconds = int(
            self.time_allowance
        )

        nanoseconds = int(
            (self.time_allowance - seconds) * 1e9
        )

        goal.time_allowance.sec = seconds
        goal.time_allowance.nanosec = nanoseconds

        send_goal_future = (
            self.spin_client.send_goal_async(goal)
        )

        rclpy.spin_until_future_complete(
            self,
            send_goal_future
        )

        goal_handle = send_goal_future.result()

        if goal_handle is None:

            self.get_logger().error(
                'Falha ao enviar goal para /spin.'
            )

            return False

        if not goal_handle.accepted:

            self.get_logger().error(
                'Goal de /spin foi rejeitado.'
            )

            return False

        self.get_logger().info(
            'Goal de giro aceito.'
        )

        result_future = (
            goal_handle.get_result_async()
        )

        rclpy.spin_until_future_complete(
            self,
            result_future
        )

        wrapped_result = result_future.result()

        if wrapped_result is None:

            self.get_logger().error(
                'Não foi possível obter resultado do /spin.'
            )

            return False

        if wrapped_result.status == GoalStatus.STATUS_SUCCEEDED:

            self.get_logger().info(
                '==================================='
            )

            self.get_logger().info(
                'AUTLOCALIZACAO FINALIZADA'
            )

            self.get_logger().info(
                '==================================='
            )

            return True

        self.get_logger().error(
            'Spin não terminou com sucesso. '
            f'Status: {wrapped_result.status}'
        )

        return False


def main(args=None):

    rclpy.init(args=args)

    node = AutoLocalization()

    try:
        node.run()

    except KeyboardInterrupt:
        pass

    finally:

        node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
