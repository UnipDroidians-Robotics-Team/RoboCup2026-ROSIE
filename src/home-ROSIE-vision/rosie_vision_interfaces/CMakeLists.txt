cmake_minimum_required(VERSION 3.8)
project(rosie_vision_interfaces)

find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)
find_package(action_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "srv/CountPeople.srv"
  "srv/CountObject.srv"
  "srv/FollowPerson.srv"
  "srv/StopFollowing.srv"
  "srv/ReceiveVisualEvidence.srv"
  "srv/SendVisualEvidence.srv"
  "action/ApproachPerson.action"
  "action/ApproachRaisedHand.action"
  "action/FollowPerson.action"
  "action/RegisterPerson.action"
  "action/FindObject.action"
  "action/WaitForDoorOpen.action"
  DEPENDENCIES action_msgs sensor_msgs
)

ament_export_dependencies(rosidl_default_runtime)
ament_package()
