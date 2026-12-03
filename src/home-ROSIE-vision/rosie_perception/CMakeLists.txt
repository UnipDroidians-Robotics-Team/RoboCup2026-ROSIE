cmake_minimum_required(VERSION 3.8)
project(rosie_perception)

find_package(ament_cmake REQUIRED)

install(PROGRAMS
  rosie_perception/perception_node.py
  DESTINATION lib/${PROJECT_NAME}
  RENAME rosie_perception_node
)

install(PROGRAMS rosie_perception/follow_person_node.py
  DESTINATION lib/${PROJECT_NAME} RENAME follow_person_node)
install(PROGRAMS rosie_perception/depth_obstacles_node.py
  DESTINATION lib/${PROJECT_NAME} RENAME depth_obstacles_node)
install(PROGRAMS rosie_perception/calibrate_camera_tilt.py
  DESTINATION lib/${PROJECT_NAME} RENAME calibrate_camera_tilt)
install(PROGRAMS rosie_perception/restaurant_test.py
  DESTINATION lib/${PROJECT_NAME} RENAME restaurant_test)
install(PROGRAMS rosie_perception/door_node.py
  DESTINATION lib/${PROJECT_NAME} RENAME door_node)

install(DIRECTORY
  launch
  config
  models
  DESTINATION share/${PROJECT_NAME}
  PATTERN "__pycache__" EXCLUDE
  PATTERN "*.pyc" EXCLUDE
)

install(FILES
  # Functional parts.
  rosie_perception/detection.py
  rosie_perception/identity.py
  rosie_perception/depth.py
  rosie_perception/objects.py
  rosie_perception/evidence.py
  rosie_perception/door.py
  rosie_perception/person.py
  rosie_perception/navigation.py
  rosie_perception/helpers.py
  # Services (one file each).
  rosie_perception/count_object_service.py
  rosie_perception/count_people_service.py
  rosie_perception/arm_raised_hand_service.py
  rosie_perception/follow_person_service.py
  rosie_perception/stop_following_service.py
  rosie_perception/send_evidence_service.py
  # Actions (one file each) and the shared motion coordinator.
  rosie_perception/find_object_action.py
  rosie_perception/register_person_action.py
  rosie_perception/approach_raised_hand_action.py
  rosie_perception/approach_person_action.py
  rosie_perception/follow_person_action.py
  rosie_perception/person_actions.py
  rosie_perception/wait_for_door_open_action.py
  DESTINATION lib/${PROJECT_NAME}
)

install(FILES README.md DESTINATION share/${PROJECT_NAME})
# Create empty runtime locations. Never install/copy private profiles or logs,
# and never overwrite runtime data on a rebuild.
install(DIRECTORY DESTINATION share/${PROJECT_NAME}/data/people)
install(DIRECTORY DESTINATION share/${PROJECT_NAME}/data/log)
install(FILES data/README.md DESTINATION share/${PROJECT_NAME}/data)
install(DIRECTORY docs DESTINATION share/${PROJECT_NAME})
if(BUILD_TESTING)
  find_package(ament_cmake_test REQUIRED)
  find_package(Python3 REQUIRED COMPONENTS Interpreter)
  ament_add_test(perception_unit
    COMMAND ${Python3_EXECUTABLE} -m unittest discover -s ${CMAKE_CURRENT_SOURCE_DIR}/test -v
    GENERATE_RESULT_FOR_RETURN_CODE_ZERO
  )
endif()
ament_package()
