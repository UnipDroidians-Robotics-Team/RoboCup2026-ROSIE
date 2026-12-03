// SPDX-License-Identifier: Apache-2.0
#include "depth_geometry.hpp"
#include <chrono>
#include <map>
#include <memory>
#include <sstream>
#include <string>
#include "rclcpp/rclcpp.hpp"
#include "geometry_msgs/msg/twist.hpp"
#include "sensor_msgs/msg/point_cloud2.hpp"
#include "sensor_msgs/point_cloud2_iterator.hpp"
#include "std_msgs/msg/string.hpp"
#include "std_srvs/srv/trigger.hpp"
#include "tf2/LinearMath/Transform.h"
#include "tf2_geometry_msgs/tf2_geometry_msgs.hpp"
#include "tf2_ros/buffer.h"
#include "tf2_ros/transform_listener.h"

using rosie_depth::Point;
using rosie_depth::Pose;
using Cloud = sensor_msgs::msg::PointCloud2;

class DepthMemory : public rclcpp::Node
{
public:
  DepthMemory() : Node("depth_memory"), tf_(get_clock()), listener_(tf_)
  {
    frame_=declare_parameter<std::string>("memory_frame", "odom");
    base_=declare_parameter<std::string>("base_frame", "base_footprint");
    filtered_=declare_parameter<bool>("use_ground_filter", true);
    rosie_depth::Settings settings;
    settings.voxel=declare_parameter<double>("voxel_size", .05);
    settings.radius=declare_parameter<double>("memory_radius", 3.0);
    settings.confirmations=declare_parameter<int>("confirmations", 3);
    settings.clear_confirmations=declare_parameter<int>("clear_confirmations", 3);
    settings.candidate_timeout=declare_parameter<double>("temporary_obstacle_time", 3.0);
    settings.static_min_duration=declare_parameter<double>("static_min_duration", 2.0);
    settings.max_cells=static_cast<size_t>(declare_parameter<int>("max_cells", 60000));
    if (settings.max_cells > 200000) {throw std::invalid_argument("max_cells exceeds limit");}
    memory_=std::make_unique<rosie_depth::Memory>(settings);
    min_height_=declare_parameter<double>("min_height", .08);
    max_height_=declare_parameter<double>("max_height", 1.8);
    sensor_timeout_=declare_parameter<double>("sensor_timeout", .6);
    tf_timeout_=declare_parameter<double>("tf_max_age", .5);
    half_x_=declare_parameter<double>("footprint_half_x", .23);
    half_y_=declare_parameter<double>("footprint_half_y", .23);
    self_half_x_=declare_parameter<double>("self_half_x", .21);
    self_half_y_=declare_parameter<double>("self_half_y", .21);
    max_v_=declare_parameter<double>("max_linear", .16);
    max_w_=declare_parameter<double>("max_angular", 2.0);
    reaction_=declare_parameter<double>("reaction_time", .3);
    decel_=declare_parameter<double>("linear_deceleration", .3);
    angular_decel_=declare_parameter<double>("angular_deceleration", 1.5);
    for (double value : {min_height_, max_height_, sensor_timeout_, tf_timeout_, half_x_, half_y_,
      self_half_x_, self_half_y_, max_v_, max_w_, reaction_, decel_, angular_decel_})
    {if (!std::isfinite(value) || value <= 0.) {throw std::invalid_argument("Invalid depth geometry parameter");}}
    if (frame_.empty() || base_.empty() || min_height_ >= max_height_ ||
      self_half_x_ >= half_x_ || self_half_y_ >= half_y_ || sensor_timeout_ > 2.)
    {throw std::invalid_argument("Invalid depth geometry bounds");}
    snapshot_pub_=create_publisher<Cloud>("/rosie/navigation/depth/memory", rclcpp::QoS(1).transient_local());
    status_pub_=create_publisher<std_msgs::msg::String>("/rosie/navigation/depth/memory_status", 1);
    command_pub_=create_publisher<geometry_msgs::msg::Twist>("/cmd_vel_depth_safe", 1);
    raw_sub_=create_subscription<Cloud>("/rosie/navigation/depth/points", rclcpp::SensorDataQoS(),
      [this](Cloud::ConstSharedPtr msg) {enqueue(msg, false);});
    class_sub_=create_subscription<Cloud>("/rosie/navigation/depth/classified", 2,
      [this](Cloud::ConstSharedPtr msg) {
        const auto stamp=rclcpp::Time(msg->header.stamp);
        if (!valid_cloud(*msg,true) || now().seconds()-stamp.seconds()>1. ||
          now().seconds()-stamp.seconds()<-.1 || stamp.seconds()<=0.) {return;}
        classified_[stamp.nanoseconds()]=msg;
        while (classified_.size()>16) {classified_.erase(classified_.begin());}
        apply_classification();
      });
    if (filtered_) {
      filtered_sub_=create_subscription<Cloud>("/rosie/navigation/depth/filtered", rclcpp::SensorDataQoS(),
        [this](Cloud::ConstSharedPtr msg) {enqueue(msg, true);});
    }
    command_sub_=create_subscription<geometry_msgs::msg::Twist>("/cmd_vel", 1,
      [this](geometry_msgs::msg::Twist::ConstSharedPtr msg) {
        command_=*msg; command_at_=steady();
        if (!std::isfinite(command_.linear.x) || !std::isfinite(command_.angular.z) ||
          command_.linear.y != 0. || command_.linear.z != 0. ||
          command_.angular.x != 0. || command_.angular.y != 0.)
        {command_=geometry_msgs::msg::Twist(); command_at_=-1.;}
      });
    reset_=create_service<std_srvs::srv::Trigger>("/rosie/navigation/depth/reset_memory",
      [this](const std::shared_ptr<std_srvs::srv::Trigger::Request>,
        std::shared_ptr<std_srvs::srv::Trigger::Response> response) {
        Pose pose;
        if (std::abs(command_.linear.x)>1e-6 || std::abs(command_.angular.z)>1e-6 ||
          steady()-zero_since_<1. || !current_pose(pose))
        {response->success=false; response->message="Stop commands and wait 1 s with valid base TF before explicit reset."; return;}
        memory_->reset(); previous_valid_=false; fault_.clear(); raw_.clear(); filtered_clouds_.clear();
        classified_.clear(); last_classification_=-1.;
        input_state_="WAITING_DEPTH"; last_input_=-1.; guard_points_.clear();
        // Explicit reset clears both consumers, but requires fresh depth before motion.
        publish_snapshot(now());
        response->success=true; response->message="Geometry reset; motion waits for fresh synchronized depth.";
      });
    guard_timer_=create_wall_timer(std::chrono::milliseconds(33), [this]() {guard();});
    // The cloud often arrives before the odometry transform bracketing its
    // timestamp. Retry the pending pair instead of dropping every such frame.
    retry_timer_=create_wall_timer(std::chrono::milliseconds(30), [this]() {
      if (!raw_.empty()) {auto pending=raw_.rbegin()->second; enqueue(pending,false);}
      apply_classification();
    });
    status_timer_=create_wall_timer(std::chrono::milliseconds(200), [this]() {status();});
    RCLCPP_INFO(get_logger(), "Depth geometry: 5 cm cells, bounded 3D memory, measured ray clearing; velocity gate active.");
  }

private:
  static double steady()
  {return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();}
  static Pose pose_of(const tf2::Transform & tf)
  {
    double roll, pitch, yaw; tf.getBasis().getRPY(roll,pitch,yaw);
    return {tf.getOrigin().x(),tf.getOrigin().y(),tf.getOrigin().z(),yaw};
  }
  tf2::Transform lookup(const std::string & source, rclcpp::Time stamp)
  {
    const auto msg=tf_.lookupTransform(frame_,source,stamp);
    const auto & q=msg.transform.rotation;
    const auto & p=msg.transform.translation;
    const double norm=q.x*q.x+q.y*q.y+q.z*q.z+q.w*q.w;
    if (!rosie_depth::Memory::finite({p.x,p.y,p.z}) || !std::isfinite(norm) || std::abs(norm-1.)>.02) {
      throw std::runtime_error("INVALID_TF");
    }
    tf2::Transform result; tf2::fromMsg(msg.transform,result); return result;
  }
  bool current_pose(Pose & pose)
  {
    try {
      const auto msg=tf_.lookupTransform(frame_,base_,tf2::TimePointZero);
      const double stamp=rclcpp::Time(msg.header.stamp).seconds();
      const double age=now().seconds()-stamp;
      if (stamp != 0. && (age < -.1 || age > tf_timeout_)) {return false;}
      pose=pose_of(lookup(base_,rclcpp::Time(0,0,get_clock()->get_clock_type())));
      return rosie_depth::Memory::finite({pose.x,pose.y,pose.z}) && std::isfinite(pose.yaw);
    } catch (const std::exception &) {return false;}
  }
  static bool valid_cloud(const Cloud & msg, bool classified=false)
  {
    const unsigned int stride=classified ? 16 : 12;
    if (msg.header.frame_id.empty() || msg.is_bigendian || msg.height!=1 || msg.width>200000 ||
      msg.point_step!=stride || msg.row_step!=msg.width*stride || msg.data.size()!=msg.row_step) {return false;}
    const std::vector<std::string> names={"x","y","z","persistence"};
    for (size_t i=0;i<(classified ? 4u : 3u);++i) {
      bool found=false;
      for (const auto & f : msg.fields) {
        found=found || (f.name==names[i] && f.offset==4*i &&
          f.datatype==sensor_msgs::msg::PointField::FLOAT32 && f.count==1);
      }
      if (!found) {return false;}
    }
    return true;
  }
  void apply_classification()
  {
    if (!fault_.empty()) {return;}
    for (auto it=classified_.begin();it!=classified_.end();) {
      const auto & msg=*it->second;
      const auto stamp=rclcpp::Time(msg.header.stamp);
      const double t=stamp.seconds();
      if (now().seconds()-t>1.) {it=classified_.erase(it); continue;}
      if (t>last_input_) {++it; continue;}
      try {
        const auto tf=lookup(msg.header.frame_id,stamp);
        std::vector<rosie_depth::ClassifiedPoint> points;
        points.reserve(msg.width);
        sensor_msgs::PointCloud2ConstIterator<float> x(msg,"x"),y(msg,"y"),z(msg,"z"),label(msg,"persistence");
        bool valid=true;
        for (;x!=x.end();++x,++y,++z,++label) {
          if (!rosie_depth::Memory::finite({*x,*y,*z}) ||
            !(*label==0.f || *label==1.f || *label==2.f)) {valid=false; break;}
          const auto v=tf*tf2::Vector3(*x,*y,*z);
          points.push_back({{v.x(),v.y(),v.z()},static_cast<int>(*label)});
        }
        if (valid) {
          memory_->classify(points,t);
          last_classification_=std::max(last_classification_,t);
        }
        it=classified_.erase(it);
      } catch (const std::exception &) {++it;}
    }
  }
  std::vector<Point> transform(const Cloud & msg, const tf2::Transform & tf, Pose base, bool obstacles)
  {
    std::vector<Point> points; points.reserve(msg.width);
    sensor_msgs::PointCloud2ConstIterator<float> x(msg,"x"),y(msg,"y"),z(msg,"z");
    for (;x!=x.end();++x,++y,++z) {
      if (!rosie_depth::Memory::finite({*x,*y,*z})) {continue;}
      const auto v=tf*tf2::Vector3(*x,*y,*z);
      Point p{v.x(),v.y(),v.z()};
      if (!rosie_depth::Memory::finite(p)) {continue;}
      // Only remove NEW returns on the known physical body. Never clear a
      // previously remembered cell just because the base moved onto it.
      if (p.z >= base.z && p.z <= base.z+max_height_ &&
        rosie_depth::inside_body(p,base,self_half_x_,self_half_y_)) {continue;}
      if (!obstacles || (p.z >= base.z+min_height_ && p.z <= base.z+max_height_)) {points.push_back(p);}
    }
    return points;
  }
  void enqueue(Cloud::ConstSharedPtr msg, bool filtered)
  {
    const auto stamp=rclcpp::Time(msg->header.stamp);
    const double age=now().seconds()-stamp.seconds();
    if (!valid_cloud(*msg)) {input_state_="INVALID_CLOUD"; return;}
    if (stamp.seconds()<=0 || age<-.1 || age>sensor_timeout_) {input_state_="STALE_DEPTH"; return;}
    if (stamp.seconds()<=last_input_) {return;}
    auto & queue=filtered ? filtered_clouds_ : raw_;
    queue[stamp.nanoseconds()]=msg;
    while (queue.size()>6) {queue.erase(queue.begin());}
    const auto raw=raw_.find(stamp.nanoseconds());
    const auto clean=filtered_clouds_.find(stamp.nanoseconds());
    if (raw==raw_.end() || (filtered_ && clean==filtered_clouds_.end())) {return;}
    auto raw_msg=raw->second;
    auto obstacle_msg=filtered_ ? clean->second : raw_msg;
    if (raw_msg->header.frame_id!=obstacle_msg->header.frame_id || raw_msg->width<5) {
      input_state_="INVALID_PAIR"; return;
    }
    const double started=steady();
    try {
      const auto camera_tf=lookup(raw_msg->header.frame_id,stamp);
      const auto base_tf=lookup(base_,stamp);
      const auto pose=pose_of(base_tf);
      Pose current;
      if (!current_pose(current)) {input_state_="STALE_BASE_TF"; return;}
      if (previous_valid_) {
        const double dt=stamp.seconds()-last_input_;
        const double angle=std::abs(std::remainder(pose.yaw-previous_.yaw,2*M_PI));
        if (std::hypot(pose.x-previous_.x,pose.y-previous_.y)>.15+.5*dt ||
          std::abs(pose.z-previous_.z)>.1 || angle>.2+2.5*dt) {fault_="ODOM_JUMP_RESET_REQUIRED";}
      }
      if (!fault_.empty()) {return;}
      const auto raw_points=transform(*raw_msg,camera_tf,pose,false);
      if (raw_points.size()<5) {input_state_="NO_VALID_DEPTH"; return;}
      const auto obstacle_points=transform(*obstacle_msg,camera_tf,pose,true);
      const auto origin=camera_tf.getOrigin();
      memory_->update(obstacle_points,raw_points,{origin.x(),origin.y(),origin.z()},
        {pose.x,pose.y,pose.z},stamp.seconds());
      if (memory_->overflow) {fault_="MEMORY_FULL_RESET_REQUIRED";}
      previous_=pose; previous_valid_=true; last_input_=stamp.seconds();
      apply_classification();
      input_state_="STREAMING"; guard_points_=memory_->points(false);
      publish_snapshot(stamp);
      raw_.erase(raw_.begin(),raw_.upper_bound(stamp.nanoseconds()));
      filtered_clouds_.erase(filtered_clouds_.begin(),filtered_clouds_.upper_bound(stamp.nanoseconds()));
    } catch (const std::exception &) {
      // Pending interpolation is normal. Keep the last validated observation
      // usable until its deadline, rather than pulsing zero on every new image.
      input_state_=(last_input_>=0. && now().seconds()-last_input_<=sensor_timeout_) ?
        "STREAMING" : "WAITING_TF";
    }
    processing_ms_=(steady()-started)*1000.;
  }
  void publish_snapshot(rclcpp::Time stamp)
  {
    Cloud cloud;
    cloud.header.frame_id=frame_; cloud.header.stamp=stamp;
    sensor_msgs::PointCloud2Modifier mod(cloud);
    mod.setPointCloud2Fields(3,"x",1,sensor_msgs::msg::PointField::FLOAT32,
      "y",1,sensor_msgs::msg::PointField::FLOAT32,"z",1,sensor_msgs::msg::PointField::FLOAT32);
    // Temporary people/unknown points remain obstacles in BOTH costmaps too.
    const auto points=memory_->points(false);
    mod.resize(points.size()); cloud.height=1; cloud.width=points.size();
    cloud.row_step=cloud.width*cloud.point_step; cloud.is_dense=true;
    sensor_msgs::PointCloud2Iterator<float> x(cloud,"x"),y(cloud,"y"),z(cloud,"z");
    for (auto p : points) {*x=p.x; *y=p.y; *z=p.z; ++x; ++y; ++z;}
    confirmed_count_=memory_->points(true).size(); snapshot_pub_->publish(cloud);
  }
  void guard()
  {
    geometry_msgs::msg::Twist output;
    Pose pose;
    const double t=now().seconds();
    if (last_clock_>t+.01) {fault_="CLOCK_RESET_REQUIRED";}
    last_clock_=t;
    const bool pose_valid=current_pose(pose);
    const double age=t-last_input_;
    if (pose_valid && previous_valid_ && age>=0. &&
      (std::hypot(pose.x-previous_.x,pose.y-previous_.y)>.15+.5*age ||
      std::abs(pose.z-previous_.z)>.1 ||
      std::abs(std::remainder(pose.yaw-previous_.yaw,2*M_PI))>.2+2.5*age))
    {fault_="ODOM_JUMP_RESET_REQUIRED";}
    if (!fault_.empty()) {guard_state_=fault_;}
    else if (!pose_valid) {guard_state_="WAITING_BASE_TF";}
    else if (input_state_!="STREAMING" || last_input_<0 || age<-.1 || age>sensor_timeout_) {
      guard_state_="WAITING_FRESH_DEPTH";
    } else if (steady()-command_at_>.5) {guard_state_="WAITING_COMMAND";}
    else {
      const double v=std::clamp(command_.linear.x,-max_v_,max_v_);
      const double w=std::clamp(command_.angular.z,-max_w_,max_w_);
      std::vector<Point> nearby;
      const double reach=std::hypot(half_x_,half_y_)+memory_->cfg.voxel+
        std::abs(v)*(reaction_+std::max(std::abs(v)/decel_,std::abs(w)/angular_decel_))+.1;
      for (auto p : guard_points_) {
        if (std::hypot(p.x-pose.x,p.y-pose.y)<=reach) {nearby.push_back(p);}
      }
      guard_state_="BLOCKED_GEOMETRY";
      for (double scale : {1.,.5,.25}) {
        if (rosie_depth::trajectory_clear(nearby,pose,v*scale,w*scale,half_x_,half_y_,
          memory_->cfg.voxel,reaction_,decel_,angular_decel_))
        {
          output.linear.x=v*scale; output.angular.z=w*scale;
          guard_state_=scale==1. ? "CLEAR" : "SLOWDOWN"; break;
        }
      }
    }
    if (std::abs(output.linear.x)>1e-6 || std::abs(output.angular.z)>1e-6) {zero_since_=steady();}
    command_pub_->publish(output);
  }
  void status()
  {
    std::ostringstream out;
    out << "{\"state\":\"" << guard_state_ << "\",\"input_state\":\"" << input_state_
        << "\",\"confirmed_cells\":" << confirmed_count_ << ",\"cells\":" << memory_->cells.size()
        << ",\"cleared_cells\":" << memory_->cleared << ",\"processing_ms\":" << processing_ms_
        << ",\"temporary_cells\":" << (memory_->cells.size()-confirmed_count_)
        << ",\"classification_state\":\"" << (last_classification_<0. ? "WAITING_CLASSIFICATION" :
          (now().seconds()-last_classification_>1.2 ? "STALE_CLASSIFICATION" : "CLASSIFIED")) << "\""
        << ",\"depth_age_s\":" << (last_input_<0 ? -1. : now().seconds()-last_input_) << "}";
    std_msgs::msg::String msg; msg.data=out.str(); status_pub_->publish(msg);
  }
  std::string frame_,base_,input_state_{"WAITING_DEPTH"},guard_state_{"WAITING_DEPTH"},fault_;
  bool filtered_{true},previous_valid_{false};
  Pose previous_{};
  double min_height_,max_height_,sensor_timeout_,tf_timeout_,half_x_,half_y_,self_half_x_,self_half_y_;
  double max_v_,max_w_,reaction_,decel_,angular_decel_;
  double command_at_{-1.},last_input_{-1.},last_clock_{-1.},zero_since_{steady()},processing_ms_{0.};
  double last_classification_{-1.};
  size_t confirmed_count_{0};
  geometry_msgs::msg::Twist command_;
  std::vector<Point> guard_points_;
  std::unique_ptr<rosie_depth::Memory> memory_;
  tf2_ros::Buffer tf_;
  tf2_ros::TransformListener listener_;
  std::map<int64_t,Cloud::ConstSharedPtr> raw_,filtered_clouds_,classified_;
  rclcpp::Subscription<Cloud>::SharedPtr raw_sub_,filtered_sub_,class_sub_;
  rclcpp::Subscription<geometry_msgs::msg::Twist>::SharedPtr command_sub_;
  rclcpp::Publisher<Cloud>::SharedPtr snapshot_pub_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr status_pub_;
  rclcpp::Publisher<geometry_msgs::msg::Twist>::SharedPtr command_pub_;
  rclcpp::Service<std_srvs::srv::Trigger>::SharedPtr reset_;
  rclcpp::TimerBase::SharedPtr guard_timer_,status_timer_,retry_timer_;
};

int main(int argc,char ** argv)
{
  rclcpp::init(argc,argv);
  rclcpp::spin(std::make_shared<DepthMemory>());
  rclcpp::shutdown(); return 0;
}
