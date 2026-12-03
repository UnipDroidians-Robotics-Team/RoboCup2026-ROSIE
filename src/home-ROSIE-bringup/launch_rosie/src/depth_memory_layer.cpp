// SPDX-License-Identifier: Apache-2.0
#include <cmath>
#include <memory>
#include <mutex>
#include <string>
#include "nav2_costmap_2d/costmap_layer.hpp"
#include "pluginlib/class_list_macros.hpp"
#include "sensor_msgs/msg/point_cloud2.hpp"
#include "sensor_msgs/point_cloud2_iterator.hpp"
#include "tf2/LinearMath/Transform.h"
#include "tf2_geometry_msgs/tf2_geometry_msgs.hpp"

namespace launch_rosie
{
// A full confirmed geometric snapshot shared by BOTH costmaps. LiDAR clearing
// cannot erase its contribution. Missing publisher/TF makes the layer not current.
class DepthMemoryLayer : public nav2_costmap_2d::CostmapLayer
{
public:
  void onInitialize() override
  {
    auto node=node_.lock();
    if (!node) {throw std::runtime_error("DepthMemoryLayer: node unavailable");}
    declareParameter("enabled",rclcpp::ParameterValue(true));
    declareParameter("topic",rclcpp::ParameterValue("/rosie/navigation/depth/memory"));
    declareParameter("voxel_size",rclcpp::ParameterValue(.05));
    declareParameter("snapshot_timeout",rclcpp::ParameterValue(.8));
    std::string topic;
    node->get_parameter(name_+".enabled",enabled_);
    node->get_parameter(name_+".topic",topic);
    node->get_parameter(name_+".voxel_size",voxel_);
    node->get_parameter(name_+".snapshot_timeout",timeout_);
    if (!std::isfinite(voxel_) || voxel_<.02 || voxel_>.2 ||
      !std::isfinite(timeout_) || timeout_<=0.) {throw std::invalid_argument("Invalid geometry layer settings");}
    global_frame_=layered_costmap_->getGlobalFrameID();
    default_value_=nav2_costmap_2d::NO_INFORMATION; matchSize();
    rclcpp::SubscriptionOptions options; options.callback_group=callback_group_;
    subscription_=node->create_subscription<Cloud>(topic,rclcpp::QoS(1).transient_local(),
      [this](Cloud::ConstSharedPtr msg) {
        if (msg->header.frame_id.empty() || msg->is_bigendian || msg->height!=1 ||
          msg->point_step!=12 || msg->width>200000 || msg->row_step!=12*msg->width ||
          msg->data.size()!=msg->row_step || msg->fields.size()!=3) {return;}
        for (size_t i=0;i<3;++i) {
          const auto & f=msg->fields[i];
          if (f.name!=std::string(1,"xyz"[i]) || f.offset!=4*i ||
            f.datatype!=sensor_msgs::msg::PointField::FLOAT32 || f.count!=1) {return;}
        }
        std::lock_guard<std::mutex> lock(pending_mutex_); pending_=msg;
      },options);
    current_=!enabled_;
  }
  bool isClearable() override {return false;}
  void reset() override {current_=!enabled_;}  // Nav2 recovery cannot erase blind-spot memory.
  void updateBounds(double robot_x,double robot_y,double,
    double * min_x,double * min_y,double * max_x,double * max_y) override
  {
    std::lock_guard<nav2_costmap_2d::Costmap2D::mutex_t> lock(*getMutex());
    if (!enabled_) {current_=true; return;}
    if (layered_costmap_->isRolling()) {
      updateOrigin(robot_x-getSizeInMetersX()/2,robot_y-getSizeInMetersY()/2);
    }
    touch(origin_x_,origin_y_,min_x,min_y,max_x,max_y);
    touch(origin_x_+getSizeInMetersX(),origin_y_+getSizeInMetersY(),min_x,min_y,max_x,max_y);
    useExtraBounds(min_x,min_y,max_x,max_y);
    const double now=clock_->now().seconds();
    if (now<last_clock_) {snapshot_.reset();}
    last_clock_=now;
    Cloud::ConstSharedPtr incoming;
    {std::lock_guard<std::mutex> pending_lock(pending_mutex_); incoming.swap(pending_);}
    if (incoming) {
      const double stamp=rclcpp::Time(incoming->header.stamp).seconds();
      const double previous=snapshot_ ? rclcpp::Time(snapshot_->header.stamp).seconds() : -1.;
      if (stamp>previous && now-stamp>=-.1 && now-stamp<=timeout_) {snapshot_=incoming;}
    }
    if (!snapshot_) {current_=false; resetMaps(); return;}
    const double age=now-rclcpp::Time(snapshot_->header.stamp).seconds();
    current_=age>=-.1 && age<=timeout_;
    try {
      tf2::Transform transform;
      tf2::fromMsg(tf_->lookupTransform(global_frame_,snapshot_->header.frame_id,
        tf2::TimePointZero).transform,transform);
      resetMaps();
      // Conservative coverage of each 5 cm voxel and the destination cell,
      // invariant under map/odom rotation. No object-sized disks, no blind-spot growth.
      const double radius=(voxel_+resolution_)*std::sqrt(2.)/2.;
      sensor_msgs::PointCloud2ConstIterator<float> x(*snapshot_,"x"),y(*snapshot_,"y"),z(*snapshot_,"z");
      for (;x!=x.end();++x,++y,++z) {
        if (!std::isfinite(*x) || !std::isfinite(*y) || !std::isfinite(*z) ||
          std::abs(*x)>1e5 || std::abs(*y)>1e5 || std::abs(*z)>1e5) {continue;}
        const auto p=transform*tf2::Vector3(*x,*y,*z);
        int x0,y0,x1,y1;
        worldToMapEnforceBounds(p.x()-radius,p.y()-radius,x0,y0);
        worldToMapEnforceBounds(p.x()+radius,p.y()+radius,x1,y1);
        for (int iy=y0;iy<=y1;++iy) {
          for (int ix=x0;ix<=x1;++ix) {
            double wx,wy; mapToWorld(ix,iy,wx,wy);
            if (std::hypot(wx-p.x(),wy-p.y())<=radius) {
              setCost(ix,iy,nav2_costmap_2d::LETHAL_OBSTACLE);
            }
          }
        }
      }
    } catch (const tf2::TransformException & error) {
      current_=false;
      RCLCPP_WARN_THROTTLE(logger_,*clock_,5000,"Depth memory TF unavailable: %s",error.what());
    }
  }
  void updateCosts(nav2_costmap_2d::Costmap2D & master,int x0,int y0,int x1,int y1) override
  {
    std::lock_guard<nav2_costmap_2d::Costmap2D::mutex_t> lock(*getMutex());
    if (enabled_) {updateWithMax(master,x0,y0,x1,y1);}
  }
private:
  using Cloud=sensor_msgs::msg::PointCloud2;
  rclcpp::Subscription<Cloud>::SharedPtr subscription_;
  Cloud::ConstSharedPtr pending_,snapshot_;
  std::mutex pending_mutex_;
  std::string global_frame_;
  double voxel_{.05},timeout_{.8};
  double last_clock_{-1.};
};
}  // namespace launch_rosie
PLUGINLIB_EXPORT_CLASS(launch_rosie::DepthMemoryLayer,nav2_costmap_2d::Layer)
