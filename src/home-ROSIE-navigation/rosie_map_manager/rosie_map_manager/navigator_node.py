import rclpy

from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionClient
from rclpy.node import Node
from std_msgs.msg import String

from rosie_map_interfaces.srv import ResolveLocation


class SemanticNavigator(Node):
    def __init__(self):
        super().__init__("rosie_semantic_navigator")

        self.resolve_client = self.create_client(
            ResolveLocation,
            "/rosie/world/resolve_location",
        )

        self.nav_client = ActionClient(
            self,
            NavigateToPose,
            "/navigate_to_pose",
        )

        self.subscription = self.create_subscription(
            String,
            "/rosie/navigation/request",
            self.navigation_callback,
            10,
        )

        self.busy = False

        self.get_logger().info(
            "Semantic navigator ready."
        )

    def navigation_callback(self, msg):
        query = msg.data.strip()

        if not query:
            return

        if self.busy:
            self.get_logger().warning(
                "Navigation already in progress."
            )
            return

        if not self.resolve_client.wait_for_service(
            timeout_sec=2.0
        ):
            self.get_logger().error(
                "ResolveLocation service unavailable."
            )
            return

        request = ResolveLocation.Request()
        request.query = query

        self.busy = True

        future = self.resolve_client.call_async(
            request
        )

        future.add_done_callback(
            self.resolve_callback
        )

    def resolve_callback(self, future):
        try:
            response = future.result()
        except Exception as exc:
            self.get_logger().error(
                f"Location resolution failed: {exc}"
            )
            self.busy = False
            return

        if not response.success:
            self.get_logger().error(
                response.message
            )
            self.busy = False
            return

        if not self.nav_client.wait_for_server(
            timeout_sec=5.0
        ):
            self.get_logger().error(
                "Nav2 NavigateToPose action unavailable."
            )
            self.busy = False
            return

        self.get_logger().info(
            f"Resolved '{response.canonical_name}' "
            f"-> ({response.pose.pose.position.x:.2f}, "
            f"{response.pose.pose.position.y:.2f})"
        )

        goal = NavigateToPose.Goal()
        goal.pose = response.pose

        future = self.nav_client.send_goal_async(
            goal
        )

        future.add_done_callback(
            self.goal_response_callback
        )

    def goal_response_callback(self, future):
        goal_handle = future.result()

        if not goal_handle.accepted:
            self.get_logger().error(
                "Navigation goal rejected."
            )
            self.busy = False
            return

        self.get_logger().info(
            "Navigation goal accepted."
        )

        future = goal_handle.get_result_async()

        future.add_done_callback(
            self.result_callback
        )

    def result_callback(self, future):
        wrapped_result = future.result()

        self.get_logger().info(
            f"Navigation finished with status "
            f"{wrapped_result.status}."
        )

        self.busy = False


def main(args=None):
    rclpy.init(args=args)

    node = SemanticNavigator()

    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
