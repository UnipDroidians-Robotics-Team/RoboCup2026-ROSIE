"""Reject delayed ROS 2 replies belonging to an earlier trial.

An Action or Service can finish after a previous procedure was cancelled.
The same executor object is reused for the next trial; without a generation
check, an old callback can mutate its new FSM. This helper does not cancel
or detach the old physical operation: that remains the requester's duty.
"""

from functools import wraps


def trial_callback(executor, callback):
    """Bind an async callback to the trial running when it was registered."""
    generation = executor._trial_generation

    @wraps(callback)
    def guarded(*args, **kwargs):
        if not executor.active or executor._trial_generation != generation:
            return None
        return callback(*args, **kwargs)

    return guarded
