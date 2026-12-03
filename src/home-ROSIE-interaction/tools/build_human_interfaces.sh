#!/usr/bin/env bash
# Build message bindings only. Does not start nodes or modify teammates' sources.
set -eo pipefail

interaction_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
rosie_workspace="$(cd -- "$interaction_root/../.." && pwd)"
interface_zip="${1:-$HOME/rosie_manipulation_interfaces.zip}"
interface_sources="$rosie_workspace/build/human_contract_sources"
vision_interfaces="$rosie_workspace/src/home-ROSIE-vision/rosie_vision_interfaces"

python3 - "$interface_zip" "$interface_sources" <<'PY'
import pathlib
import shutil
import sys
import zipfile

archive, destination = sys.argv[1:]
destination = pathlib.Path(destination)
package = 'rosie_manipulation_interfaces'
with zipfile.ZipFile(archive) as source:
    names = source.namelist()
    required = ['CMakeLists.txt', 'package.xml', 'action/DropObject.action',
                'action/ManipulationTask.action']
    if any(package + '/' + name not in names for name in required):
        raise SystemExit('ZIP does not contain the revised ManipulationTask/DropObject package')
    root = destination / package
    if root.exists():
        shutil.rmtree(root)  # Only this generated staging copy, never the source repository.
    for entry in source.infolist():
        path = pathlib.PurePosixPath(entry.filename)
        if (path.is_absolute() or '..' in path.parts or not path.parts
                or path.parts[0] != package or entry.is_dir()):
            continue
        if len(path.parts) > 1 and path.parts[1] in ('.git', 'build', 'install', 'log'):
            continue
        target = destination.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read(entry))
PY

source /opt/ros/humble/setup.bash
cd -- "$rosie_workspace"
CMAKE_BUILD_PARALLEL_LEVEL=2 MAKEFLAGS=-j2 colcon --log-base log/human_contract_bindings build \
    --base-paths "$vision_interfaces" "$interface_sources/rosie_manipulation_interfaces" \
    --build-base build/human_contract_bindings --install-base install \
    --packages-select rosie_vision_interfaces rosie_manipulation_interfaces \
    --executor sequential --parallel-workers 1 --cmake-args -DCMAKE_BUILD_TYPE=Release

echo 'Interface bindings installed. Run: source ~/ROSIE/install/setup.bash'
