#!/usr/bin/env python3
"""Move existing official reports to Desktop; archive legacy/diagnostic PDFs.

Run with Interaction stopped. Without --apply this only prints the move plan.
The database, evidence photos and PDF contents are never modified.
"""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ros2/interaction_pkg"))
from rosie_interaction.report_paths import official_reports_directory


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def migration_plan(source, destination):
    source, destination = source.resolve(), destination.resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"Recording directory not found: {source}")
    old_official = source / "official"
    if destination == source or source in destination.parents:
        raise ValueError("The visible destination must be outside the recording directory.")
    if destination in source.parents:
        raise ValueError("The recording directory must not be inside the visible destination.")
    plan = []
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(source)
        if any(part.is_symlink() for part in [path, *path.parents] if part != source):
            raise ValueError(f"Refusing to move a symbolic link: {path}")
        if "official" == relative.parts[0]:
            if path.suffix.lower() == ".pdf" or path.name == "manifest.json":
                plan.append((path, destination / path.relative_to(old_official)))
        elif relative.parts[0] not in ("archive", "evidence") and path.suffix.lower() == ".pdf":
            plan.append((path, source / "archive" / "non_official" / relative))
    # Validate every collision before moving the first file. Never overwrite
    # a different report with the same name.
    for original, target in plan:
        if target.is_symlink() or any(parent.is_symlink() for parent in target.parents):
            raise ValueError(f"Refusing a symbolic-link destination: {target}")
        if target.exists() and (not target.is_file() or digest(original) != digest(target)):
            raise FileExistsError(f"Different file already exists: {target}")
    return plan


def apply_plan(plan):
    for original, target in plan:
        expected = digest(original)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            fd, temporary = tempfile.mkstemp(prefix=".report-move-", dir=target.parent)
            os.close(fd)
            try:
                shutil.copy2(original, temporary)
                if digest(Path(temporary)) != expected:
                    raise OSError(f"Copy verification failed: {original}")
                # Atomic, refuses overwriting a file created after preflight.
                os.link(temporary, target)
            finally:
                Path(temporary).unlink(missing_ok=True)
        if digest(original) != expected or digest(target) != expected:
            raise OSError(f"File changed during migration: {original}")
        original.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(os.environ.get(
        "ROSIE_REPORT_DIR", Path.home() / ".local/share/rosie_interaction/reports")))
    parser.add_argument("--destination", type=Path, default=official_reports_directory())
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    plan = migration_plan(args.source.expanduser(), args.destination.expanduser())
    for original, target in plan:
        print(f"{original} -> {target}")
    print(f"{len(plan)} files; {'moving' if args.apply else 'preview only (--apply to move)'}.")
    if args.apply:
        apply_plan(plan)
        print("Migration complete. Official PDFs:", args.destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
