"""Keep DDS timestamps for selected callbacks on the installed ROS Humble.

Humble's executor otherwise discards the metadata returned by take_message.
Only the explicitly listed callbacks receive a second argument. Other ROS
callbacks retain the standard executor behavior.
"""
from types import SimpleNamespace

from rclpy.executors import (
    MultiThreadedExecutor, SingleThreadedExecutor, await_or_execute,
)


class _MessageInfoMixin:
    def __init__(self, *, metadata_callbacks, **kwargs):
        self._metadata_callbacks = tuple(metadata_callbacks)
        super().__init__(**kwargs)

    def _take_subscription(self, sub):
        if sub.callback not in self._metadata_callbacks:
            return super()._take_subscription(sub)
        with sub.handle:
            return sub.handle.take_message(sub.msg_type, sub.raw)

    async def _execute_subscription(self, sub, item):
        if sub.callback not in self._metadata_callbacks:
            return await super()._execute_subscription(sub, item)
        if item is not None:
            msg, info = item
            if isinstance(info, dict):
                info = SimpleNamespace(**info)
            await await_or_execute(sub.callback, msg, info)


class SpeechExecutor(_MessageInfoMixin, MultiThreadedExecutor):
    """Consume overlapping speech while the playback callback is running."""


class InteractionExecutor(_MessageInfoMixin, SingleThreadedExecutor):
    """Preserve single-threaded action dispatch and reject stale text."""
