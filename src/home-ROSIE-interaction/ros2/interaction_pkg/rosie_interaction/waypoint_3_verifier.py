"""Verify WP3 by comparing a resolved map location with a fresh TF pose.

A spoken stop or an accepted navigation goal is never position evidence.
"""

import math


class Waypoint3Verifier:
    def __init__(self, client, transform_buffer, request_factory, time_factory,
                 clock, base_frame="base_link", tolerance=0.75,
                 max_pose_age=2.0):
        self.client = client
        self.transform_buffer = transform_buffer
        self.request_factory = request_factory
        self.time_factory = time_factory
        self.clock = clock
        self.base_frame = base_frame
        self.tolerance = tolerance
        self.max_pose_age = max_pose_age
        self.generation = 0
        self.target = None
        self.pending = False

    @classmethod
    def from_node(cls, node, service_name, base_frame="base_link",
                  tolerance=0.75, max_pose_age=2.0):
        # Delay importing ROS 2 types so the pure state machine works in mock tests.
        from rclpy.time import Time
        from rosie_map_interfaces.srv import ResolveLocation
        from tf2_ros import Buffer, TransformListener

        buffer = Buffer()
        # Must retain the listener. Otherwise /tf updates stop arriving.
        listener = TransformListener(buffer, node)
        verifier = cls(
            node.create_client(ResolveLocation, service_name),
            buffer, ResolveLocation.Request, Time,
            clock=lambda: node.get_clock().now().nanoseconds / 1e9,
            base_frame=base_frame, tolerance=tolerance,
            max_pose_age=max_pose_age
        )
        verifier.listener = listener
        return verifier

    def clear(self):
        self.generation += 1
        self.target = None
        self.pending = False

    def begin(self, location):
        """Resolve the named WP3 before the task moves; never infer its pose."""
        self.clear()
        if not isinstance(location, str) or not location.strip():
            return False
        if not self.client.service_is_ready():
            return False
        request = self.request_factory()
        request.query = location.strip()
        self.pending = True
        generation = self.generation
        try:
            future = self.client.call_async(request)
            future.add_done_callback(
                lambda finished: self._on_resolved(finished, generation)
            )
        except Exception:
            self.pending = False
            return False
        return True

    def _on_resolved(self, future, generation):
        if generation != self.generation:
            return
        self.pending = False
        try:
            response = future.result()
            pose = response.pose
            frame = pose.header.frame_id
            x = float(pose.pose.position.x)
            y = float(pose.pose.position.y)
            if (response.success is not True or not isinstance(frame, str)
                    or not frame.strip() or not math.isfinite(x)
                    or not math.isfinite(y)):
                return
            self.target = (frame.strip(), x, y)
        except Exception:
            # An unresolved waypoint must never be treated as reached.
            self.target = None

    def is_reached(self):
        """Only a fresh transform in WP3's coordinate frame can confirm arrival."""
        if self.target is None:
            return False
        frame, goal_x, goal_y = self.target
        try:
            transform = self.transform_buffer.lookup_transform(
                frame, self.base_frame, self.time_factory()
            )
            x = float(transform.transform.translation.x)
            y = float(transform.transform.translation.y)
            stamp = transform.header.stamp
            stamp_time = float(stamp.sec) + float(stamp.nanosec) / 1e9
            age = self.clock() - stamp_time
            if (not all(math.isfinite(v) for v in (x, y, age))
                    or age < 0 or age > self.max_pose_age):
                return False
            return math.hypot(x - goal_x, y - goal_y) <= self.tolerance
        except Exception:
            # Missing TF, incompatible map frame or stale location -> no return.
            return False
