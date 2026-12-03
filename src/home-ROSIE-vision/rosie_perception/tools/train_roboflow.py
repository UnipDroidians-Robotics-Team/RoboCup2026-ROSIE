#!/usr/bin/env python3
"""Train local Roboflow detection data without requiring an API key."""
import argparse
from pathlib import Path

import yaml
from ultralytics import YOLO

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--model', default=str(
        Path(__file__).resolve().parents[1] / 'models' / 'yolo26l.pt'))
    parser.add_argument('--epochs', type=int, default=100)
    parser.add_argument('--batch', type=int, default=2)
    parser.add_argument('--imgsz', type=int, default=640)
    parser.add_argument('--device', default='0')
    parser.add_argument('--project', type=Path, default=Path.home() / 'Rosie/models/roboflow')
    parser.add_argument('--name', default='rosie-vision-train')
    parser.add_argument('--check', action='store_true', help='Validate paths without training')
    args = parser.parse_args()
    data_file = args.data.expanduser().resolve(strict=True)
    data = yaml.safe_load(data_file.read_text())
    root = Path(data.get('path') or data_file.parent).expanduser()
    if not root.is_absolute():
        root = data_file.parent / root
    root = root.resolve()
    for split in ('train', 'val', 'test'):
        value = data.get(split)
        if value:
            directory = (root / value).resolve()
            if not directory.is_dir():
                parser.error(f'{split}: pasta inexistente: {directory}')
            data[split] = str(directory)
    data['path'] = str(root)
    print(f'Dataset: {data_file}; classes: {data["names"]}')
    if args.check:
        return
    # Absolute paths avoid Ultralytics' global datasets_dir setting.
    args.project = args.project.expanduser().resolve()
    args.project.mkdir(parents=True, exist_ok=True)
    normalized = args.project / f'{args.name}-data.yaml'
    normalized.write_text(yaml.safe_dump(data, allow_unicode=True))
    model = YOLO(str(Path(args.model).expanduser()))
    model.train(data=str(normalized), epochs=args.epochs, batch=args.batch,
                imgsz=args.imgsz, device=args.device, workers=0,
                project=str(args.project), name=args.name)
    print(f'Pesos treinados: {model.trainer.best}')


if __name__ == '__main__':
    main()
