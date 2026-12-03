// SPDX-License-Identifier: Apache-2.0
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <utility>

#include "nav2_costmap_2d/obstacle_layer.hpp"
#include "pluginlib/class_list_macros.hpp"
#include "sensor_msgs/point_cloud2_iterator.hpp"
#include "tf2_sensor_msgs/tf2_sensor_msgs.hpp"

namespace launch_rosie
{

// Owns only LiDAR costs. The standard ObstacleLayer supplies raytracing,
// footprint clearing, rolling-window movement and maximum cost combination.
// Fresh scans are consumed once, so a buffered scan cannot renew expired hits.
class TemporalLidarLayer : public nav2_costmap_2d::ObstacleLayer
{
public:
  void onInitialize() override
  {
    ObstacleLayer::onInitialize();
    const auto node = node_.lock();
    if (!node) {
      throw std::runtime_error("TemporalLidarLayer: node unavailable");
    }
    std::string sources;
    node->get_parameter(name_ + ".observation_sources", sources);
    if (!sources.empty()) {
      throw std::runtime_error("TemporalLidarLayer uses scan_topic; observation_sources must be empty");
    }
    declareParameter("scan_topic", rclcpp::ParameterValue("/scan_limpo"));
    declareParameter("inf_is_valid", rclcpp::ParameterValue(true));
    node->get_parameter(name_ + ".scan_topic", scan_topic_);
    node->get_parameter(name_ + ".inf_is_valid", inf_is_valid_);
    const auto positive_param = [&](const std::string & key, double fallback) {
        declareParameter(key, rclcpp::ParameterValue(fallback));
        const double value = node->get_parameter(name_ + "." + key).as_double();
        if (!std::isfinite(value) || value <= 0.0) {
          throw std::runtime_error(name_ + "." + key + " must be finite and positive");
        }
        return value;
      };
    keep_time_ = positive_param("obstacle_keep_time", 3.0);
    scan_timeout_ = positive_param("scan_timeout", 0.6);
    obstacle_range_ = positive_param("obstacle_max_range", 2.5);
    raytrace_range_ = positive_param("raytrace_max_range", 3.0);

    auto qos = rmw_qos_profile_sensor_data;
    qos.depth = 5;
    rclcpp::SubscriptionOptions options;
    options.callback_group = callback_group_;
    auto subscriber = std::make_shared<ScanSubscriber>(node, scan_topic_, qos, options);
    subscriber->unsubscribe();
    auto filter = std::make_shared<tf2_ros::MessageFilter<Scan>>(
      *subscriber, *tf_, global_frame_, 5,
      node->get_node_logging_interface(), node->get_node_clock_interface(),
      tf2::durationFromSec(scan_timeout_));
    filter->registerCallback([this](Scan::ConstSharedPtr scan) {
      std::lock_guard<std::mutex> lock(scan_mutex_);
      if (!pending_scan_ || stampSeconds(*scan) > stampSeconds(*pending_scan_)) {
        pending_scan_ = std::move(scan);
      }
    });
    observation_subscribers_.push_back(subscriber);
    observation_notifiers_.push_back(filter);
    current_ = false;
    RCLCPP_INFO(
      logger_, "%s: LiDAR clearing %.2f m, marking %.2f m, memory %.2f s on %s",
      name_.c_str(), raytrace_range_, obstacle_range_, keep_time_, scan_topic_.c_str());
  }

  void updateBounds(
    double robot_x, double robot_y, double robot_yaw,
    double * min_x, double * min_y, double * max_x, double * max_y) override
  {
    std::lock_guard<nav2_costmap_2d::Costmap2D::mutex_t> lock(*getMutex());
    const double now = clock_->now().seconds();
    if (now < last_update_) {
      // Old clock epochs must not leave future-dated hits in memory.
      reset();
      addExtraBounds(origin_x_, origin_y_, origin_x_ + getSizeInMetersX(),
        origin_y_ + getSizeInMetersY());
    }
    last_update_ = now;
    Scan::ConstSharedPtr scan;
    {
      std::lock_guard<std::mutex> scan_lock(scan_mutex_);
      scan.swap(pending_scan_);
    }
    if (!enabled_) {
      return;
    }

    double observation_time = 0.0;
    if (scan) {
      observation_time = stampSeconds(*scan);
      const double age = now - observation_time;
      if (observation_time > 0.0 && observation_time > last_scan_time_ &&
        age >= -0.1 && age <= scan_timeout_)
      {
        if (prepareObservations(*scan)) {
          last_scan_time_ = observation_time;
        }
      }
    }

    // In one layer: clear along the new rays, then mark the new finite returns.
    // No old observation is replayed on subsequent update cycles.
    ObstacleLayer::updateBounds(robot_x, robot_y, robot_yaw, min_x, min_y, max_x, max_y);
    for (const auto & observation : static_marking_observations_) {
      rememberHits(observation, observation_time);
    }
    static_marking_observations_.clear();
    static_clearing_observations_.clear();

    for (auto it = hits_.begin(); it != hits_.end(); ) {
      unsigned int mx, my;
      const auto & hit = it->second;
      if (!worldToMap(hit.x, hit.y, mx, my) ||
        getCost(mx, my) != nav2_costmap_2d::LETHAL_OBSTACLE)
      {
        it = hits_.erase(it);  // Ray/footprint cleared it, or it left the window.
      } else if (now - hit.stamp >= keep_time_) {
        setCost(mx, my, default_value_);
        touch(hit.x, hit.y, min_x, min_y, max_x, max_y);
        it = hits_.erase(it);
      } else {
        ++it;
      }
    }
    // Expiring obstacles must not disguise a stopped sensor or failed TF.
    current_ = std::isfinite(last_scan_time_) &&
      now - last_scan_time_ >= -0.1 && now - last_scan_time_ <= scan_timeout_;
    if (!current_) {
      RCLCPP_WARN_THROTTLE(
        logger_, *clock_, 5000, "No recent valid LiDAR/TF on %s (timeout %.2f s)",
        scan_topic_.c_str(), scan_timeout_);
    }
  }

  void reset() override
  {
    std::lock_guard<nav2_costmap_2d::Costmap2D::mutex_t> lock(*getMutex());
    ObstacleLayer::reset();
    clearHistory();
    // The parent otherwise reports current after a reset without a new scan.
    was_reset_ = false;
  }

  void matchSize() override
  {
    std::lock_guard<nav2_costmap_2d::Costmap2D::mutex_t> lock(*getMutex());
    ObstacleLayer::matchSize();
    clearHistory();
  }

  void activate() override
  {
    reset();
    ObstacleLayer::activate();
  }

private:
  using Scan = sensor_msgs::msg::LaserScan;
  using ScanSubscriber = message_filters::Subscriber<Scan, rclcpp_lifecycle::LifecycleNode>;
  struct Hit {double x; double y; double stamp;};

  static double stampSeconds(const Scan & scan)
  {
    return rclcpp::Time(scan.header.stamp).seconds();
  }

  void clearHistory()
  {
    hits_.clear();
    static_marking_observations_.clear();
    static_clearing_observations_.clear();
    last_scan_time_ = -std::numeric_limits<double>::infinity();
    current_ = false;
    std::lock_guard<std::mutex> lock(scan_mutex_);
    pending_scan_.reset();
  }

  bool prepareObservations(const Scan & scan)
  {
    if (scan.ranges.empty() || !std::isfinite(scan.range_min) ||
      !std::isfinite(scan.range_max) || scan.range_min < 0.0 ||
      scan.range_max <= scan.range_min || !std::isfinite(scan.angle_min) ||
      !std::isfinite(scan.angle_max) ||
      !std::isfinite(scan.angle_increment) || scan.angle_increment == 0.0)
    {
      return false;
    }
    // An invalid return is not evidence of free space. Only a finite valid hit
    // or an explicitly enabled +Inf no-return can supply a clearing ray.
    Scan marking_scan = scan;
    Scan clearing_scan = scan;
    bool valid_beam = false;
    for (std::size_t i = 0; i < clearing_scan.ranges.size(); ++i) {
      auto & range = clearing_scan.ranges[i];
      if (std::isfinite(range) && range > 0.0f &&
        range >= scan.range_min && range < scan.range_max)
      {
        valid_beam = true;
      } else if (inf_is_valid_ && std::isinf(range) && range > 0.0f) {
        range = std::nextafter(scan.range_max, 0.0f);
        marking_scan.ranges[i] = std::numeric_limits<float>::quiet_NaN();
        valid_beam = true;
      } else {
        range = std::numeric_limits<float>::quiet_NaN();
        marking_scan.ranges[i] = range;
      }
    }
    if (!valid_beam) {
      return false;
    }
    try {
      // The filter has waited for the scan's actual timestamp. Never substitute
      // the latest TF or the current timestamp for an unavailable transform.
      const auto transform = tf_->lookupTransform(
        global_frame_, scan.header.frame_id, rclcpp::Time(scan.header.stamp));
      const auto project = [&](const Scan & input, double range_cutoff) {
          nav2_costmap_2d::Observation observation;
          observation.origin_.x = transform.transform.translation.x;
          observation.origin_.y = transform.transform.translation.y;
          observation.origin_.z = transform.transform.translation.z;
          observation.obstacle_max_range_ = obstacle_range_;
          observation.obstacle_min_range_ = scan.range_min;
          observation.raytrace_max_range_ = raytrace_range_;
          observation.raytrace_min_range_ = scan.range_min;
          sensor_msgs::msg::PointCloud2 cloud;
          projector_.projectLaser(input, cloud, range_cutoff);
          tf2::doTransform(cloud, *observation.cloud_, transform);
          return observation;
        };
      // Separate projections: synthetic +Inf endpoints can clear but never mark.
      // Restrict marking before the parent applies its grid-based range checks.
      auto marking = project(marking_scan, obstacle_range_);
      auto clearing = project(clearing_scan, -1.0);
      static_marking_observations_.push_back(marking);
      static_clearing_observations_.push_back(clearing);
      return true;
    } catch (const tf2::TransformException & error) {
      RCLCPP_WARN_THROTTLE(logger_, *clock_, 5000, "LiDAR TF: %s", error.what());
      return false;
    } catch (const std::runtime_error & error) {
      RCLCPP_WARN_THROTTLE(logger_, *clock_, 5000, "Invalid LiDAR scan: %s", error.what());
      return false;
    }
  }

  void rememberHits(const nav2_costmap_2d::Observation & observation, double stamp)
  {
    sensor_msgs::PointCloud2ConstIterator<float> x(*observation.cloud_, "x");
    sensor_msgs::PointCloud2ConstIterator<float> y(*observation.cloud_, "y");
    sensor_msgs::PointCloud2ConstIterator<float> z(*observation.cloud_, "z");
    for (; x != x.end(); ++x, ++y, ++z) {
      unsigned int mx, my;
      if (!std::isfinite(*x) || !std::isfinite(*y) || !std::isfinite(*z) ||
        *z < min_obstacle_height_ || *z > max_obstacle_height_ ||
        !worldToMap(*x, *y, mx, my) ||
        getCost(mx, my) != nav2_costmap_2d::LETHAL_OBSTACLE)
      {
        continue;
      }
      double wx, wy;
      mapToWorld(mx, my, wx, wy);
      // World keys retain the correct age when the local costmap rolls.
      const auto key = std::make_pair(
        static_cast<int64_t>(std::floor(wx / resolution_)),
        static_cast<int64_t>(std::floor(wy / resolution_)));
      hits_[key] = Hit{wx, wy, stamp};
    }
  }

  std::mutex scan_mutex_;
  Scan::ConstSharedPtr pending_scan_;
  std::map<std::pair<int64_t, int64_t>, Hit> hits_;
  std::string scan_topic_;
  bool inf_is_valid_{true};
  double keep_time_{3.0};
  double scan_timeout_{0.6};
  double obstacle_range_{2.5};
  double raytrace_range_{3.0};
  double last_scan_time_{-std::numeric_limits<double>::infinity()};
  double last_update_{-std::numeric_limits<double>::infinity()};
};

}  // namespace launch_rosie

PLUGINLIB_EXPORT_CLASS(launch_rosie::TemporalLidarLayer, nav2_costmap_2d::Layer)
