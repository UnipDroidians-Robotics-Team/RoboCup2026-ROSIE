"""Objetos e contagem de pessoas visíveis.

Agrupa os antigos módulos: objects, people_count.
"""
from __future__ import annotations

import math
import time
from pathlib import Path
from uuid import uuid4

import yaml
from helpers import normalize_object_name


# ---------------------------------------------------------------------------
# objects
# ---------------------------------------------------------------------------

class ObjectCatalog:
    """Explicit names/classes; instance IDs are scoped to this node run.

    The YAML uses the rulebook's words: `classes` is the official list of
    competition classes and each object has a `class`. When the list is
    present, every object must use one of them: a typo would otherwise reach
    the evidence report as a wrong class. Published topics keep the field
    name `category` for compatibility with the Interaction.
    """
    def __init__(self, path=None, *, session_id=None):
        self.session_id = session_id or uuid4().hex
        self.labels = {}
        self.classes = ()
        if path:
            document = yaml.safe_load(Path(path).expanduser().read_text()) or {}
            objects = document.get('objects', {}) if isinstance(document, dict) else None
            if objects is None and isinstance(document, dict):
                objects = {}  # "objects:" with every line commented out.
            if not isinstance(objects, dict):
                raise ValueError('Catálogo deve conter um mapa objects.')
            if 'categories' in document or any(
                    isinstance(entry, dict) and 'category' in entry for entry in objects.values()):
                # An old key would otherwise be ignored and every class silently lost.
                raise ValueError('Catálogo usa os nomes antigos: troque "categories:" por "classes:" '
                                 'e "category:" por "class:".')
            official = self._official_classes(document.get('classes'))
            self.classes = tuple(official.values())
            for label, entry in objects.items():
                if (not isinstance(label, str) or not isinstance(entry, dict)
                        or any(not isinstance(entry.get(k), str) or not entry[k].strip()
                               for k in ('name', 'class'))):
                    raise ValueError('Cada objeto do catálogo precisa de name e class não vazios.')
                key = normalize_object_name(label)
                if key in self.labels:
                    raise ValueError(f'Classe duplicada após normalização: {key}')
                object_class = entry['class'].strip()
                if official:
                    if object_class.casefold() not in official:
                        raise ValueError(f'Objeto "{label}": a classe "{object_class}" não está em classes '
                                         f'({", ".join(self.classes)}).')
                    object_class = official[object_class.casefold()]  # Official spelling.
                self.labels[key] = dict(name=entry['name'].strip(), category=object_class)

    @staticmethod
    def _official_classes(classes):
        if classes is None:
            return {}
        if (not isinstance(classes, list) or not classes
                or any(not isinstance(value, str) or not value.strip() for value in classes)):
            raise ValueError('classes deve ser uma lista de nomes de classe não vazios.')
        official = {value.strip().casefold(): value.strip() for value in classes}
        if len(official) != len(classes):
            raise ValueError('classes tem classes repetidas.')
        return official

    def attach(self, objects):
        for obj in objects:
            label = normalize_object_name(obj['class_name'])
            entry = self.labels.get(label, {})
            obj['name'] = entry.get('name', label)
            obj['category'] = entry.get('category', 'unknown')
            tid = obj.get('track_id')
            obj['object_id'] = (f'{self.session_id}:{obj["class_id"]}:{tid}'
                                if tid is not None else None)


class ObjectsMixin:
    def _observe_objects(self, stamp, received_at):
        stamp_ns = stamp.sec * 1_000_000_000 + stamp.nanosec
        observation = getattr(self, '_objects_observation', None)
        if observation is None or observation[0] != stamp_ns:
            self._objects_observation = (stamp_ns, received_at)

    def _object_frame_status(self, now=None):
        observation = getattr(self, '_objects_observation', None)
        if observation is None:
            return False, -1.0, None
        stamp_ns, received_at = observation
        now = time.monotonic() if now is None else now
        source_age = (self.get_clock().now().nanoseconds - stamp_ns) / 1e9
        elapsed = now - received_at
        if stamp_ns <= 0 or source_age < -.1 or elapsed < 0:
            return False, -1.0, stamp_ns
        age = max(0.0, source_age, elapsed)
        return age <= self.object_query_max_age, age, stamp_ns

    # --------------------------------------------------------------- objects
    def _find_object(self, query: str, min_confidence: float = 0.0):
        target = normalize_object_name(query)
        # Published objects already passed their own model's confidence limit.
        threshold = max(0.0, min_confidence)
        matches = [
            obj for obj in self.latest_objects
            if normalize_object_name(obj['class_name']) == target and obj['confidence'] >= threshold
        ]
        if not matches:
            return None, target
        with_depth = [obj for obj in matches if obj.get('distance_m') is not None]
        if with_depth:
            best = min(with_depth, key=lambda obj: obj['distance_m'])
        else:
            best = max(matches, key=lambda obj: obj['confidence'])
        return best, target

    def _find_object_result(self, request, response):
        """One observation for the FindObject action: fills its Result from the latest frame."""
        item, target = self._find_object(request.query, float(request.min_confidence))
        if item is None:
            response.found = False
            response.class_name = target
            response.confidence = 0.0
            response.distance_m = -1.0
            response.track_id = -1
            response.center_x = -1
            response.center_y = -1
            response.message = f'Objeto {target} não está visível no último frame processado.'
            return response

        response.found = True
        response.class_name = item['class_name']
        response.name = item.get('name', item['class_name'])
        response.category = item.get('category', 'unknown')
        response.object_id = item.get('object_id') or ''
        response.class_id = int(item.get('class_id', -1))
        response.confidence = float(item['confidence'])
        response.distance_m = float(item['distance_m']) if item.get('distance_m') is not None else -1.0
        response.track_id = int(item['track_id']) if item.get('track_id') is not None else -1
        response.center_x = int(item['center']['x'])
        response.center_y = int(item['center']['y'])
        response.message = 'Objeto encontrado.'
        return response


# ---------------------------------------------------------------------------
# people_count
# Visible person counts, independent of identity, depth and retained tracks.
# ---------------------------------------------------------------------------

class PeopleCount:
    def __init__(self, max_age: float = 2.0):
        self.max_age = float(max_age)
        if not math.isfinite(self.max_age) or self.max_age <= 0:
            raise ValueError('people_count_max_age deve ser positivo e finito.')
        self.observation = None

    def observe(self, persons, *, stamp_ns: int, frame_id: str, received_at: float):
        # These are current detections after model merging, never self.tracks.
        identified = sum(bool(person.get('identified')) for person in persons)
        self.observation = dict(count=len(persons), identified_count=identified,
                                unknown_count=len(persons) - identified,
                                stamp_ns=stamp_ns, frame_id=frame_id,
                                received_at=received_at)

    def snapshot(self, *, now: float, ros_now_ns: int):
        result = dict(success=False, count=-1, identified_count=-1,
                      unknown_count=-1, age_seconds=-1.0, frame_id='', stamp=None,
                      message='Nenhuma imagem processada ainda.')
        obs = self.observation
        if obs is None:
            return result
        stamp_ns = obs['stamp_ns']
        result.update(frame_id=obs['frame_id'], stamp=dict(
            sec=stamp_ns // 1_000_000_000, nanosec=stamp_ns % 1_000_000_000))
        source_age = (ros_now_ns - stamp_ns) / 1e9
        elapsed = now - obs['received_at']
        if stamp_ns <= 0 or source_age < -0.1 or elapsed < 0:
            result['message'] = 'Timestamp da imagem inválido; confira os relógios da câmera e da percepção.'
            return result
        # Includes inference time and transport latency. Wall time still expires
        # the observation when ROS simulated time is paused.
        age = max(0.0, source_age, elapsed)
        result['age_seconds'] = age
        if age > self.max_age:
            result['message'] = 'Imagem desatualizada; contagem indisponível.'
            return result
        result.update(success=True, count=obs['count'],
                      identified_count=obs['identified_count'], unknown_count=obs['unknown_count'],
                      message=f"{obs['count']} pessoa(s) detectada(s) no último frame válido.")
        return result


class PeopleCountMixin:
    def _people_count_result(self):
        return self.people_counter.snapshot(
            now=time.monotonic(), ros_now_ns=self.get_clock().now().nanoseconds)

    def _publish_people_count(self):
        import json
        from std_msgs.msg import String
        msg = String()
        msg.data = json.dumps(self._people_count_result(), ensure_ascii=False)
        self.people_count_pub.publish(msg)
