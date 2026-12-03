cmake_minimum_required(VERSION 3.22)
project(rosie_moveit_config)

find_package(ament_cmake REQUIRED)

install(DIRECTORY config launch maps meshes urdf worlds DESTINATION share/${PROJECT_NAME})

install(PROGRAMS scripts/right_arm_demo.py scripts/pick_object.py scripts/bag_task.py scripts/sim_bag_guest.py
  scripts/manipulation_server.py scripts/manipulation_client.py
  DESTINATION lib/${PROJECT_NAME})

ament_package()
