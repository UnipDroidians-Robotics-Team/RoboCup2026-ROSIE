import json
import math
import os
import re
import threading
import unicodedata
from pathlib import Path

import yaml

import rclpy
from geometry_msgs.msg import Point, PointStamped, PoseStamped
from nav_msgs.msg import OccupancyGrid
from rclpy.duration import Duration
from rclpy.node import Node
from rclpy.qos import (
    DurabilityPolicy,
    QoSProfile,
    ReliabilityPolicy,
)
from std_msgs.msg import String
from std_srvs.srv import Trigger
from tf2_ros import Buffer, TransformException, TransformListener
from visualization_msgs.msg import Marker, MarkerArray

from rosie_map_interfaces.srv import (
    AddLocation,
    BeginRegion,
    ClassifyPoint,
    GetSemanticContext,
    ResolveLocation,
    SaveMap,
    SetRegionGoal,
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace("_", " ").strip()
    return " ".join(text.split())


def yaw_from_quaternion(q) -> float:
    siny_cosp = 2.0 * (q.w * q.z + q.x * q.y)
    cosy_cosp = 1.0 - 2.0 * (q.y * q.y + q.z * q.z)
    return math.atan2(siny_cosp, cosy_cosp)


def quaternion_from_yaw(yaw: float):
    return 0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)


def polygon_area(points) -> float:
    if len(points) < 3:
        return 0.0
    s = 0.0
    for i, p in enumerate(points):
        q = points[(i + 1) % len(points)]
        s += p["x"] * q["y"] - q["x"] * p["y"]
    return abs(s) * 0.5


def point_on_segment(x, y, a, b, eps=1e-6) -> bool:
    cross = (x - a["x"]) * (b["y"] - a["y"]) - (y - a["y"]) * (b["x"] - a["x"])
    if abs(cross) > eps:
        return False
    dot = (x - a["x"]) * (b["x"] - a["x"]) + (y - a["y"]) * (b["y"] - a["y"])
    if dot < -eps:
        return False
    length_sq = (b["x"] - a["x"]) ** 2 + (b["y"] - a["y"]) ** 2
    return dot <= length_sq + eps


def point_in_polygon(x, y, points) -> bool:
    if len(points) < 3:
        return False

    inside = False
    j = len(points) - 1

    for i in range(len(points)):
        a = points[j]
        b = points[i]

        if point_on_segment(x, y, a, b):
            return True

        intersects = (
            ((b["y"] > y) != (a["y"] > y))
            and (
                x
                < (a["x"] - b["x"])
                * (y - b["y"])
                / ((a["y"] - b["y"]) or 1e-12)
                + b["x"]
            )
        )
        if intersects:
            inside = not inside

        j = i

    return inside


class RosieMapManager(Node):
    def __init__(self):
        super().__init__("rosie_map_manager")

        self.declare_parameter("maps_root", "~/rosie_maps_data")
        self.declare_parameter("active_map", "")
        self.declare_parameter("map_topic", "/map")
        self.declare_parameter("map_frame", "map")
        self.declare_parameter("base_frame", "base_footprint")
        self.declare_parameter("free_thresh", 0.25)
        self.declare_parameter("occupied_thresh", 0.65)

        self.maps_root = Path(
            os.path.expanduser(str(self.get_parameter("maps_root").value))
        ).resolve()
        self.maps_root.mkdir(parents=True, exist_ok=True)

        self.active_map = str(self.get_parameter("active_map").value).strip()
        self.map_frame = str(self.get_parameter("map_frame").value)
        self.base_frame = str(self.get_parameter("base_frame").value)
        self.free_thresh = float(self.get_parameter("free_thresh").value)
        self.occupied_thresh = float(self.get_parameter("occupied_thresh").value)

        self._lock = threading.RLock()
        self.latest_map = None
        self.last_clicked = None
        self.region_recording = None
        self.semantic = None

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

        map_qos = QoSProfile(
            depth=1,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
        )
        context_qos = QoSProfile(
            depth=1,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
        )

        self.map_sub = self.create_subscription(
            OccupancyGrid,
            str(self.get_parameter("map_topic").value),
            self.map_callback,
            map_qos,
        )
        self.clicked_sub = self.create_subscription(
            PointStamped,
            "/clicked_point",
            self.clicked_callback,
            10,
        )

        self.marker_pub = self.create_publisher(
            MarkerArray,
            "/rosie/maps/markers",
            context_qos,
        )
        self.context_pub = self.create_publisher(
            String,
            "/rosie/world/context",
            context_qos,
        )

        self.create_service(
            SaveMap,
            "/rosie/maps/save",
            self.save_map_callback,
        )
        self.create_service(
            AddLocation,
            "/rosie/maps/add_location",
            self.add_location_callback,
        )
        self.create_service(
            BeginRegion,
            "/rosie/maps/begin_region",
            self.begin_region_callback,
        )
        self.create_service(
            Trigger,
            "/rosie/maps/finish_region",
            self.finish_region_callback,
        )
        self.create_service(
            Trigger,
            "/rosie/maps/cancel_region",
            self.cancel_region_callback,
        )
        self.create_service(
            SetRegionGoal,
            "/rosie/maps/set_region_goal",
            self.set_region_goal_callback,
        )
        self.create_service(
            ResolveLocation,
            "/rosie/world/resolve_location",
            self.resolve_location_callback,
        )
        self.create_service(
            GetSemanticContext,
            "/rosie/world/get_context",
            self.get_context_callback,
        )
        self.create_service(
            ClassifyPoint,
            "/rosie/world/classify_point",
            self.classify_point_callback,
        )
        self.create_service(
            Trigger,
            "/rosie/maps/reload",
            self.reload_callback,
        )

        if self.active_map:
            self._load_active_semantic()

        self.get_logger().info(
            f"Rosie map manager ready. maps_root={self.maps_root}"
        )
        if self.active_map:
            self.get_logger().info(f"Active semantic map: {self.active_map}")
        else:
            self.get_logger().info(
                "No active map yet. During mapping, call /rosie/maps/save first."
            )

    def map_callback(self, msg):
        self.latest_map = msg

    def clicked_callback(self, msg):
        if msg.header.frame_id and msg.header.frame_id != self.map_frame:
            self.get_logger().warning(
                f"/clicked_point frame is '{msg.header.frame_id}', "
                f"expected '{self.map_frame}'. Set RViz Fixed Frame to map."
            )
            return

        with self._lock:
            self.last_clicked = {
                "x": float(msg.point.x),
                "y": float(msg.point.y),
            }

            if self.region_recording is not None:
                points = self.region_recording["points"]
                candidate = self.last_clicked.copy()
                if not points or math.hypot(
                    candidate["x"] - points[-1]["x"],
                    candidate["y"] - points[-1]["y"],
                ) > 0.03:
                    points.append(candidate)
                    self.get_logger().info(
                        f"Region '{self.region_recording['name']}': "
                        f"vertex {len(points)} = "
                        f"({candidate['x']:.2f}, {candidate['y']:.2f})"
                    )

            self._publish_markers()

    def _validate_map_name(self, name):
        return bool(re.fullmatch(r"[A-Za-z0-9_-]+", name))

    def _map_dir(self, name=None):
        return self.maps_root / (name or self.active_map)

    def _regions_file(self):
        return self._map_dir() / "regions.yaml"

    def _default_semantic(self, name):
        return {
            "version": 1,
            "map_name": name,
            "frame_id": self.map_frame,
            "regions": {},
            "locations": {},
        }

    def _load_active_semantic(self):
        if not self.active_map:
            self.semantic = None
            return

        path = self._regions_file()
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            self.semantic = self._default_semantic(self.active_map)
            self._write_semantic()
        else:
            self.semantic = yaml.safe_load(
                path.read_text(encoding="utf-8")
            ) or self._default_semantic(self.active_map)

        self.semantic.setdefault("regions", {})
        self.semantic.setdefault("locations", {})
        self.semantic["map_name"] = self.active_map
        self.semantic["frame_id"] = self.map_frame

        self._reclassify_locations()
        self._publish_all()

    def _write_semantic(self):
        if not self.active_map or self.semantic is None:
            return

        path = self._regions_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".yaml.tmp")
        tmp.write_text(
            yaml.safe_dump(
                self.semantic,
                sort_keys=False,
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        tmp.replace(path)

    def _ensure_active(self):
        return bool(self.active_map and self.semantic is not None)

    def save_map_callback(self, request, response):
        name = request.map_name.strip()

        if not self._validate_map_name(name):
            response.success = False
            response.message = (
                "map_name may contain only letters, numbers, '_' and '-'."
            )
            return response

        if self.latest_map is None:
            response.success = False
            response.message = "No OccupancyGrid has been received on /map yet."
            return response

        target = self._map_dir(name)

        if target.exists() and not request.overwrite:
            response.success = False
            response.map_directory = str(target)
            response.message = (
                f"Map '{name}' already exists. Set overwrite=true to replace map files."
            )
            return response

        target.mkdir(parents=True, exist_ok=True)

        try:
            self._write_nav2_map(self.latest_map, target)
        except Exception as exc:
            response.success = False
            response.message = f"Could not save map: {exc}"
            return response

        regions_path = target / "regions.yaml"
        if not regions_path.exists():
            regions_path.write_text(
                yaml.safe_dump(
                    self._default_semantic(name),
                    sort_keys=False,
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )

        self.active_map = name
        self._load_active_semantic()

        response.success = True
        response.map_directory = str(target)
        response.message = (
            f"Map '{name}' saved with map.yaml, map.pgm and regions.yaml."
        )
        self.get_logger().info(response.message)
        return response

    def _write_nav2_map(self, grid, target):
        width = int(grid.info.width)
        height = int(grid.info.height)

        if width <= 0 or height <= 0:
            raise RuntimeError("OccupancyGrid has invalid dimensions.")

        data = list(grid.data)
        if len(data) != width * height:
            raise RuntimeError("OccupancyGrid data size does not match dimensions.")

        pixels = bytearray()
        occupied_limit = self.occupied_thresh * 100.0
        free_limit = self.free_thresh * 100.0

        for row in range(height - 1, -1, -1):
            base = row * width
            for col in range(width):
                value = data[base + col]
                if value < 0:
                    pixel = 205
                elif value >= occupied_limit:
                    pixel = 0
                elif value <= free_limit:
                    pixel = 254
                else:
                    pixel = 205
                pixels.append(pixel)

        pgm_path = target / "map.pgm"
        pgm_tmp = target / "map.pgm.tmp"
        with pgm_tmp.open("wb") as f:
            f.write(f"P5\n# CREATOR: rosie_map_manager\n{width} {height}\n255\n".encode())
            f.write(pixels)
        pgm_tmp.replace(pgm_path)

        origin = grid.info.origin
        yaw = yaw_from_quaternion(origin.orientation)

        yaml_data = {
            "image": "map.pgm",
            "mode": "trinary",
            "resolution": float(grid.info.resolution),
            "origin": [
                float(origin.position.x),
                float(origin.position.y),
                float(yaw),
            ],
            "negate": 0,
            "occupied_thresh": float(self.occupied_thresh),
            "free_thresh": float(self.free_thresh),
        }

        yaml_path = target / "map.yaml"
        yaml_tmp = target / "map.yaml.tmp"
        yaml_tmp.write_text(
            yaml.safe_dump(yaml_data, sort_keys=False),
            encoding="utf-8",
        )
        yaml_tmp.replace(yaml_path)

    def begin_region_callback(self, request, response):
        if not self._ensure_active():
            response.success = False
            response.message = "No active semantic map."
            return response

        name = request.name.strip()
        if not name:
            response.success = False
            response.message = "Region name cannot be empty."
            return response

        existing = self.semantic["regions"].get(name)
        if existing is not None and not request.overwrite:
            response.success = False
            response.message = (
                f"Region '{name}' already exists. Use overwrite=true to redraw it."
            )
            return response

        with self._lock:
            self.region_recording = {
                "name": name,
                "overwrite": bool(request.overwrite),
                "points": [],
            }

        response.success = True
        response.message = (
            f"Recording region '{name}'. Use RViz Publish Point for each polygon vertex, "
            "then call /rosie/maps/finish_region."
        )
        self.get_logger().info(response.message)
        return response

    def finish_region_callback(self, request, response):
        with self._lock:
            if self.region_recording is None:
                response.success = False
                response.message = "No region is being recorded."
                return response

            name = self.region_recording["name"]
            points = self.region_recording["points"]

            if len(points) < 3:
                response.success = False
                response.message = (
                    f"Region '{name}' has only {len(points)} vertices; at least 3 are required."
                )
                return response

            old = self.semantic["regions"].get(name, {})
            navigation = old.get("navigation")
            aliases = old.get("aliases", [])

            region = {
                "polygon": points,
                "aliases": aliases,
            }
            if navigation:
                region["navigation"] = navigation

            self.semantic["regions"][name] = region
            self.region_recording = None

            self._reclassify_locations()
            self._write_semantic()
            self._publish_all()

        response.success = True
        response.message = f"Region '{name}' saved with {len(points)} vertices."
        self.get_logger().info(response.message)
        return response

    def cancel_region_callback(self, request, response):
        with self._lock:
            if self.region_recording is None:
                response.success = False
                response.message = "No region is being recorded."
                return response

            name = self.region_recording["name"]
            self.region_recording = None
            self._publish_markers()

        response.success = True
        response.message = f"Region recording '{name}' cancelled."
        return response

    def _pose_from_source(self, source, x, y, yaw):
        source = normalize(source)

        if source == "robot":
            try:
                transform = self.tf_buffer.lookup_transform(
                    self.map_frame,
                    self.base_frame,
                    rclpy.time.Time(),
                    timeout=Duration(seconds=1.0),
                )
            except TransformException as exc:
                raise RuntimeError(
                    f"Could not transform {self.map_frame} -> {self.base_frame}: {exc}"
                )

            return {
                "x": float(transform.transform.translation.x),
                "y": float(transform.transform.translation.y),
                "yaw": float(yaw_from_quaternion(transform.transform.rotation)),
            }

        if source == "clicked":
            if self.last_clicked is None:
                raise RuntimeError(
                    "No RViz point has been clicked yet. Use the Publish Point tool."
                )
            return {
                "x": float(self.last_clicked["x"]),
                "y": float(self.last_clicked["y"]),
                "yaw": float(yaw),
            }

        if source == "manual":
            return {
                "x": float(x),
                "y": float(y),
                "yaw": float(yaw),
            }

        raise RuntimeError("source must be 'robot', 'clicked' or 'manual'.")

    def add_location_callback(self, request, response):
        if not self._ensure_active():
            response.success = False
            response.message = "No active semantic map."
            return response

        name = request.name.strip()
        if not name:
            response.success = False
            response.message = "Location name cannot be empty."
            return response

        if name in self.semantic["locations"] and not request.overwrite:
            response.success = False
            response.message = (
                f"Location '{name}' already exists. Use overwrite=true to replace it."
            )
            return response

        try:
            pose = self._pose_from_source(
                request.source,
                request.x,
                request.y,
                request.yaw,
            )
        except RuntimeError as exc:
            response.success = False
            response.message = str(exc)
            return response

        region = self._region_for_point(pose["x"], pose["y"]) or ""

        self.semantic["locations"][name] = {
            "x": pose["x"],
            "y": pose["y"],
            "yaw": pose["yaw"],
            "region": region,
            "aliases": list(request.aliases),
        }

        self._write_semantic()
        self._publish_all()

        response.success = True
        response.region = region
        response.message = (
            f"Location '{name}' saved"
            + (f" inside region '{region}'." if region else " outside defined regions.")
        )
        self.get_logger().info(response.message)
        return response

    def set_region_goal_callback(self, request, response):
        if not self._ensure_active():
            response.success = False
            response.message = "No active semantic map."
            return response

        region_name = request.region.strip()
        region = self.semantic["regions"].get(region_name)

        if region is None:
            response.success = False
            response.message = f"Unknown region '{region_name}'."
            return response

        try:
            pose = self._pose_from_source(
                request.source,
                request.x,
                request.y,
                request.yaw,
            )
        except RuntimeError as exc:
            response.success = False
            response.message = str(exc)
            return response

        if not point_in_polygon(
            pose["x"],
            pose["y"],
            region.get("polygon", []),
        ):
            response.success = False
            response.message = (
                f"The selected navigation point is not inside region '{region_name}'."
            )
            return response

        region["navigation"] = pose
        self._write_semantic()
        self._publish_all()

        response.success = True
        response.message = (
            f"Navigation goal for region '{region_name}' saved."
        )
        return response

    def _region_for_point(self, x, y):
        if not self._ensure_active():
            return None

        matches = []

        for name, region in self.semantic["regions"].items():
            polygon = region.get("polygon", [])
            if point_in_polygon(x, y, polygon):
                matches.append(
                    (polygon_area(polygon), name)
                )

        if not matches:
            return None

        matches.sort(key=lambda item: item[0])
        return matches[0][1]

    def _reclassify_locations(self):
        if not self._ensure_active():
            return

        for location in self.semantic["locations"].values():
            location["region"] = (
                self._region_for_point(
                    float(location["x"]),
                    float(location["y"]),
                )
                or ""
            )

    def _find_location(self, query):
        q = normalize(query)

        for name, data in self.semantic["locations"].items():
            names = [name] + list(data.get("aliases", []))
            if q in {normalize(item) for item in names}:
                return "location", name, data

        for name, data in self.semantic["regions"].items():
            names = [name] + list(data.get("aliases", []))
            if q in {normalize(item) for item in names}:
                return "region", name, data

        return None

    def resolve_location_callback(self, request, response):
        if not self._ensure_active():
            response.success = False
            response.message = "No active semantic map."
            return response

        found = self._find_location(request.query)
        if found is None:
            response.success = False
            response.message = f"Unknown semantic location '{request.query}'."
            return response

        kind, name, data = found

        if kind == "region":
            pose_data = data.get("navigation")
            if not pose_data:
                response.success = False
                response.canonical_name = name
                response.region = name
                response.message = (
                    f"Region '{name}' exists but has no navigation point. "
                    "Set it with /rosie/maps/set_region_goal."
                )
                return response
            region_name = name
        else:
            pose_data = data
            region_name = str(data.get("region", ""))

        response.success = True
        response.canonical_name = name
        response.region = region_name
        response.pose = self._to_pose_stamped(pose_data)
        response.message = "ok"
        return response

    def classify_point_callback(self, request, response):
        if not self._ensure_active():
            response.success = False
            response.message = "No active semantic map."
            return response

        if request.point.header.frame_id not in ("", self.map_frame):
            response.success = False
            response.message = (
                f"Point must be in frame '{self.map_frame}'."
            )
            return response

        region = self._region_for_point(
            request.point.point.x,
            request.point.point.y,
        )

        response.success = True
        response.region = region or ""
        response.message = "inside region" if region else "outside defined regions"
        return response

    def _to_pose_stamped(self, data):
        pose = PoseStamped()
        pose.header.frame_id = self.map_frame
        pose.header.stamp = self.get_clock().now().to_msg()
        pose.pose.position.x = float(data["x"])
        pose.pose.position.y = float(data["y"])
        pose.pose.position.z = 0.0
        qx, qy, qz, qw = quaternion_from_yaw(float(data.get("yaw", 0.0)))
        pose.pose.orientation.x = qx
        pose.pose.orientation.y = qy
        pose.pose.orientation.z = qz
        pose.pose.orientation.w = qw
        return pose

    def _semantic_context(self, full=False):
        if not self._ensure_active():
            return {
                "map_name": "",
                "regions": [],
                "locations": [],
            }

        if full:
            return self.semantic

        regions = []
        for name, data in self.semantic["regions"].items():
            regions.append(
                {
                    "name": name,
                    "aliases": list(data.get("aliases", [])),
                    "has_navigation": bool(data.get("navigation")),
                }
            )

        locations = []
        for name, data in self.semantic["locations"].items():
            locations.append(
                {
                    "name": name,
                    "region": str(data.get("region", "")),
                    "aliases": list(data.get("aliases", [])),
                }
            )

        return {
            "map_name": self.active_map,
            "regions": regions,
            "locations": locations,
        }

    def get_context_callback(self, request, response):
        if not self._ensure_active():
            response.success = False
            response.map_name = ""
            response.json = "{}"
            response.message = "No active semantic map."
            return response

        response.success = True
        response.map_name = self.active_map
        response.json = json.dumps(
            self._semantic_context(bool(request.full)),
            ensure_ascii=False,
        )
        response.message = "ok"
        return response

    def reload_callback(self, request, response):
        if not self.active_map:
            response.success = False
            response.message = "No active map."
            return response

        try:
            self._load_active_semantic()
        except Exception as exc:
            response.success = False
            response.message = str(exc)
            return response

        response.success = True
        response.message = f"Reloaded semantic map '{self.active_map}'."
        return response

    def _publish_all(self):
        self._publish_context()
        self._publish_markers()

    def _publish_context(self):
        msg = String()
        msg.data = json.dumps(
            self._semantic_context(False),
            ensure_ascii=False,
        )
        self.context_pub.publish(msg)

    def _publish_markers(self):
        array = MarkerArray()

        delete = Marker()
        delete.action = Marker.DELETEALL
        array.markers.append(delete)

        marker_id = 1

        if self.semantic is not None:
            for region_name, region in self.semantic["regions"].items():
                polygon = region.get("polygon", [])
                if len(polygon) >= 2:
                    line = Marker()
                    line.header.frame_id = self.map_frame
                    line.header.stamp = self.get_clock().now().to_msg()
                    line.ns = "regions"
                    line.id = marker_id
                    marker_id += 1
                    line.type = Marker.LINE_STRIP
                    line.action = Marker.ADD
                    line.scale.x = 0.05
                    line.color.r = 0.1
                    line.color.g = 0.8
                    line.color.b = 0.2
                    line.color.a = 0.9

                    closed = polygon + [polygon[0]]
                    for p in closed:
                        point = Point()
                        point.x = float(p["x"])
                        point.y = float(p["y"])
                        point.z = 0.05
                        line.points.append(point)

                    array.markers.append(line)

                    cx = sum(float(p["x"]) for p in polygon) / len(polygon)
                    cy = sum(float(p["y"]) for p in polygon) / len(polygon)

                    text = Marker()
                    text.header = line.header
                    text.ns = "region_names"
                    text.id = marker_id
                    marker_id += 1
                    text.type = Marker.TEXT_VIEW_FACING
                    text.action = Marker.ADD
                    text.pose.position.x = cx
                    text.pose.position.y = cy
                    text.pose.position.z = 0.35
                    text.scale.z = 0.25
                    text.color.r = 1.0
                    text.color.g = 1.0
                    text.color.b = 1.0
                    text.color.a = 1.0
                    text.text = region_name
                    array.markers.append(text)

                navigation = region.get("navigation")
                if navigation:
                    arrow = self._pose_arrow(
                        marker_id,
                        "region_goals",
                        navigation,
                        f"{region_name} [goal]",
                    )
                    marker_id += 2
                    array.markers.extend(arrow)

            for name, location in self.semantic["locations"].items():
                markers = self._pose_arrow(
                    marker_id,
                    "locations",
                    location,
                    name,
                )
                marker_id += 2
                array.markers.extend(markers)

        if self.last_clicked is not None:
            clicked = Marker()
            clicked.header.frame_id = self.map_frame
            clicked.header.stamp = self.get_clock().now().to_msg()
            clicked.ns = "last_clicked"
            clicked.id = marker_id
            marker_id += 1
            clicked.type = Marker.SPHERE
            clicked.action = Marker.ADD
            clicked.pose.position.x = self.last_clicked["x"]
            clicked.pose.position.y = self.last_clicked["y"]
            clicked.pose.position.z = 0.08
            clicked.pose.orientation.w = 1.0
            clicked.scale.x = 0.14
            clicked.scale.y = 0.14
            clicked.scale.z = 0.14
            clicked.color.r = 1.0
            clicked.color.g = 0.8
            clicked.color.b = 0.0
            clicked.color.a = 1.0
            array.markers.append(clicked)

        if self.region_recording is not None:
            points = self.region_recording["points"]
            if points:
                line = Marker()
                line.header.frame_id = self.map_frame
                line.header.stamp = self.get_clock().now().to_msg()
                line.ns = "region_recording"
                line.id = marker_id
                line.type = Marker.LINE_STRIP
                line.action = Marker.ADD
                line.scale.x = 0.07
                line.color.r = 1.0
                line.color.g = 0.5
                line.color.b = 0.0
                line.color.a = 1.0
                for p in points:
                    pt = Point()
                    pt.x = p["x"]
                    pt.y = p["y"]
                    pt.z = 0.08
                    line.points.append(pt)
                array.markers.append(line)

        self.marker_pub.publish(array)

    def _pose_arrow(self, marker_id, namespace, data, label):
        arrow = Marker()
        arrow.header.frame_id = self.map_frame
        arrow.header.stamp = self.get_clock().now().to_msg()
        arrow.ns = namespace
        arrow.id = marker_id
        arrow.type = Marker.ARROW
        arrow.action = Marker.ADD
        arrow.pose.position.x = float(data["x"])
        arrow.pose.position.y = float(data["y"])
        arrow.pose.position.z = 0.08
        qx, qy, qz, qw = quaternion_from_yaw(float(data.get("yaw", 0.0)))
        arrow.pose.orientation.x = qx
        arrow.pose.orientation.y = qy
        arrow.pose.orientation.z = qz
        arrow.pose.orientation.w = qw
        arrow.scale.x = 0.35
        arrow.scale.y = 0.08
        arrow.scale.z = 0.08
        arrow.color.r = 0.2
        arrow.color.g = 0.5
        arrow.color.b = 1.0
        arrow.color.a = 1.0

        text = Marker()
        text.header = arrow.header
        text.ns = namespace + "_text"
        text.id = marker_id + 1
        text.type = Marker.TEXT_VIEW_FACING
        text.action = Marker.ADD
        text.pose.position.x = float(data["x"])
        text.pose.position.y = float(data["y"])
        text.pose.position.z = 0.35
        text.pose.orientation.w = 1.0
        text.scale.z = 0.20
        text.color.r = 1.0
        text.color.g = 1.0
        text.color.b = 1.0
        text.color.a = 1.0
        text.text = label

        return [arrow, text]


def main(args=None):
    rclpy.init(args=args)
    node = RosieMapManager()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
