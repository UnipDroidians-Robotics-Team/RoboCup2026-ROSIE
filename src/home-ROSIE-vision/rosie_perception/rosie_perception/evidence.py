"""Frame-consistent evidence and bounded background recording of detections."""
from copy import deepcopy
import json
import math
from pathlib import Path
import queue
import re
import threading
import time
import unicodedata
from uuid import uuid4

import cv2


# Limits of Interaction's SubmitEvidence receiver for the per-detection arrays.
MAX_DETECTIONS = 30
MAX_TEXT = 100
# Interaction links a person image to its trial only with this label prefix.
PERSONAL_LABEL = 'Personal Recognition'


def package_data_dir():
    # resolve() reaches the source module with colcon --symlink-install.
    source = Path(__file__).resolve().parents[1]
    if (source / 'package.xml').is_file():
        return source / 'data'
    from ament_index_python.packages import get_package_share_directory
    return Path(get_package_share_directory('rosie_perception')) / 'data'


def evidence_label(item):
    if item.get('class_name') == 'person':
        tid = item.get('track_id')
        return item.get('name') if item.get('identified') else f'person-{tid if tid is not None else "unknown"}'
    return item.get('name') or item['class_name']


def _ascii(text):
    return unicodedata.normalize('NFKD', str(text)).encode('ascii', 'ignore').decode()


def safe_label(label):
    return re.sub(r'[^a-z0-9-]+', '-', _ascii(label).lower()).strip('-')[:80] or 'unknown'


def object_category(item):
    """Official competition class from the object catalog; blank when not catalogued.

    The referee scores the object class apart from its name and penalizes a
    wrong one, so neither the detector class nor the catalog's "unknown"
    placeholder is ever reported as a class.
    """
    category = item.get('category')
    category = category.strip() if isinstance(category, str) else ''
    return '' if category == 'unknown' else category


def object_text(item):
    """Text drawn on an object crop: `name (class)`, in the font's ASCII."""
    category = object_category(item)
    return _ascii(f'{evidence_label(item)} ({category})' if category else evidence_label(item))


def detection_fields(item, index=0):
    """(name, class, id) sent with one detection. The ID is never blank.

    People use the track ID: it is distinct per person in a frame, while an
    unknown person has no identity ID. Objects use the session object_id that
    FindObject also returns. `index` only names a detection without a track.
    The class of a person is `person`; the class of an object is its official
    competition class (see object_category), not the detector class.
    """
    tid = item.get('track_id')
    if item.get('class_name') == 'person':
        name = item.get('name') if item.get('identified') and item.get('name') else ''
        class_name, identifier = 'person', None
    else:
        name = item.get('name') or item['class_name']
        class_name, identifier = object_category(item), item.get('object_id')
    if not identifier:
        identifier = str(tid) if tid is not None and tid >= 0 else f'untracked-{index + 1}'
    return tuple(str(value)[:MAX_TEXT] for value in (name, class_name, identifier))


def annotate(frame, detections, labels=None):
    result = frame.copy()
    for index, item in enumerate(detections):
        box = item['bbox']
        x1, y1, x2, y2 = (int(box[k]) for k in ('x1', 'y1', 'x2', 'y2'))
        text = str(labels[index] if labels is not None else evidence_label(item))
        cv2.rectangle(result, (x1, y1), (x2-1, y2-1), (0, 220, 255), 2)
        cv2.putText(result, text, (max(0, x1), max(14, y1-4)),
                    cv2.FONT_HERSHEY_SIMPLEX, .5, (0, 220, 255), 1, cv2.LINE_AA)
    return result


class EvidenceRecorder:
    """One log_N per process run. Never overwrites a previous session/file."""
    def __init__(self, root, *, interval=1., queue_size=64, on_error=None, on_saved=None):
        if not math.isfinite(interval) or interval < 0 or queue_size < 1:
            raise ValueError('Intervalo de log deve ser >= 0 e fila deve ser positiva.')
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        number = max((int(p.name[4:]) for p in root.iterdir()
                      if re.fullmatch(r'log_\d+', p.name)), default=0) + 1
        while True:
            self.directory = root / f'log_{number}'
            try:
                self.directory.mkdir()
                break
            except FileExistsError:
                number += 1
        for kind in ('people', 'objects'):
            (self.directory / kind).mkdir()
        # The interval argument is kept for existing installed callers only.
        # People are recorded on face confirmation; objects only on request.
        self.person_frame = None
        self.person_events = set()
        self.counts = {}
        self.queue = queue.Queue(maxsize=queue_size)
        self.on_error = on_error or (lambda message: None)
        self.on_saved = on_saved
        self.closed = False
        self.worker = threading.Thread(target=self._run, name='visual-evidence', daemon=True)
        self.worker.start()

    def _record(self, metadata, frame, *, kind, label, fields, **extra):
        height, width = frame.shape[:2]
        names, classes, ids = (list(column) for column in zip(*fields))
        return dict(schema_version=3, frame_id=metadata['frame_id'], stamp=dict(metadata['stamp']),
                    evidence_id=uuid4().hex, width=width, height=height,
                    # Envelope of the SubmitEvidence request, one array entry per box.
                    kind=kind, label=label, names=names, classes=classes, ids=ids, **extra)

    def _put(self, task):
        try:
            self.queue.put_nowait(task)
            return True
        except queue.Full:
            self.on_error('Fila de evidências cheia; imagem descartada sem bloquear a percepção.')
            return False

    def _crop(self, frame, metadata, item, *, folder, kind, label=None, text=None):
        """Queue the box of one detection. `label=None` sends the file name.

        `text` is drawn above the crop; by default it is the file name label.
        """
        height, width = frame.shape[:2]
        box = item['bbox']
        x1, y1 = max(0, int(box['x1'])), max(0, int(box['y1']))
        x2, y2 = min(width, int(box['x2'])), min(height, int(box['y2']))
        if x2 <= x1 or y2 <= y1:
            return False
        record = self._record(metadata, frame, kind=kind, label=label, fields=[detection_fields(item)],
                              detection=deepcopy(item), crop_bbox=dict(x1=x1, y1=y1, x2=x2, y2=y2))
        return self._put((folder, safe_label(evidence_label(item)), frame[y1:y2, x1:x2].copy(), record, None, text))

    def observe(self, frame, metadata, *, now):
        """Automatic recording: only people, once per fresh face confirmation."""
        if self.closed:
            return
        stamp = (metadata['frame_id'], metadata['stamp']['sec'], metadata['stamp']['nanosec'])
        if stamp != self.person_frame:
            self.person_frame = stamp
            self.person_events.clear()
        for item in metadata['persons']:
            person_event = (item.get('track_id'), item.get('person_id'))
            if (not item.get('identified') or not item.get('name')
                    or item.get('identity_state') != 'confirmed'
                    or person_event in self.person_events):
                continue
            if self._crop(frame, metadata, item, folder='people', kind='person',
                          label=f'{PERSONAL_LABEL}: {item["name"]}'[:300]):
                self.person_events.add(person_event)

    def record_objects(self, frame, metadata, items):
        """Crops of the objects a request was answered with. Never automatic."""
        if self.closed:
            return 0
        return sum(self._crop(frame, metadata, item, folder='objects', kind='object', text=object_text(item))
                   for item in items)

    def record_crowd(self, frame, metadata):
        """Whole frame with one labelled box and a distinct ID per person."""
        persons = metadata['persons']
        if self.closed or not 0 < len(persons) <= MAX_DETECTIONS:
            return False
        fields, used = [], set()
        for index, item in enumerate(persons):
            name, class_name, identifier = detection_fields(item, index)
            if identifier in used:  # Repeated IDs cannot prove a head count.
                identifier = f'{identifier}-{index + 1}'
            used.add(identifier)
            fields.append((name, class_name, identifier))
        # The drawn text carries the same name/ID as the arrays sent with it.
        texts = [f'{name or "person"} #{identifier}' for name, _, identifier in fields]
        record = self._record(metadata, frame, kind='person', label=f'{PERSONAL_LABEL}: crowd',
                              fields=fields, detections=deepcopy(persons))
        boxes = [dict(bbox=dict(item['bbox'])) for item in persons]
        return self._put(('people', 'personal-recognition-crowd', frame.copy(), record, (boxes, texts), None))

    def _run(self):
        while True:
            task = self.queue.get()
            try:
                if task is None:
                    return
                kind, label, image, record, overlay, text = task
                if overlay is not None:
                    image = annotate(image, *overlay)
                else:
                    # Extra label band preserves the complete original crop.
                    crop, text = image, text or label
                    label_width = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, .45, 1)[0][0] + 4
                    image = cv2.copyMakeBorder(crop, 24, 0, 0, max(0, label_width-crop.shape[1]), cv2.BORDER_CONSTANT)
                    cv2.rectangle(image, (0, 24), (crop.shape[1]-1, image.shape[0]-1), (0, 220, 255), 2)
                    cv2.putText(image, text, (2, 17), cv2.FONT_HERSHEY_SIMPLEX, .45,
                                (0, 220, 255), 1, cv2.LINE_AA)
                ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 90])
                if not ok:
                    raise ValueError('Falha ao codificar JPEG.')
                key = (kind, label)
                number = self.counts.get(key, 0) + 1
                target = self.directory / kind / f'{label}-{number:02d}.jpg'
                self.counts[key] = number
                if record['label'] is None:
                    record['label'] = target.stem
                # Exclusive creation protects against accidental reuse.
                with target.open('xb') as stream:
                    stream.write(encoded.tobytes())
                target.with_suffix('.json').write_text(json.dumps(record, ensure_ascii=False, indent=2))
                if self.on_saved is not None:
                    try:
                        self.on_saved(target, record)
                    except Exception as exc:
                        self.on_error(f'Imagem salva, mas não enfileirada para envio: {target}: {exc}')
            except Exception as exc:
                self.on_error(f'Falha ao salvar evidência: {exc}')
            finally:
                self.queue.task_done()

    def close(self):
        if not self.closed:
            self.closed = True
            self.queue.put(None)
            self.worker.join()


class EvidenceBuffer:
    """Latest frame and metadata stored together, never joined across topics."""
    def __init__(self):
        self.latest = None

    def observe(self, frame, header, metadata, *, now):
        self.latest = (frame.copy(), deepcopy(header), deepcopy(metadata), now)

    def snapshot(self, *, now, ros_now_ns, max_age):
        if self.latest is None:
            return None
        frame, header, metadata, received = self.latest
        stamp = header.stamp.sec * 1_000_000_000 + header.stamp.nanosec
        age = (ros_now_ns-stamp) / 1e9
        if stamp <= 0 or age < -.1 or now < received or max(age, now-received) > max_age:
            return None
        return frame, header, metadata


class RequestedEvidenceMixin:
    """Evidence produced because a service or action answered a request.

    Images always come from the very observation the answer used, so a count
    and its picture can never describe two different frames.
    """
    def _evidence_snapshot(self, stamp_ns):
        recorder = getattr(self, 'evidence_recorder', None)
        buffer = getattr(self, 'evidence_buffer', None)
        if recorder is None or buffer is None or stamp_ns is None:
            return None
        snapshot = buffer.snapshot(now=time.monotonic(), ros_now_ns=self.get_clock().now().nanoseconds,
                                   max_age=self.evidence_max_age)
        if snapshot is None:
            return None
        frame, header, metadata = snapshot
        if header.stamp.sec * 1_000_000_000 + header.stamp.nanosec != stamp_ns:
            return None
        return frame, metadata

    def _evidence_skipped(self, reason):
        self.get_logger().warning(f'Evidência não gerada: {reason}', throttle_duration_sec=5.)

    def _record_crowd_evidence(self, result):
        """After a successful CountPeople: the counted frame, fully annotated."""
        if getattr(self, 'evidence_recorder', None) is None or not result.get('success') or result['count'] < 1:
            return False
        try:
            stamp = result.get('stamp') or {}
            snapshot = self._evidence_snapshot(stamp['sec'] * 1_000_000_000 + stamp['nanosec'] if stamp else None)
            if snapshot is None:
                self._evidence_skipped('o frame contado não está mais disponível.')
                return False
            frame, metadata = snapshot
            if len(metadata['persons']) != result['count'] or result['count'] > MAX_DETECTIONS:
                self._evidence_skipped(f'{result["count"]} pessoa(s) não cabem em uma evidência consistente.')
                return False
            return self.evidence_recorder.record_crowd(frame, metadata)
        except Exception as exc:  # Evidence must never break the count answer.
            self._evidence_skipped(str(exc))
            return False

    def _record_object_evidence(self, items, stamp_ns):
        """After FindObject/CountObject: crops of exactly the reported objects."""
        if getattr(self, 'evidence_recorder', None) is None or not items:
            return 0
        try:
            snapshot = self._evidence_snapshot(stamp_ns)
            if snapshot is None:
                self._evidence_skipped('o frame consultado não está mais disponível.')
                return 0
            frame, metadata = snapshot
            return self.evidence_recorder.record_objects(frame, metadata, items)
        except Exception as exc:
            self._evidence_skipped(str(exc))
            return 0
