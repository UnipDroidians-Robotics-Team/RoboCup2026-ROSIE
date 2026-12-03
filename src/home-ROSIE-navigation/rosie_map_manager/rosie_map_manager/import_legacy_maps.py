import argparse
import shutil
from pathlib import Path

import yaml


def main():
    parser = argparse.ArgumentParser(
        description="Import legacy launch_rosie/maps into semantic map folders."
    )
    parser.add_argument("source_dir", type=Path)
    parser.add_argument(
        "--destination",
        type=Path,
        default=Path.home() / "rosie_maps_data",
    )
    args = parser.parse_args()

    source = args.source_dir.expanduser().resolve()
    destination = args.destination.expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)

    for yaml_path in sorted(source.glob("*.yaml")):
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        image_name = data.get("image")
        if not image_name:
            print(f"SKIP {yaml_path.name}: no image field")
            continue

        image_path = yaml_path.parent / image_name
        if not image_path.exists():
            print(f"SKIP {yaml_path.name}: image not found: {image_path}")
            continue

        name = yaml_path.stem
        target_dir = destination / name
        target_dir.mkdir(parents=True, exist_ok=True)

        data["image"] = "map" + image_path.suffix.lower()
        (target_dir / "map.yaml").write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        shutil.copy2(image_path, target_dir / data["image"])

        regions = target_dir / "regions.yaml"
        if not regions.exists():
            regions.write_text(
                yaml.safe_dump(
                    {
                        "version": 1,
                        "map_name": name,
                        "frame_id": "map",
                        "regions": {},
                        "locations": {},
                    },
                    sort_keys=False,
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )

        print(f"IMPORTED: {name} -> {target_dir}")


if __name__ == "__main__":
    main()
