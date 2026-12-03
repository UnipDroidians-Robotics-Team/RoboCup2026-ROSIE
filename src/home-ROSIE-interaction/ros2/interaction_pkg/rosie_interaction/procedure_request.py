"""One-shot ROS 2 client used by the individual competition launch files."""

import sys

import rclpy
from rclpy.node import Node
from std_srvs.srv import Trigger

from .procedure_activation import PROCEDURES


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in PROCEDURES:
        raise SystemExit("Usage: procedure_request <procedure_name>")

    name = sys.argv[1]
    rclpy.init()
    node = Node("rosie_procedure_request")
    try:
        client = node.create_client(Trigger, f"/rosie/interaction/start_{name}")
        if not client.wait_for_service(timeout_sec=5.0):
            node.get_logger().error("Interaction main node is not available.")
            raise SystemExit(1)
        future = client.call_async(Trigger.Request())
        rclpy.spin_until_future_complete(node, future, timeout_sec=5.0)
        if not future.done() or future.result() is None:
            node.get_logger().error("Procedure start request timed out.")
            raise SystemExit(1)
        result = future.result()
        if result.success:
            node.get_logger().info(result.message)
        else:
            node.get_logger().error(result.message)
            raise SystemExit(1)
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
