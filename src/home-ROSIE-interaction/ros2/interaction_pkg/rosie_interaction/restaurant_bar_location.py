"""Register the robot's current map pose as a named Restaurant location.

The pose comes from fresh TF, not from a Vision camera coordinate or an
assumed arena location. Both the starting bar and each customer return point
are saved using AddLocation, with success confirmed by its Service result.
"""

import math


class RestaurantBarLocation:

    def __init__(self, client, transform_buffer, request_factory, time_factory,
                 clock, frame="map", base_frame="base_link", max_pose_age=2.0):
        self.client = client
        self.transform_buffer = transform_buffer
        self.request_factory = request_factory
        self.time_factory = time_factory
        self.clock = clock
        self.frame = frame
        self.base_frame = base_frame
        self.max_pose_age = max_pose_age
        self.pending = False
        self.generation = 0

    @classmethod
    def from_node(cls, node, service_name, frame="map", base_frame="base_link"):
        from rclpy.time import Time
        from rosie_map_interfaces.srv import AddLocation
        from tf2_ros import Buffer, TransformListener

        buffer = Buffer()
        listener = TransformListener(buffer, node)
        instance = cls(
            node.create_client(AddLocation, service_name),
            buffer, AddLocation.Request, Time,
            clock=lambda: node.get_clock().now().nanoseconds / 1e9,
            frame=frame, base_frame=base_frame
        )
        instance.listener = listener
        return instance

    def clear(self):
        """Ignore any delayed Service reply from a cancelled run."""
        self.generation += 1
        self.pending = False

    def register(self, name, callback):
        if (self.pending or not isinstance(name, str) or not name.strip()
                or not callable(callback) or not self.client.service_is_ready()):
            return False
        try:
            transform = self.transform_buffer.lookup_transform(
                self.frame, self.base_frame, self.time_factory()
            )
            stamp = transform.header.stamp
            age = self.clock() - (float(stamp.sec) + float(stamp.nanosec) / 1e9)
            vector = transform.transform.translation
            rotation = transform.transform.rotation
            x = float(vector.x)
            y = float(vector.y)
            qx = float(rotation.x)
            qy = float(rotation.y)
            qz = float(rotation.z)
            qw = float(rotation.w)
            norm = math.sqrt(qx*qx + qy*qy + qz*qz + qw*qw)
            if (not all(math.isfinite(value) for value in (x, y, age, norm))
                    or not 0 <= age <= self.max_pose_age
                    or norm < 0.95 or norm > 1.05):
                return False
            qx, qy, qz, qw = (value / norm for value in (qx, qy, qz, qw))
            yaw = math.atan2(
                2.0 * (qw*qz + qx*qy),
                1.0 - 2.0 * (qy*qy + qz*qz)
            )
            if not math.isfinite(yaw):
                return False
            request = self.request_factory()
            request.name = name.strip()
            # Navigation uses manual for explicitly supplied map coordinates.
            # These coordinates were measured from fresh TF above.
            request.source = "manual"
            request.x = x
            request.y = y
            request.yaw = yaw
            request.aliases = []
            request.overwrite = True
            self.pending = True
            generation = self.generation
            future = self.client.call_async(request)
            future.add_done_callback(
                lambda result: self._finished(result, generation, callback)
            )
            return True
        except Exception:
            self.generation += 1
            self.pending = False
            return False

    def _finished(self, future, generation, callback):
        if generation != self.generation:
            return
        self.pending = False
        try:
            success = future.result().success is True
        except Exception:
            success = False
        callback(success)


class UnavailableBarLocation:
    """Fail closed if ROS 2 TF or AddLocation is not installed."""

    pending = False

    def register(self, name, callback):
        return False

    def clear(self):
        pass
