# Session-scoped identity; independent of YOLO/person tracker IDs.
string id
string class_name
geometry_msgs/Point position
# Estimated horizontal occupied radius, including uncertainty margin (not robot inflation).
float32 radius
float32 confidence
builtin_interfaces/Time last_seen
bool visible
bool protection_active
