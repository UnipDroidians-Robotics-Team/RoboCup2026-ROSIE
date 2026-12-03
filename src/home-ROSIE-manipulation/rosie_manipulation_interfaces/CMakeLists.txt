cmake_minimum_required(VERSION 3.8)
project(rosie_manipulation_interfaces)

find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "action/ManipulationTask.action"
  "action/PickObject.action"
  "action/PlaceObject.action"
  "action/DropObject.action"
  "action/PickBasket.action"
  "action/CloseBasket.action"
  "action/ReleaseBasket.action"
)

ament_export_dependencies(rosidl_default_runtime)
ament_package()
