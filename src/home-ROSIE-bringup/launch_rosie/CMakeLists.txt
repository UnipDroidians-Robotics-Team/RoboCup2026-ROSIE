cmake_minimum_required(VERSION 3.8)
project(launch_rosie)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(nav2_costmap_2d REQUIRED)
find_package(rclcpp REQUIRED)
find_package(pluginlib REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(laser_geometry REQUIRED)
find_package(message_filters REQUIRED)
find_package(tf2 REQUIRED)
find_package(tf2_ros REQUIRED)
find_package(tf2_sensor_msgs REQUIRED)
find_package(tf2_geometry_msgs REQUIRED)
find_package(rosie_map_interfaces REQUIRED)
find_package(std_msgs REQUIRED)
find_package(std_srvs REQUIRED)
find_package(geometry_msgs REQUIRED)

# Install the existing Python module and preserve ros2 run's executable name.
ament_python_install_package(${PROJECT_NAME})
install(PROGRAMS launch_rosie/auto_localization.py
  DESTINATION lib/${PROJECT_NAME}
  RENAME auto_localization)
install(PROGRAMS launch_rosie/ground_filter_node.py
  DESTINATION lib/${PROJECT_NAME}
  RENAME ground_filter_preview)

# Local LiDAR layer belongs to this bringup package; no separate ROS package.
add_library(launch_rosie_costmap_layers SHARED src/temporal_lidar_layer.cpp src/semantic_object_layer.cpp src/depth_memory_layer.cpp)
target_compile_features(launch_rosie_costmap_layers PUBLIC cxx_std_17)
target_compile_options(launch_rosie_costmap_layers PRIVATE -Wall -Wextra -Wpedantic)
ament_target_dependencies(launch_rosie_costmap_layers
  nav2_costmap_2d rclcpp pluginlib sensor_msgs laser_geometry message_filters
  tf2 tf2_ros tf2_sensor_msgs tf2_geometry_msgs rosie_map_interfaces)
pluginlib_export_plugin_description_file(nav2_costmap_2d costmap_plugins.xml)
install(TARGETS launch_rosie_costmap_layers
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin)

add_executable(depth_memory src/depth_memory_node.cpp)
target_compile_features(depth_memory PUBLIC cxx_std_17)
target_compile_options(depth_memory PRIVATE -O2 -Wall -Wextra -Wpedantic)
ament_target_dependencies(depth_memory rclcpp sensor_msgs geometry_msgs std_msgs std_srvs tf2 tf2_ros tf2_geometry_msgs)
install(TARGETS depth_memory DESTINATION lib/${PROJECT_NAME})

install(DIRECTORY launch params rviz behaviors
  DESTINATION share/${PROJECT_NAME}
  PATTERN "__pycache__" EXCLUDE)
install(DIRECTORY maps DESTINATION share/${PROJECT_NAME} OPTIONAL)
install(FILES README.md DESTINATION share/${PROJECT_NAME})

if(BUILD_TESTING)
  add_executable(test_depth_geometry test/test_depth_geometry.cpp)
  target_compile_features(test_depth_geometry PUBLIC cxx_std_17)
  target_compile_options(test_depth_geometry PRIVATE -O2 -Wall -Wextra -Wpedantic)
  add_test(NAME depth_geometry COMMAND test_depth_geometry)
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_pytest_test(ground_filter_test test/test_ground_filter.py)
endif()

ament_package()
