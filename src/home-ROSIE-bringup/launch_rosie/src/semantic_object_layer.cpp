// SPDX-License-Identifier: Apache-2.0
#include <algorithm>
#include <cmath>
#include <limits>
#include <memory>
#include <mutex>
#include <set>
#include <string>
#include "nav2_costmap_2d/costmap_layer.hpp"
#include "pluginlib/class_list_macros.hpp"
#include "rosie_map_interfaces/msg/object_map.hpp"
#include "tf2/LinearMath/Transform.h"
#include "tf2_geometry_msgs/tf2_geometry_msgs.hpp"

namespace launch_rosie
{
// A complete object snapshot owns this layer. No raw depth point retention.
// Removing/moving an object clears only its previous semantic contribution.
class SemanticObjectLayer : public nav2_costmap_2d::CostmapLayer
{
public:
  void onInitialize() override
  {
    auto node = node_.lock();
    if (!node) {throw std::runtime_error("SemanticObjectLayer: node unavailable");}
    declareParameter("enabled", rclcpp::ParameterValue(true));
    declareParameter("objects_topic", rclcpp::ParameterValue("/rosie/world/objects"));
    declareParameter("snapshot_timeout", rclcpp::ParameterValue(1.5));
    node->get_parameter(name_ + ".enabled", enabled_);
    node->get_parameter(name_ + ".snapshot_timeout", timeout_);
    if (!std::isfinite(timeout_) || timeout_ <= 0) {throw std::runtime_error("Invalid snapshot_timeout");}
    std::string topic;
    node->get_parameter(name_ + ".objects_topic", topic);
    global_frame_ = layered_costmap_->getGlobalFrameID();
    default_value_ = nav2_costmap_2d::NO_INFORMATION;
    matchSize();
    rclcpp::SubscriptionOptions options;
    options.callback_group = callback_group_;
    subscription_ = node->create_subscription<Snapshot>(
      topic, rclcpp::QoS(1).transient_local(),
      [this](Snapshot::ConstSharedPtr msg) {
        std::lock_guard<std::mutex> lock(pending_mutex_);
        pending_ = msg;
      }, options);
    current_ = !enabled_;
  }

  bool isClearable() override {return false;}
  void reset() override {current_ = !enabled_;}

  void updateBounds(double robot_x, double robot_y, double,
    double * min_x, double * min_y, double * max_x, double * max_y) override
  {
    std::lock_guard<nav2_costmap_2d::Costmap2D::mutex_t> lock(*getMutex());
    if (!enabled_) {current_ = true; return;}
    const double now = clock_->now().seconds();
    if (now < last_clock_) {snapshot_.reset(); last_stamp_ = -std::numeric_limits<double>::infinity();}
    last_clock_ = now;
    if (layered_costmap_->isRolling()) {
      updateOrigin(robot_x-getSizeInMetersX()/2, robot_y-getSizeInMetersY()/2);
    }
    touch(origin_x_, origin_y_, min_x, min_y, max_x, max_y);
    touch(origin_x_+getSizeInMetersX(), origin_y_+getSizeInMetersY(), min_x, min_y, max_x, max_y);
    useExtraBounds(min_x, min_y, max_x, max_y);
    Snapshot::ConstSharedPtr incoming;
    {
      std::lock_guard<std::mutex> pending_lock(pending_mutex_);
      incoming.swap(pending_);
    }
    if (incoming) {
      double stamp = rclcpp::Time(incoming->header.stamp).seconds();
      if (stamp > last_stamp_ && now-stamp >= -.1 && now-stamp <= timeout_ && valid(*incoming)) {
        snapshot_ = incoming;
        last_stamp_ = stamp;
      }
    }
    current_ = snapshot_ && now-last_stamp_ >= -.1 && now-last_stamp_ <= timeout_;
    if (!snapshot_) {resetMaps(); return;}
    try {
      tf2::Transform transform;
      tf2::fromMsg(tf_->lookupTransform(global_frame_, snapshot_->header.frame_id,
        tf2::TimePointZero).transform, transform);
      resetMaps();
      // Nav2 supplies the CURRENT base pose in this costmap's global frame.
      // Compare against objects transformed to that same frame, never camera depth.
      // The padded footprint radius includes corners at every robot orientation.
      const double robot_radius = layered_costmap_->getCircumscribedRadius();
      if (!std::isfinite(robot_x) || !std::isfinite(robot_y) ||
        !std::isfinite(robot_radius) || robot_radius <= 0.)
      {
        current_ = false;
        return;
      }
      for (const auto & object : snapshot_->objects) {
        if (!object.protection_active) {continue;}
        const auto p = transform * tf2::Vector3(object.position.x, object.position.y, object.position.z);
        const double radius = std::min(1.0, static_cast<double>(object.radius)) +
          resolution_*std::sqrt(2.)/2.;
        // Include rasterization padding in the overlap check. Recheck every
        // costmap update, even if the robot moved since the object was published.
        if (std::hypot(p.x()-robot_x, p.y()-robot_y) <= radius+robot_radius) {continue;}
        int x0, y0, x1, y1;
        worldToMapEnforceBounds(p.x()-radius, p.y()-radius, x0, y0);
        worldToMapEnforceBounds(p.x()+radius, p.y()+radius, x1, y1);
        for (int y = y0; y <= y1; ++y) {
          for (int x = x0; x <= x1; ++x) {
            double wx, wy;
            mapToWorld(x, y, wx, wy);
            if (std::hypot(wx-p.x(), wy-p.y()) <= radius) {
              setCost(x, y, nav2_costmap_2d::LETHAL_OBSTACLE);
            }
          }
        }
      }
    } catch (const tf2::TransformException & error) {
      current_ = false;
      RCLCPP_WARN_THROTTLE(logger_, *clock_, 5000, "Object map TF unavailable: %s", error.what());
    }
  }

  void updateCosts(nav2_costmap_2d::Costmap2D & master, int x0, int y0, int x1, int y1) override
  {
    std::lock_guard<nav2_costmap_2d::Costmap2D::mutex_t> lock(*getMutex());
    if (enabled_) {updateWithMax(master, x0, y0, x1, y1);}
  }

private:
  using Snapshot = rosie_map_interfaces::msg::ObjectMap;
  static bool valid(const Snapshot & msg)
  {
    if (msg.header.frame_id.empty() || msg.session_id.empty() || msg.objects.size() > 100) {return false;}
    std::set<std::string> ids;
    for (const auto & o : msg.objects) {
      if (o.id.empty() || !ids.insert(o.id).second || o.class_name == "person" ||
        !std::isfinite(o.radius) || o.radius < .05 || o.radius > 1.5 ||
        !std::isfinite(o.position.x) || !std::isfinite(o.position.y) || !std::isfinite(o.position.z) ||
        std::abs(o.position.x) > 1e6 || std::abs(o.position.y) > 1e6 || std::abs(o.position.z) > 1e6)
      {return false;}
    }
    return true;
  }
  rclcpp::Subscription<Snapshot>::SharedPtr subscription_;
  Snapshot::ConstSharedPtr pending_, snapshot_;
  std::mutex pending_mutex_;
  std::string global_frame_;
  double timeout_{1.5};
  double last_stamp_{-std::numeric_limits<double>::infinity()};
  double last_clock_{-std::numeric_limits<double>::infinity()};
};
}  // namespace launch_rosie
PLUGINLIB_EXPORT_CLASS(launch_rosie::SemanticObjectLayer, nav2_costmap_2d::Layer)
