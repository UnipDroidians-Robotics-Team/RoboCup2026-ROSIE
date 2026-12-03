"""Exercise the Humble timestamp adapter without creating a ROS node."""
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock, patch, AsyncMock


def load_adapter():
    spec = importlib.util.spec_from_file_location(
        'discard_executor_under_test',
        Path(__file__).parents[1] / 'rosie_interaction/subscription_executor.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_selected_callback_receives_dds_timestamp():
    module = load_adapter()
    for cls in (module.SpeechExecutor, module.InteractionExecutor):
        # No DDS, executor threads, network, or robot hardware are needed.
        executor = object.__new__(cls)
        executor._sigint_gc = None
        callback = Mock()
        executor._metadata_callbacks = (callback,)
        handle = MagicMock()
        msg = SimpleNamespace(data='Hello')
        handle.take_message.return_value = (msg, {'source_timestamp': 123})
        sub = SimpleNamespace(callback=callback, handle=handle,
                              msg_type=type(msg), raw=False)
        item = executor._take_subscription(sub)
        asyncio.run(executor._execute_subscription(sub, item))
        callback.assert_called_once_with(msg, SimpleNamespace(source_timestamp=123))
        callback.reset_mock()
        handle.take_message.return_value = None
        asyncio.run(executor._execute_subscription(sub, executor._take_subscription(sub)))
        callback.assert_not_called()


def test_other_callbacks_use_standard_executor_contract():
    module = load_adapter()
    executor = object.__new__(module.InteractionExecutor)
    executor._sigint_gc = None
    executor._metadata_callbacks = ()
    sub = SimpleNamespace(callback=Mock())
    with patch.object(module.SingleThreadedExecutor, '_take_subscription', return_value='plain') as take:
        assert executor._take_subscription(sub) == 'plain'
        take.assert_called_once_with(sub)
    with patch.object(module.SingleThreadedExecutor, '_execute_subscription', new_callable=AsyncMock) as execute:
        asyncio.run(executor._execute_subscription(sub, 'plain'))
        execute.assert_awaited_once_with(sub, 'plain')
