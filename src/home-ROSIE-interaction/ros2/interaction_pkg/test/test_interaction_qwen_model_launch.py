"""Model selection on all deployment paths, without starting any process."""
import importlib.util
from pathlib import Path

import pytest


@pytest.fixture(params=["interaction_nuc", "interaction_pandora"])
def voice_launch(request, tmp_path, monkeypatch):
    pytest.importorskip("launch_ros")
    path = Path(__file__).resolve().parents[1] / "launch" / (request.param + ".launch.py")
    spec = importlib.util.spec_from_file_location(request.param, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "LaunchDescription", lambda actions: actions)
    monkeypatch.setattr(module, "ExecuteProcess", lambda **kwargs: kwargs)
    if hasattr(module, "LogInfo"):
        monkeypatch.setattr(module, "LogInfo", lambda **kwargs: kwargs)
    if hasattr(module, "Node"):
        monkeypatch.setattr(module, "Node", lambda **kwargs: kwargs)
    if hasattr(module, "IncludeLaunchDescription"):
        monkeypatch.setattr(module, "IncludeLaunchDescription", lambda source: {"include": source})
        monkeypatch.setattr(module, "PythonLaunchDescriptionSource", lambda path: path)
    if hasattr(module, "server_warning"):
        monkeypatch.setattr(module, "server_warning", lambda *args: [])
    for relative in ("build/bin/llama-server", "build/bin/whisper-server",
                     "models/Qwen3-4B-Q4_K_M.gguf", "models/Qwen3-1.7B-Q4_K_M.gguf",
                     "models/whisper.bin", "vad-python", "silero.onnx"):
        asset = tmp_path / relative
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.touch()
        asset.chmod(0o755)
    for key, value in {
        "ROSIE_LLAMA_DIR": str(tmp_path), "ROSIE_WHISPER_DIR": str(tmp_path),
        "ROSIE_WHISPER_MODEL": "whisper.bin", "ROSIE_VAD_PYTHON": str(tmp_path / "vad-python"),
        "ROSIE_SILERO_MODEL": str(tmp_path / "silero.onnx"),
        "ROSIE_QWEN_ON": "pandora" if request.param == "interaction_pandora" else "nuc",
        "ROSIE_RESTAURANT_PARAMS": "", "ROSIE_QWEN_SERVER_PORT": "8080",
        "ROSIE_HUMAN_PARAMS": "",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("ROSIE_QWEN_MODEL", raising=False)
    return module, tmp_path


def selected_server(module):
    return next(item for item in module.generate_launch_description()
                if isinstance(item, dict) and item.get("name") == "qwen3_server")


def test_default_loads_1_7b_with_existing_context_budget(voice_launch):
    module, directory = voice_launch
    command = selected_server(module)["cmd"]
    assert command[command.index("-m")+1] == str(directory / "models/Qwen3-1.7B-Q4_K_M.gguf")
    assert command[command.index("-c")+1] == "2048"
    assert command[command.index("--port")+1] == "8080"



@pytest.mark.parametrize("selection", ["Qwen3-1.7B-Q4_K_M.gguf", "models/Qwen3-4B-Q4_K_M.gguf", "absolute"])
def test_explicit_model_selection_and_rollback(voice_launch, monkeypatch, selection):
    module, directory = voice_launch
    expected = directory / "models" / Path(selection).name
    if selection == "absolute":
        expected = directory / "models/Qwen3-4B-Q4_K_M.gguf"
        selection = str(expected)
    monkeypatch.setenv("ROSIE_QWEN_MODEL", selection)
    command = selected_server(module)["cmd"]
    assert command[command.index("-m")+1] == str(expected)


def test_missing_default_does_not_silently_use_4b(voice_launch):
    module, directory = voice_launch
    (directory / "models/Qwen3-1.7B-Q4_K_M.gguf").unlink()
    with pytest.raises(FileNotFoundError):
        module.generate_launch_description()


@pytest.mark.parametrize("name", ["interaction", "interaction_vad"])
def test_old_launch_names_include_only_the_nuc_launch(name, tmp_path, monkeypatch):
    monkeypatch.setenv("ROS_LOG_DIR", str(tmp_path / "ros-log"))
    pytest.importorskip("launch_ros")
    from launch import LaunchContext, LaunchDescription
    from launch.actions import IncludeLaunchDescription
    path = Path(__file__).resolve().parents[1] / "launch" / (name + ".launch.py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    [action] = module.generate_launch_description().entities
    assert isinstance(action, IncludeLaunchDescription)
    source = action.launch_description_source
    loaded = []
    def load_child(location):
        loaded.append(location)
        return LaunchDescription()
    monkeypatch.setattr(source, "_get_launch_description", load_child)
    source.get_launch_description(LaunchContext())
    assert loaded == [str(path.with_name("interaction_nuc.launch.py"))]


def test_nuc_needs_no_whisper_binaries_or_model(voice_launch, monkeypatch):
    module, directory = voice_launch
    if module.__name__ != "interaction_nuc":
        return  # Pandora still needs its own server and model.
    (directory / "build/bin/whisper-server").unlink()
    (directory / "models/whisper.bin").unlink()
    monkeypatch.delenv("ROSIE_WHISPER_DIR")
    monkeypatch.delenv("ROSIE_WHISPER_MODEL")
    actions = module.generate_launch_description()
    assert not any(item.get("name") == "whisper_server" for item in actions)
    stt = next(item for item in actions if item.get("name") == "silero_whisper_stt")
    assert stt["additional_env"]["ROSIE_WHISPER_SERVER_URL"].endswith(":8091/inference")


@pytest.mark.parametrize("detector", ["silero", "energy"])
def test_nuc_defaults_to_remote_qwen_without_local_assets(voice_launch, monkeypatch, detector):
    module, directory = voice_launch
    if module.__name__ != "interaction_nuc":
        pytest.skip("NUC client test")
    monkeypatch.delenv("ROSIE_QWEN_ON")
    monkeypatch.delenv("ROSIE_LLAMA_DIR")
    monkeypatch.setenv("ROSIE_PANDORA_HOST", "192.168.0.30")
    (directory / "build/bin/llama-server").unlink()
    (directory / "models/Qwen3-1.7B-Q4_K_M.gguf").unlink()
    (directory / "models/Qwen3-4B-Q4_K_M.gguf").unlink()
    monkeypatch.setenv("ROSIE_QWEN_MODEL", "Qwen3-4B-Q4_K_M.gguf")
    actions = module.generate_launch_description(speech_detector=detector)
    assert not any(item.get("name") == "qwen3_server" for item in actions)
    interaction = next(item for item in actions if item.get("executable") == "interaction_node")
    assert interaction["additional_env"]["ROSIE_QWEN_SERVER_URL"] == "http://192.168.0.30:8080/v1/chat/completions"
    assert module.qwen_location() == "pandora"


def test_preflight_follows_selected_server(monkeypatch):
    path = Path(__file__).resolve().parents[3] / "tools/rosie_preflight.py"
    spec = importlib.util.spec_from_file_location("preflight_remote_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("ROSIE_QWEN_ON", "ROSIE_PANDORA_HOST", "ROSIE_QWEN_SERVER_PORT"):
        monkeypatch.delenv(name, raising=False)
    assert module.default_qwen_health_url() == "http://192.168.0.30:8080/health"
    monkeypatch.setenv("ROSIE_PANDORA_HOST", "192.168.0.31")
    monkeypatch.setenv("ROSIE_QWEN_SERVER_PORT", "8082")
    assert module.default_qwen_health_url() == "http://192.168.0.31:8082/health"
    monkeypatch.setenv("ROSIE_QWEN_ON", "nuc")
    assert module.default_qwen_health_url() == "http://127.0.0.1:8082/health"


def test_human_configuration_is_forwarded_to_interaction(voice_launch, monkeypatch):
    module, directory = voice_launch
    if module.__name__ != 'interaction_nuc':
        pytest.skip('NUC launch configuration')
    config = directory / 'human.yaml'
    config.write_text('rosie_interaction:\n  ros__parameters:\n    human.seat_s0: cadeira_2\n')
    monkeypatch.setenv('ROSIE_HUMAN_PARAMS', str(config))
    actions = module.generate_launch_description(speech_detector='energy')
    node = next(item for item in actions if item.get('executable') == 'interaction_node')
    assert str(config) in node['parameters']


def test_emeet_selects_silero_and_independent_doorbell_branch(voice_launch, monkeypatch):
    module, directory = voice_launch
    if module.__name__ != 'interaction_nuc':
        pytest.skip('NUC EMEET profile')
    path = Path(module.__file__).with_name('interaction_nuc_emeet.launch.py')
    spec = importlib.util.spec_from_file_location('emeet_profile', path)
    emeet = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(emeet)
    monkeypatch.setenv('ROSIE_QWEN_ON', 'pandora')
    monkeypatch.delenv('ROSIE_DOORBELL_ENABLED', raising=False)
    # Keep the actual EMEET profile call, replacing only its child import.
    monkeypatch.setattr(emeet.importlib.util, 'module_from_spec', lambda _: module)
    monkeypatch.setattr(emeet.importlib.util, 'spec_from_file_location',
                        lambda *args: type('Spec', (), {'loader': type(
                            'Loader', (), {'exec_module': lambda self, mod: None})()})())
    actions = emeet.generate_launch_description()
    stt = next(item for item in actions if item.get('name') == 'silero_whisper_stt')
    assert stt['additional_env']['ROSIE_SILERO_MODEL'] == str(directory / 'silero.onnx')
    assert stt['additional_env']['ROSIE_PULSE_SOURCE'] == emeet.EMEET_SOURCE
    assert stt['additional_env']['ROSIE_STT_WAKE_ANYWHERE'] == '1'
    assert stt['additional_env']['ROSIE_DOORBELL_ENABLED'] == '1'
    assert not any(item.get('name') in ('energy_whisper_stt', 'qwen3_server', 'whisper_server')
                   for item in actions)
