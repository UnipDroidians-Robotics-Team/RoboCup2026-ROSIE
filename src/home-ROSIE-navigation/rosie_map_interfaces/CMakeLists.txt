cmake_minimum_required(VERSION 3.8)
project(rosie_map_interfaces)

find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(builtin_interfaces REQUIRED)
find_package(action_msgs REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "msg/MappedObject.msg"
  "msg/ObjectMap.msg"
  "action/NavigateToObject.action"
  "action/NavigateToLocation.action"
  "action/SaveMap.action"
  "srv/SaveMap.srv"
  "srv/AddLocation.srv"
  "srv/BeginRegion.srv"
  "srv/SetRegionGoal.srv"
  "srv/ResolveLocation.srv"
  "srv/GetSemanticContext.srv"
  "srv/ClassifyPoint.srv"
  DEPENDENCIES geometry_msgs std_msgs builtin_interfaces action_msgs
)

ament_export_dependencies(rosidl_default_runtime)
ament_package()
