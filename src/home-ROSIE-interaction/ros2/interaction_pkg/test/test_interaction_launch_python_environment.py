"""The interpreter selected by voice launch must retain its virtual environment."""

import importlib.util
from pathlib import Path
import subprocess
import venv

import pytest


@pytest.mark.parametrize('launch_name', ['interaction_nuc'])
def test_python_symlink_still_runs_inside_venv(tmp_path, launch_name):
    pytest.importorskip('launch')
    pytest.importorskip('launch_ros')
    path = (Path(__file__).resolve().parents[1] / 'launch'
            / f'{launch_name}.launch.py')
    spec = importlib.util.spec_from_file_location(launch_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    environment = tmp_path / 'voice-venv'
    venv.EnvBuilder(with_pip=False, symlinks=True).create(environment)
    interpreter = module.existing_file(environment / 'bin/python', 'Silero Python', True)
    prefix = subprocess.check_output(
        [str(interpreter), '-c', 'import sys; print(sys.prefix)'], text=True).strip()
    assert Path(prefix) == environment
