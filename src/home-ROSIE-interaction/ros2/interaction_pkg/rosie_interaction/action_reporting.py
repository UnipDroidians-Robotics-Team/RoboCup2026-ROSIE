"""Forward ROS 2 results to the optional Interaction reporting system."""


def report_action_result(node, action_name, response):
    callback = getattr(node, "record_action_result", None)
    if not callable(callback):
        return

    try:
        callback(action_name, response.status, response.result)
    except Exception as exc:
        # Reporting cannot stop the Action result callback or robot speech.
        node.get_logger().warning(f"Couldn't record {action_name} result: {exc}")


def report_service_result(node, service_name, response):
    callback = getattr(node, "record_service_result", None)
    if not callable(callback):
        return

    try:
        callback(service_name, response)
    except Exception as exc:
        node.get_logger().warning(f"Couldn't record {service_name} result: {exc}")
