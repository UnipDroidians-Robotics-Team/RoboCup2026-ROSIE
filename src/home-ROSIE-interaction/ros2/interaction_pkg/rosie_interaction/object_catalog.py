"""Explicit competition allowlist, independent of the detector's generic catalogue."""
from pathlib import Path
import yaml

CATEGORIES = {'Tableware', 'Cutlery', 'Trash Bags', 'Bags', 'Trays', 'Pourable',
              'Heavy Object', 'Tiny Object', 'Fragile Object', 'Deformable Object'}


class ObjectCatalog:
    def __init__(self, data):
        if not isinstance(data, dict) or data.get('status') not in ('provisional', 'official'):
            raise ValueError('Catalogue status must be provisional or official')
        self.status = data['status']
        self.source = data.get('source', '')
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError('Catalogue source is required')
        self.labels = {}
        rows = data.get('objects')
        if not isinstance(rows, list) or not rows:
            raise ValueError('Catalogue must contain explicit objects')
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('Invalid catalogue entry')
            name, category, labels = (row.get(k) for k in ('name', 'category', 'detector_classes'))
            if (not isinstance(name, str) or not name.strip() or category not in CATEGORIES
                    or not isinstance(labels, list) or not labels):
                raise ValueError('Each object needs a name, rulebook category and detector labels')
            for label in labels:
                if not isinstance(label, str) or not label.strip() or label.strip().casefold() in self.labels:
                    raise ValueError('Empty or duplicate detector label')
                self.labels[label.strip().casefold()] = {'name': name.strip(), 'category': category}

    @classmethod
    def load(cls, path):
        return cls(yaml.safe_load(Path(path).read_text(encoding='utf-8')))

    def lookup(self, label):
        return self.labels.get(label.strip().casefold()) if isinstance(label, str) else None


def overlap(a, b):
    """IoU of already validated Vision boxes; missing boxes do not establish identity."""
    if not a or not b:
        return 0
    intersection = max(0, min(a['x2'], b['x2']) - max(a['x1'], b['x1'])) * max(
        0, min(a['y2'], b['y2']) - max(a['y1'], b['y1']))
    union = ((a['x2'] - a['x1']) * (a['y2'] - a['y1'])
             + (b['x2'] - b['x1']) * (b['y2'] - b['y1']) - intersection)
    return intersection / union if union > 0 else 0


class CatalogObjects:
    """Filter a fresh scene. Ambiguous overlapping detections wait for a clean frame.

    Never merge separate instances by class. Never invent an ID to join evidence.
    """
    def __init__(self, objects, catalog):
        self.objects, self.catalog = objects, catalog

    @property
    def frame_number(self):
        return self.objects.frame_number

    def current_objects(self):
        frame = self.objects.current_objects()
        if frame is None:
            return None
        allowed = [o for o in frame if self.catalog.lookup(o.get('class_name'))
                   and o.get('confidence', 0) >= .5]
        ids, tracks = set(), set()
        for index, obj in enumerate(allowed):
            identifier, track = obj['object_id'], obj.get('track_id', 0)
            if identifier in ids or (track and track in tracks):
                return None
            ids.add(identifier)
            if track:
                tracks.add(track)
            # Overlap can mean duplicates OR occlusion: neither warrants two claims.
            if any(overlap(obj.get('bbox'), other.get('bbox')) >= .8 for other in allowed[:index]):
                return None
        return allowed
