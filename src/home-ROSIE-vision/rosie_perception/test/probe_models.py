"""Run both real local models on supplied images, without ROS or camera access."""
import argparse
import json
from pathlib import Path
import sys
import time

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rosie_perception'))
from detection import DetectionPipeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images', nargs='+', type=Path)
    parser.add_argument('--device', default='cpu')
    parser.add_argument('--model', default='yolo26l.pt')
    parser.add_argument('--custom-model', default='best.pt')
    parser.add_argument('--frames', type=int, default=3)
    parser.add_argument('--expect', nargs='*', default=[])
    args = parser.parse_args()
    if args.frames < 1:
        parser.error('--frames deve ser positivo')
    pipeline = DetectionPipeline(
        args.model, args.custom_model,
        Path(__file__).resolve().parents[1] / 'config/botsort_rosie.yaml',
        device=args.device, half=args.device != 'cpu')
    observed = set()
    for path in args.images:
        frame = cv2.imread(str(path))
        if frame is None:
            raise ValueError(f'Imagem não pôde ser lida: {path}')
        for index in range(args.frames):
            start = time.perf_counter()
            detections = pipeline.detect(frame)
            elapsed = time.perf_counter() - start
            observed.update(d['class_name'] for d in detections)
            print(json.dumps(dict(image=str(path), frame=index, seconds=round(elapsed, 4),
                                  detections=detections), ensure_ascii=False), flush=True)
    missing = set(args.expect) - observed
    if missing:
        raise AssertionError(f'Classes esperadas ausentes: {sorted(missing)}')


if __name__ == '__main__':
    main()
