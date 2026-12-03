"""Identidade facial: backend de rosto, reconhecimento, continuidade, registro e cadastro.

Agrupa os antigos módulos: face_backend, recognition, continuity, registry, registration, identity.
"""
from __future__ import annotations

import numpy as np
import cv2
import time
import math
import json
import os
from typing import Optional, List
from helpers import unit, slug, topk_similarity
from collections import deque
from person import FaceTargetMixin


# ---------------------------------------------------------------------------
# face_backend
# ---------------------------------------------------------------------------

class LazyFaceEmbedder:
    """InsightFace loaded only when face evidence is actually needed."""

    def __init__(self, logger, enabled: bool, model_name: str, min_size=24, detection_threshold=0.70,
                 min_sharpness=30.0, cpu_threads=2):
        self.logger = logger
        self.enabled = enabled
        self.model_name = model_name
        self.min_size = min_size
        self.detection_threshold = detection_threshold
        self.min_sharpness = min_sharpness
        self.cpu_threads = max(1, int(cpu_threads))
        self.app = None
        self.failed = False
        self.retry_at = 0.0
        self.last_face_box = None

    def ensure(self) -> bool:
        if not self.enabled:
            return False
        if self.failed:
            if time.monotonic() < self.retry_at:
                return False
            self.failed = False
            self.app = None
        if self.app is not None:
            return True
        try:
            import onnxruntime
            from insightface.app import FaceAnalysis

            gpu = 'CUDAExecutionProvider' in onnxruntime.get_available_providers()
            providers = ['CUDAExecutionProvider', 'CPUExecutionProvider'] if gpu else ['CPUExecutionProvider']
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = self.cpu_threads
            options.add_session_config_entry('session.intra_op.allow_spinning', '0')
            options.add_session_config_entry('session.inter_op.allow_spinning', '0')
            self.app = FaceAnalysis(
                name=self.model_name,
                allowed_modules=['detection', 'recognition'],
                providers=providers,
                sess_options=options,
            )
            self.app.prepare(ctx_id=0 if gpu else -1, det_size=(320, 320))
            self.logger.info(
                f'Face ReID carregado sob demanda: insightface/{self.model_name} '
                f'({"GPU" if gpu else "CPU"}, threads={self.cpu_threads})'
            )
            return True
        except Exception as exc:
            self.failed = True
            self.app = None
            self.retry_at = time.monotonic() + 30.0
            self.logger.error(f'Reconhecimento facial indisponível; identidade de pessoas ficará desativada: {exc}')
            return False

    def detect_best(self, image: np.ndarray, on_recognition=None, *,
                    excluded_regions=(), min_size=None) -> Optional[np.ndarray]:
        self.last_face_box = None
        if not self.ensure() or image is None or image.size == 0:
            return None
        try:
            # Detect first; only execute the embedding network on one quality-approved face.
            boxes, landmarks = self.app.det_model.detect(image, max_num=0, metric='default')
            if boxes is None or landmarks is None:
                return None
            # A neighbouring face may occur near the edge of the body crop.
            # Keep only a face centered on this person, outside every other
            # person's head region. Never choose the largest of ambiguous faces.
            candidates = []
            for index, candidate in enumerate(boxes):
                cx, cy = (candidate[0]+candidate[2])/2, (candidate[1]+candidate[3])/2
                if not (0.20 * image.shape[1] < cx < 0.80 * image.shape[1]
                        and cy < 0.75 * image.shape[0]):
                    continue
                if any(a <= cx <= c and b <= cy <= d for a, b, c, d in excluded_regions):
                    continue
                candidates.append(index)
            if len(candidates) != 1:
                return None
            index = candidates[0]
            box = boxes[index]
            if not np.isfinite(box).all():
                return None
            x1, y1, x2, y2 = box[:4].astype(int)
            size = min(x2-x1, y2-y1)
            # Small faces need stronger detector confidence. Enrollment retains
            # a larger minimum; existing embedding space/identity threshold stays unchanged.
            threshold = max(self.detection_threshold, 0.75) if size < 40 else self.detection_threshold
            if box[4] < threshold or size < max(self.min_size, min_size or 0):
                return None
            if x1 < 0 or y1 < 0 or x2 > image.shape[1] or y2 > image.shape[0]:
                return None
            face_image = image[y1:y2, x1:x2]
            if face_image.size == 0 or cv2.Laplacian(cv2.cvtColor(face_image, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var() < self.min_sharpness:
                return None
            points = landmarks[index]
            if not np.isfinite(points).all() or points[1, 0] <= points[0, 0]:
                return None
            # Also expose geometry when only locating an already-known person.
            # This does not run the embedding network or consume identity attempts.
            self.last_face_box = (int(x1), int(y1), int(x2), int(y2))
            if on_recognition is not None and not on_recognition():
                return None
            from insightface.app.common import Face
            face = Face(bbox=box[:4], kps=points, det_score=box[4])
            self.app.models['recognition'].get(image, face)
            return unit(face.normed_embedding)
        except Exception as exc:
            self.logger.warning(f'Falha na extração facial: {exc}', throttle_duration_sec=10.0)
            return None


# ---------------------------------------------------------------------------
# recognition
# Synchronous facial comparison cycle; detection without a valid face costs nothing.
# ---------------------------------------------------------------------------

class RecognitionCycle:
    LIMIT = 2

    def __init__(self):
        self.generation = 0
        self.reset()

    def reset(self):
        self.generation += 1
        self.status = 'active'
        self.attempts = 0
        self.candidate = None
        self.hits = 0
        self.closed_frame = -1
        self.last_execution_time = None
        self.inflight = False
        self.has_evidence = False

    def begin_execution(self):
        if self.status != 'active' or self.inflight or self.attempts >= self.LIMIT:
            return False
        self.last_execution_time = time.monotonic()
        self.attempts += 1
        self.inflight = True
        self.has_evidence = False
        return True

    def evidence(self, candidate, generation=None):
        if generation is not None and generation != self.generation:
            return False
        if self.status != 'active' or not self.inflight or self.has_evidence:
            return False
        self.has_evidence = True
        self.hits = self.hits + 1 if candidate is not None and candidate == self.candidate else int(candidate is not None)
        self.candidate = candidate
        return True

    def confirm(self):
        self.candidate = None
        self.hits = 0
        self.status = 'confirmed'
        self.inflight = False

    def finish_execution(self, frame):
        if self.inflight:
            self.last_execution_time = time.monotonic()
        self.inflight = False
        if self.status == 'active' and self.attempts == self.LIMIT:
            self.status = 'exhausted'
            self.closed_frame = frame

    def expire_idle(self, timeout_seconds, now=None):
        """Authorize a fresh partial cycle after inactivity; never interrupt inference."""
        if (self.status != 'active' or not self.attempts or self.inflight or
                self.last_execution_time is None):
            return False
        now = time.monotonic() if now is None else now
        if now - self.last_execution_time < timeout_seconds:
            return False
        self.reset()
        return True


# ---------------------------------------------------------------------------
# continuity
# Conservative geometry gates. Never discovers or transfers a facial identity.
# ---------------------------------------------------------------------------

class DepthContinuity:
    """Reject a depth spike without revoking a continuously observed body ID.

    Only fresh measured depths are returned. A sustained change needs three
    consistent samples; missing depth breaks that sequence, never fills it.
    """
    def __init__(self):
        self.depth = None
        self.pending = None
        self.hits = 0
        self.last_time = None

    def observe(self, depth, now):
        if self.last_time is not None and not 0 <= now - self.last_time <= 1.0:
            self.pending, self.hits = None, 0
        self.last_time = now
        if (type(depth) not in (int, float) or not math.isfinite(depth) or depth <= 0):
            self.pending, self.hits = None, 0
            return None, 'missing_depth'
        if self.depth is None or abs(depth - self.depth) < .6:
            self.depth = depth
            self.pending, self.hits = None, 0
            return depth, 'valid'
        if self.pending is None or abs(depth - self.pending) > .2:
            self.pending, self.hits = depth, 1
        else:
            self.hits += 1
        if self.hits < 3:
            return None, 'depth_jump'
        self.depth = depth
        self.pending, self.hits = None, 0
        return depth, 'valid'


def overlapping(a, b):
    intersection = max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))
    area = min((a[2]-a[0])*(a[3]-a[1]), (b[2]-b[0])*(b[3]-b[1]))
    return area > 0 and intersection / area > 0.15


def valid_warp(warp):
    """A finite 2x3 camera-motion affine, or None."""
    if warp is None:
        return None
    warp = np.asarray(warp, dtype=np.float64)
    return warp if warp.shape == (2, 3) and np.isfinite(warp).all() else None


def continuity_safe(previous, current, velocity, old_depth, depth, frame_gap=1, warp=None):
    position_ok, depth_ok, velocity = continuity_check(
        previous, current, velocity, old_depth, depth, frame_gap, warp)
    return position_ok and depth_ok, velocity


def continuity_check(previous, current, velocity, old_depth, depth, frame_gap=1, warp=None):
    """(position_ok, depth_ok, velocity) for one track between observations."""
    if previous is None:
        return True, True, (0.0, 0.0)
    px, py = (previous[0]+previous[2])/2, (previous[1]+previous[3])/2
    if warp is not None:
        # Robot/camera rotation moves every body in the image. Express the
        # previous centre in the current image, so only the person's own motion
        # is compared (and kept as velocity).
        px, py = (warp[0, 0]*px + warp[0, 1]*py + warp[0, 2],
                  warp[1, 0]*px + warp[1, 1]*py + warp[1, 2])
    cx, cy = (current[0]+current[2])/2, (current[1]+current[3])/2
    # A sideways/backwards turn narrows the detector box; do not tighten the
    # movement tolerance merely because the shoulders became less visible.
    scale = max(1, previous[2]-previous[0], (previous[3]-previous[1]) * 0.35)
    steps = max(1, frame_gap)
    error = math.hypot(cx-px-velocity[0]*steps, cy-py-velocity[1]*steps) / scale
    depth_ok = old_depth is None or depth is None or abs(depth-old_depth) < 0.6
    return error < 0.6, depth_ok, ((cx-px)/steps*0.5+velocity[0]*0.5, (cy-py)/steps*0.5+velocity[1]*0.5)


def head_region(box, inset=0.0):
    """Conservative head ownership region inside a tracked body."""
    x1, y1, x2, y2 = box
    # Extended arms can make a foreground person's body box much wider than
    # their head. Bound the head width by height so a distant neighbour at
    # shoulder level does not invalidate identity on every frame.
    cx = (x1+x2) * 0.5
    half_width = min(0.30 * (x2-x1), 0.20 * (y2-y1))
    height = 0.42*(y2-y1)
    return (cx-half_width+2*half_width*inset, y1+height*inset,
            cx+half_width-2*half_width*inset, y1+height*(1-inset))


def face_regions_overlap(a, b):
    # A one-pixel contact from box jitter is not an occlusion. The same 15%
    # minimum-area overlap gate is applied to heads instead of whole bodies.
    return overlapping(head_region(a), head_region(b))


def paths_overlap(previous_a, current_a, previous_b, current_b):
    """Whether linearly interpolated boxes overlap at the same instant.

    This is only an ambiguity gate, never an identity assignment. Comparing
    simultaneous positions avoids confusing common camera motion with crossing.
    """
    start, end = 0.0, 1.0
    for edge, opposite in ((0, 2), (1, 3)):
        for a0, a1, b0, b1 in ((previous_a, current_a, previous_b, current_b),
                              (previous_b, current_b, previous_a, current_a)):
            before = b0[opposite] - a0[edge]
            after = b1[opposite] - a1[edge]
            change = after - before
            if change == 0:
                if before <= 0:
                    return False
            elif change > 0:
                start = max(start, -before / change)
            else:
                end = min(end, -before / change)
            if start >= end:
                return False
    return True


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------

class RegistryMixin:
    # ---------------------------------------------------------------- registry
    def _next_person_id(self) -> int:
        return max(self.people.keys(), default=0) + 1

    def _load_people(self):
        self.people = {}
        next_id = 1

        # Directory format: people/<slug>/{info.json,embeddings.npz}
        for directory in sorted(self.people_dir.iterdir()):
            if not directory.is_dir():
                continue
            emb_path = directory / 'embeddings.npz'
            if not emb_path.exists():
                continue
            info = {}
            try:
                info_path = directory / 'info.json'
                if info_path.exists():
                    info = json.loads(info_path.read_text(encoding='utf-8'))
                with np.load(emb_path, allow_pickle=False) as data:
                    face = self._npz_first(data, ('face', 'face_samples', 'face_embedding'))
                    if 'person_id' in data.files:
                        info['person_id'] = int(data['person_id'])
                    if 'name' in data.files:
                        info['name'] = str(data['name'])
                        info['nome'] = str(data['name'])
                person_id = int(info.get('person_id', next_id))
                if person_id in self.people:
                    raise ValueError('person_id duplicado')
                next_id = max(next_id, person_id + 1)
                self.people[person_id] = {
                    'id': person_id,
                    'name': str(info.get('nome', info.get('name', directory.name.replace('_', ' ')))),
                    'slug': directory.name,
                    'path': directory,
                    'face': self._normalize_matrix(face),
                }
            except Exception as exc:
                self.get_logger().warning(f'Ignorando cadastro inválido {directory}: {exc}')

        # Old rosie_vision flat .npz format is also accepted.
        for npz_path in sorted(self.people_dir.glob('*.npz')):
            try:
                with np.load(npz_path, allow_pickle=False) as data:
                    if 'person_id' not in data.files or 'name' not in data.files:
                        continue
                    person_id = int(data['person_id'])
                    if person_id in self.people:
                        continue
                    name = str(data['name'])
                    face = self._npz_first(data, ('face_samples', 'face', 'face_embedding'))
                next_id = max(next_id, person_id + 1)
                self.people[person_id] = {
                    'id': person_id,
                    'name': name,
                    'slug': slug(name),
                    'path': npz_path,
                    'face': self._normalize_matrix(face),
                }
            except Exception as exc:
                self.get_logger().warning(f'Ignorando cadastro legado {npz_path}: {exc}')

    @staticmethod
    def _npz_first(data, names):
        for name in names:
            if name in data.files:
                return np.asarray(data[name], dtype=np.float32)
        return np.empty((0, 0), dtype=np.float32)

    @staticmethod
    def _normalize_matrix(values: np.ndarray) -> np.ndarray:
        arr = np.asarray(values, dtype=np.float32)
        if arr.size == 0:
            return np.empty((0, 0), dtype=np.float32)
        if arr.ndim == 1:
            arr = arr[None, :]
        output = []
        for row in arr:
            value = unit(row)
            if value is not None:
                output.append(value)
        return np.stack(output).astype(np.float32) if output else np.empty((0, 0), dtype=np.float32)

    def _person_by_name(self, name: str) -> Optional[dict]:
        folded = name.casefold()
        for person in self.people.values():
            if person['name'].casefold() == folded:
                return person
        return None

    def _save_person(self, name: str, face_samples: List[np.ndarray], defer=False) -> dict:
        existing = self._person_by_name(name)
        if existing is None:
            person_id = self._next_person_id()
            key = slug(name)
            directory = self.people_dir / key
        else:
            person_id = existing['id']
            key = existing['slug']
            directory = self.people_dir / key

        if existing is None and directory.exists():
            raise ValueError('Colisão de nome de diretório; escolha outro nome')
        face_new = self._normalize_matrix(np.stack(face_samples)) if face_samples else np.empty((0, 0), np.float32)

        if not face_new.size:
            raise ValueError('Cadastro sem rosto válido')
        reference = face_new[0]
        if np.any(face_new @ reference < self.face_threshold):
            raise ValueError('Amostras faciais conflitantes')
        if existing is not None and existing['face'].size:
            if existing['face'].shape[1] != face_new.shape[1] or np.any(
                    np.max(face_new @ existing['face'].T, axis=1) < self.face_threshold):
                raise ValueError('Rosto incompatível com o nome existente')
        for other in self.people.values():
            if other is existing or not other['face'].size:
                continue
            if other['face'].shape[1] == face_new.shape[1] and float(np.max(other['face'] @ face_new.T)) >= self.face_threshold:
                raise ValueError('Rosto já cadastrado com outro nome')
        if existing is not None and existing['face'].size:
            face_new = np.concatenate([existing['face'], face_new], axis=0)[-60:]
        person = {'id': person_id, 'name': name, 'slug': key, 'path': directory, 'face': face_new}
        if defer:
            future = self.disk_worker.submit(self._persist_profile, directory, face_new, person_id, name, self.face.model_name)
            return person, future
        self._persist_profile(directory, face_new, person_id, name, self.face.model_name)
        self.people[person_id] = person
        return person

    @staticmethod
    def _persist_profile(directory, face_new, person_id, name, model_name):
        directory.mkdir(parents=True, exist_ok=True)
        # Face-only profile: no body/clothing embedding is stored.
        np.savez_compressed(directory / 'embeddings.pending.npz', face=face_new, person_id=person_id, name=name)
        os.replace(directory / 'embeddings.pending.npz', directory / 'embeddings.npz')
        (directory / 'info.pending.json').write_text(
            json.dumps({
                'person_id': person_id,
                'nome': name,
                'identity_method': 'face_only',
                'face_model': model_name,
                'atualizado': time.strftime('%Y-%m-%d %H:%M:%S'),
            }, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
        os.replace(directory / 'info.pending.json', directory / 'info.json')


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

class RegistrationMixin:
    def _expire_registration(self):
        if (self.registration is not None and
                time.monotonic() - self.registration['started_time'] > self.registration_timeout_seconds):
            self._cancel_registration('Cadastro cancelado: tempo de coleta esgotado.')

    def _registration_result(self, success, message, **details):
        event = dict(success=success, action='register_person', message=message, **details)
        action = getattr(self, 'registration_action', None)
        if action is not None:
            action.on_event(event)

    def _cancel_registration(self, message):
        reg = self.registration or {}
        self.registration = None
        self.get_logger().warning(message)
        self._registration_result(False, message, stage='cancelled',
                                  name=reg.get('name'), track_id=reg.get('track_id'))

    @staticmethod
    def _registration_track_ready(state):
        # Identity uncertainty is sticky until facial recognition. New people
        # must be allowed to enroll after geometry becomes stable again, without
        # treating an old locked identity as confirmed.
        return (not state['uncertain'] or
                state.get('registration_stable_frames', 0) >= 3)

    # ------------------------------------------------------------- registration
    def _registration_depth_unoccluded(self, person):
        """Reject a small background track sampling a foreground person's depth."""
        pixel = person.get('depth_pixel')
        box = person.get('bbox_tuple')
        if box is None and person.get('bbox'):
            box = tuple(person['bbox'][k] for k in ('x1', 'y1', 'x2', 'y2'))
        if pixel is None or box is None:
            return True
        area = (box[2]-box[0]) * (box[3]-box[1])
        for other in self.latest_persons:
            if other is person:
                continue
            depth = other.get('distance_m')
            if depth is None or not math.isfinite(depth) or depth <= 0 or abs(depth-person['distance_m']) > 0.5:
                continue
            bounds = other.get('bbox_tuple')
            if bounds is None and other.get('bbox'):
                bounds = tuple(other['bbox'][k] for k in ('x1', 'y1', 'x2', 'y2'))
            if bounds is None:
                continue
            a, b, c, d = bounds
            if (c-a)*(d-b) > area*2 and a <= pixel['x'] <= c and b <= pixel['y'] <= d:
                return False
        return True

    def _nearest_person_track(self) -> Optional[int]:
        candidates = [p for p in self.latest_persons
                      if p.get('track_id') is not None
                      and p.get('distance_m') is not None
                      and math.isfinite(p['distance_m']) and p['distance_m'] > 0
                      and self._registration_depth_unoccluded(p)]
        return (int(min(candidates, key=lambda p: (p['distance_m'], p['track_id']))['track_id'])
                if candidates else None)

    def _start_registration(self, name: str, track_id: Optional[int] = None, *, _action_owned=False):
        action = getattr(self, 'registration_action', None)
        if action is not None and action.busy and not _action_owned:
            return False, 'Uma action de cadastro está em andamento.'
        if not isinstance(name, str) or not name.strip():
            return False, 'Informe name com um nome não vazio.'
        name = name.strip()
        if track_id is not None and (isinstance(track_id, bool) or not isinstance(track_id, int)):
            return False, 'id deve ser um número inteiro de track.'
        if self.registration is not None or self.pending_save is not None:
            return False, 'Já existe um cadastro em andamento.'
        last_frame = getattr(self, 'last_frame_completed', None)
        if last_frame is not None and time.monotonic() - last_frame > self.track_grace_seconds:
            return False, 'Imagem da câmera desatualizada; aguarde novas detecções.'
        if not self.face.enabled:
            return False, 'Reconhecimento facial está desativado.'
        if track_id is None or track_id <= 0:
            track_id = self._nearest_person_track()
        if track_id is None:
            return False, 'Nenhuma pessoa com profundidade válida; informe o id do track ou aguarde a câmera.'

        state = self.tracks.get(int(track_id))
        if state is None or state['last_seen'] != self.frame_no or not self._registration_track_ready(state):
            return False, 'Trajetória ausente ou ambígua; aguarde separação das pessoas.'
        if not self.face.ensure():
            return False, 'InsightFace não conseguiu carregar; cadastro facial indisponível.'
        self.registration = {
            'name': name,
            'track_id': int(track_id),
            'face': [],
            'started_frame': self.frame_no,
            'started_time': time.monotonic(),
        }
        self._registration_result(True, f'Coletando rosto de {name} no track {track_id}.',
                                  stage='collecting', name=name, track_id=int(track_id),
                                  samples=0, required_samples=self.registration_samples)
        self.get_logger().info(
            f'Cadastro FACIAL iniciado: {name} no track {track_id}; '
            f'alvo={self.registration_samples} amostras. Olhe para a câmera e mova levemente o rosto.'
        )
        return True, (
            f'Cadastro facial de {name} iniciado no track {track_id}. '
            'Olhe para a câmera até concluir.'
        )

    def _collect_registration_face(self, emb: np.ndarray):
        if self.registration is None:
            return
        samples = self.registration['face']
        if samples and float(samples[0] @ emb) < self.face_threshold:
            self._cancel_registration('Cadastro cancelado: amostras faciais conflitantes.')
            return
        self.registration['face'].append(emb.copy())
        self._registration_result(True, 'Amostra facial aceita.', stage='collecting',
                                  name=self.registration['name'], track_id=self.registration['track_id'],
                                  samples=len(samples), required_samples=self.registration_samples)
        if len(self.registration['face']) >= self.registration_samples:
            self._finish_registration()

    def _finish_registration(self):
        reg = self.registration
        if reg is None:
            return None
        if len(reg['face']) < self.registration_samples:
            return None

        try:
            person, future = self._save_person(reg['name'], reg['face'], defer=True)
        except Exception as exc:
            self._cancel_registration(f'Cadastro recusado: {exc}')
            return None
        generation = self.tracks[reg['track_id']]['cycle'].generation
        self.pending_save = (future, person, reg['track_id'], generation)
        self.registration = None
        return None

    def _poll_registration_save(self):
        if self.pending_save is None:
            return
        future, person, tid, generation = self.pending_save
        if not future.done():
            return
        self.pending_save = None
        try:
            future.result()
        except Exception as exc:
            self.get_logger().error(f'Falha ao persistir cadastro: {exc}')
            self._registration_result(False, f'Falha ao persistir cadastro: {exc}')
            return
        self.people[person['id']] = person
        state = self.tracks.get(tid)
        if (state is not None and state['geometry_safe'] and state['last_seen'] == self.frame_no
                and state['cycle'].generation == generation):
            self._lock_identity(tid, person['id'], 1.0, 'face_registration')
        self.get_logger().info(f'Cadastro facial persistido: {person["name"]}')
        self._registration_result(True, f'Cadastro facial persistido: {person["name"]}',
                                  person_id=person['id'], name=person['name'], track_id=tid, stage='saved')


# ---------------------------------------------------------------------------
# identity
# ---------------------------------------------------------------------------

class TargetAppearanceMixin:
    """Body appearance memory of the selected follow target.

    Only the follow selection uses it. Faces remain the only source of names:
    a body match never publishes or transfers a registered identity.
    """
    target_reid_enabled = True
    target_reid_threshold = .75
    target_reid_margin = .10
    target_reid_frames = 3
    target_reid_gallery = 30
    target_reid_sample_frames = 3
    target_reid_min_samples = 3

    def _target_reset(self, track_id=-1):
        self.target_gallery = deque(maxlen=max(1, int(self.target_reid_gallery)))
        self.target_track = track_id
        self.target_pid = None
        self.target_candidate = None
        self.target_hits = 0
        self.target_proposed = None
        self.target_last_sample = None
        for state in self.tracks.values():
            state['appearance_confirmed'] = False

    @staticmethod
    def _unit_feature(feature):
        if feature is None:
            return None
        vector = np.asarray(feature, dtype=np.float32).ravel()
        norm = float(np.linalg.norm(vector)) if vector.size else 0.0
        return vector / norm if math.isfinite(norm) and norm > 1e-6 else None

    def _target_score(self, feature):
        if feature is None or not self.target_gallery or self.target_gallery[0].size != feature.size:
            return None
        similarities = np.sort(np.stack(self.target_gallery) @ feature)[::-1][:3]
        return float(np.mean(similarities))

    def _update_target_appearance(self, persons):
        selected = int(getattr(self, 'selected_person_id', -1))
        if getattr(self, 'target_gallery', None) is None:
            self._target_reset()
        for person in persons:
            person['target_similarity'] = None
            person['target_reacquired'] = False
        if selected < 0:
            if self.target_track != -1:
                self._target_reset()
            return
        if selected != self.target_track:
            if selected == self.target_proposed:
                # The follow node accepted our re-identification: same person.
                self.target_track = selected
            else:
                self._target_reset(selected)
        features = {p['track_id']: self._unit_feature(p.get('_appearance')) for p in persons}
        target = [p for p in persons if p['track_id'] == selected]
        state = self.tracks.get(selected)
        trusted = (len(target) == 1 and state is not None and state['geometry_safe']
                   and (not state['uncertain'] or state['appearance_confirmed']))
        if trusted:
            self.target_candidate, self.target_hits = None, 0
            if state['locked_pid'] is not None and not state['uncertain']:
                self.target_pid = state['locked_pid']
            feature = features.get(selected)
            box = target[0]['bbox_tuple']
            alone = not any(other is not target[0] and (overlapping(box, other['bbox_tuple'])
                            or face_regions_overlap(box, other['bbox_tuple'])) for other in persons)
            due = (self.target_last_sample is None
                   or self.frame_no - self.target_last_sample >= self.target_reid_sample_frames)
            same_size = not self.target_gallery or (
                feature is not None and self.target_gallery[0].size == feature.size)
            if feature is not None and alone and due and same_size:
                self.target_gallery.append(feature)
                self.target_last_sample = self.frame_no
        scores = {tid: self._target_score(feature) for tid, feature in features.items()}
        for person in persons:
            score = scores.get(person['track_id'])
            person['target_similarity'] = round(score, 3) if score is not None else None
        if (not trusted and self.target_reid_enabled
                and len(self.target_gallery) >= self.target_reid_min_samples):
            self._reacquire_target(persons, scores)
        for person in persons:
            tid = person['track_id']
            other = self.tracks.get(tid)
            person['target_reacquired'] = bool(
                tid == self.target_proposed and other is not None
                and other['appearance_confirmed'] and other['geometry_safe'])

    def _reacquire_target(self, persons, scores):
        ranked = sorted(((score, tid) for tid, score in scores.items() if score is not None),
                        reverse=True)
        best = None
        for score, tid in ranked:
            state = self.tracks.get(tid)
            # A stable body only; a confirmed different face can never be the target.
            if (state is None or not state['geometry_safe']
                    or (self.target_pid is not None and not state['uncertain']
                        and state['locked_pid'] not in (None, self.target_pid))):
                continue
            best = (score, tid)
            break
        second = max((score for score, tid in ranked if best is None or tid != best[1]), default=-1.)
        if (best is None or best[0] < self.target_reid_threshold
                or best[0] - second < self.target_reid_margin):
            self.target_candidate, self.target_hits = None, 0
            return
        if best[1] == self.target_candidate:
            self.target_hits += 1
        else:
            self.target_candidate, self.target_hits = best[1], 1
        if self.target_hits >= self.target_reid_frames and not self.tracks[best[1]]['appearance_confirmed']:
            self.tracks[best[1]]['appearance_confirmed'] = True
            self.target_proposed = best[1]
            self.get_logger().info(
                f'Alvo do seguimento reidentificado pelo corpo: track {best[1]} '
                f'(similaridade {best[0]:.3f}, segunda {second:.3f}).')


class IdentityMixin(TargetAppearanceMixin, FaceTargetMixin):
    # --------------------------------------------------------------- tracking
    def _state(self, track_id: int) -> dict:
        state = self.tracks.get(track_id)
        if state is None:
            state = {
                'last_seen': self.frame_no,
                'cycle': RecognitionCycle(),
                'uncertain': False,
                'registration_stable_frames': 0,
                'last_face_frame': -1,
                'last_identity_frame': -1,
                'last_face_attempt': -1000000,
                'bbox': None,
                'geometry_frame': self.frame_no,
                'geometry_time': time.monotonic(),
                'geometry_safe': True,
                'tracking_reacquired': False,
                'velocity': (0.0, 0.0),
                'depth': None,
                'depth_filter': DepthContinuity(),
                'tracking_reason': 'tracking',
                'identity_reason': None,
                'locked_pid': None,
                'lock_score': 0.0,
                'lock_source': None,
                'face_history': deque(maxlen=6),
                # Body re-identified as the selected follow target (never a name).
                'appearance_confirmed': False,
            }
            self.tracks[track_id] = state
        state['last_seen'] = self.frame_no
        return state

    def _match_face(self, query: np.ndarray):
        results = []
        for person_id, person in self.people.items():
            if person['face'].size == 0:
                continue
            results.append((topk_similarity(query, person['face'], top_k=5), person_id))
        if not results:
            return None
        results.sort(reverse=True)
        best_score, best_pid = results[0]
        second_score = results[1][0] if len(results) > 1 else 0.0
        if best_score < self.face_threshold:
            return None
        if len(results) > 1 and best_score - second_score < self.identity_margin:
            return None
        return best_pid, best_score

    def _lock_identity(self, track_id: int, person_id: int, score: float, source: str):
        # Prevent the same registered identity from being simultaneously locked to
        # two visible tracks. Allow quick hand-off once the old track actually vanishes.
        for other_id, other in self.tracks.items():
            if other_id == track_id or other.get('locked_pid') != person_id:
                continue
            age = self.frame_no - int(other.get('last_seen', 0))
            if age <= self.identity_handoff_frames and not other.get('uncertain', False):
                return False
            other['locked_pid'] = None
            other['lock_source'] = None
            other['lock_score'] = 0.0
            other['uncertain'] = True
            if other['cycle'].status == 'confirmed':
                other['cycle'].reset()

        state = self._state(track_id)
        state['locked_pid'] = person_id
        state['cycle'].confirm()
        state['uncertain'] = False
        state['identity_reason'] = None
        state['lock_score'] = float(score)
        state['lock_source'] = source
        state['last_identity_frame'] = self.frame_no
        self.get_logger().info(
            f'Track {track_id} confirmado como {self.people[person_id]["name"]} '
            f'({source}, {score:.3f})'
        )
        return True

    def _add_evidence(self, track_id, person_id, score, source):
        state = self._state(track_id)
        cycle = state['cycle']
        if not cycle.evidence(person_id):
            return
        if cycle.hits >= self.identity_confirmations:
            if self._lock_identity(track_id, person_id, score, source):
                cycle.confirm()
                state['uncertain'] = False
        cycle.finish_execution(self.frame_no)

    def _identity_miss(self, track_id):
        state = self._state(track_id)
        state['cycle'].evidence(None)
        state['cycle'].finish_execution(self.frame_no)

    def _isolated(self, tid, current, previous, persons, history):
        """No other body near the target's last or current box.

        A tracker ID swap needs a second person whose box overlaps the target's
        predicted box. Without anyone around (now or recently), a position or
        depth jump is measurement noise or camera motion, not another person.
        """
        margin = .25 * max(current[2]-current[0], previous[2]-previous[0])
        region = (min(current[0], previous[0]) - margin, min(current[1], previous[1]),
                  max(current[2], previous[2]) + margin, max(current[3], previous[3]))
        others = [p['bbox_tuple'] for p in persons if p['track_id'] != tid]
        others += [box for other, (box, seen) in history.items()
                   if other != tid and box is not None
                   and self.frame_no - seen <= max(1, self.track_grace_frames)]
        return not any(min(region[2], b[2]) > max(region[0], b[0])
                       and min(region[3], b[3]) > max(region[1], b[1]) for b in others)

    def _update_continuity(self, persons, camera_warp=None):
        # Snapshot before updating either participant: results must not depend
        # on detector order or mix old geometry with this frame's geometry.
        history = {tid: (state['bbox'], state['geometry_frame'])
                   for tid, state in self.tracks.items()}
        camera_warp = valid_warp(camera_warp)
        now = time.monotonic()
        visible = {person['track_id'] for person in persons}
        # A missed trajectory cannot keep a trusted name if somebody else
        # occupies its last/predicted location during the occlusion.
        for tid, state in self.tracks.items():
            if tid in visible or state['bbox'] is None:
                continue
            state['face_observation'] = None
            state['face_box'] = None
            gap = self.frame_no - state['geometry_frame']
            old = state['bbox']
            vx, vy = state['velocity']
            predicted = (old[0]+vx*gap, old[1]+vy*gap, old[2]+vx*gap, old[3]+vy*gap)
            conflict = any(overlapping(old, p['bbox_tuple']) or overlapping(predicted, p['bbox_tuple'])
                           or face_regions_overlap(old, p['bbox_tuple']) for p in persons)
            expired = (gap > self.track_grace_frames
                       or now - state['geometry_time'] > self.track_grace_seconds)
            if conflict or expired:
                self._invalidate_trajectory(tid, state,
                    'occlusion_conflict' if conflict else 'absence_timeout')
            else:
                state['tracking_reason'] = 'temporarily_missing'
        for person in persons:
            tid = person['track_id']
            if tid is None:
                continue
            state = self._state(tid)
            bbox = person['bbox_tuple']
            ambiguous = False
            for other in persons:
                if other is person:
                    continue
                other_box = other['bbox_tuple']
                previous, previous_frame = history.get(tid, (None, -1))
                other_previous, other_frame = history.get(other['track_id'], (None, -1))
                crossed = (previous is not None and other_previous is not None
                    and previous_frame == other_frame
                    and paths_overlap(head_region(previous, .075), head_region(bbox, .075),
                                      head_region(other_previous, .075), head_region(other_box, .075)))
                gap_conflict = (state['bbox'] is not None
                    and self.frame_no - state['geometry_frame'] > 1
                    and (overlapping(state['bbox'], other_box)
                         or face_regions_overlap(state['bbox'], other_box)))
                if face_regions_overlap(bbox, other_box) or crossed or gap_conflict:
                    ambiguous = True
                    break
            gap = self.frame_no - state['geometry_frame']
            measured_depth = person['distance_m']
            # Depth noise is not an ID switch when the same body is observed
            # continuously after facial confirmation. Keep the original gate
            # for enrollment, untrusted tracks and actual detection gaps.
            registering = bool(self.registration and self.registration['track_id'] == tid)
            trusted_body = (gap <= 1 and state['locked_pid'] is not None
                            and not state['uncertain'] and not registering)
            depth, depth_status = state['depth_filter'].observe(measured_depth, now)
            # While continuously observed, compare only confirmed depths: a
            # one-frame spike (arm, bag, background inside the box) is not
            # another person. Gaps and enrollment keep the raw measurement.
            compared = measured_depth if gap > 1 or registering else depth
            # The warp only describes the last frame interval.
            position_ok, depth_ok, velocity = continuity_check(
                state['bbox'], bbox, state['velocity'],
                None if trusted_body else state['depth'],
                None if trusted_body else compared, gap,
                warp=camera_warp if gap <= 1 else None)
            safe = position_ok and depth_ok
            within_grace = (gap <= self.track_grace_frames + 1
                            and now - state['geometry_time'] <= self.track_grace_seconds)
            # Grace bounds actual missing detections. A continuously observed
            # person must not lose facial evidence because CPU inference is slow.
            stream_fresh = getattr(self, 'frame_idle_seconds', 0.0) <= self.track_grace_seconds
            continuous = stream_fresh and (gap <= 1 or within_grace)
            # Continuously observed and alone: an image jump cannot be an identity
            # swap. A confirmed depth change (someone uncovered behind the
            # target), gaps, crossings and enrollment keep the strict rule.
            forgiven = (not position_ok and depth_ok and not ambiguous and gap <= 1 and continuous
                        and state['bbox'] is not None and not registering
                        and self._isolated(tid, bbox, state['bbox'], persons, history))
            if forgiven:
                safe, velocity = True, (0.0, 0.0)
            stable = not ambiguous and safe and (state['bbox'] is None or continuous)
            state['tracking_reacquired'] = (gap > 1 and stable and not state['uncertain'])
            state['registration_stable_frames'] = (
                state.get('registration_stable_frames', 0) + 1 if stable and gap <= 1 else 0)
            if not stable:
                # Partial facial evidence also belongs to the old trajectory,
                # even when an earlier ambiguity already hid its name.
                reason = ('crossing' if ambiguous else
                          'stream_timeout' if not stream_fresh else
                          'absence_timeout' if not continuous else 'geometry_jump')
                self._invalidate_trajectory(tid, state, reason)
                # A new trajectory starts its own depth history (fresh filter).
                depth, depth_status = state['depth_filter'].observe(measured_depth, now)
            elif gap > 1:
                state['face_history'].clear()
                state['face_observation'] = None
                state['face_box'] = None
                if state['cycle'].status != 'confirmed':
                    state['cycle'].reset()
                if self.registration and self.registration['track_id'] == tid:
                    self._cancel_registration('Cadastro cancelado: pessoa temporariamente ausente.')
            state['geometry_frame'] = self.frame_no
            state['geometry_time'] = now
            state['geometry_safe'] = stable
            state['bbox'], state['velocity'] = bbox, velocity
            if stable:
                state['tracking_reason'] = ('isolated_jump' if forgiven else
                                            'reacquired' if state['tracking_reacquired']
                                            else 'tracking')
            person['depth_status'] = depth_status
            if depth is None:
                # Preserve the measured value for diagnostics, but never feed a
                # rejected distance/XYZ to navigation or nearest-person selection.
                person['measured_distance_m'] = measured_depth
                person['distance_m'] = None
                person['xyz'] = None
                person['depth_pixel'] = None
            else:
                state['depth'] = depth

    def _invalidate_trajectory(self, tid, state, reason='ambiguous'):
        if state['geometry_safe'] or state['cycle'].attempts:
            state['cycle'].reset()
        state['face_history'].clear()
        state['face_observation'] = None
        state['face_box'] = None
        state['uncertain'] = True
        state['geometry_safe'] = False
        state['tracking_reacquired'] = False
        state['appearance_confirmed'] = False
        state['tracking_reason'] = reason
        state['identity_reason'] = reason
        state['depth_filter'] = DepthContinuity()
        if self.registration and self.registration['track_id'] == tid:
            self._cancel_registration('Cadastro cancelado: trajetória ambígua.')

    @staticmethod
    def _upper_body(frame, bbox):
        x1, y1, x2, y2 = bbox
        y_top = y1
        y_bottom = y1 + int((y2 - y1) * 0.55)
        crop = frame[y_top:y_bottom, x1:x2]
        return crop if crop.size else None

    def _expire_recognition_cycles(self):
        for tid, state in self.tracks.items():
            if self.registration is not None and self.registration.get('track_id') == tid:
                continue
            if state['cycle'].expire_idle(self.recognition_idle_timeout):
                state['face_history'].clear()

    def _run_reid(self, frame: np.ndarray, persons: List[dict]):
        # FACE ONLY. This function intentionally does not inspect body color,
        # clothes, HSV histograms or OSNet embeddings.
        self._run_face_reid(frame, persons)

    def _run_face_reid(self, frame: np.ndarray, persons: List[dict]):
        if self.registration is not None and (
                time.monotonic() - self.registration['started_time'] > self.registration_timeout_seconds):
            self._cancel_registration('Cadastro cancelado: tempo de coleta esgotado.')
        if not persons or not self.face.enabled:
            return

        # Load InsightFace only for enrollment, recognition or the selected gaze target.
        selected = getattr(self, 'selected_person_id', -1)
        has_profiles = any(p['face'].size for p in self.people.values())
        need_face = selected >= 0 or self.registration is not None or has_profiles
        if not need_face:
            return

        # Enrollment first, then the selected face. Its interval leaves slots
        # for other people; the same detection serves recognition and gaze.
        candidates = [p for p in persons if p['track_id'] is not None]
        candidates.sort(key=lambda p: (
            not (self.registration and self.registration['track_id'] == p['track_id']),
            p['track_id'] != selected,
            self._state(p['track_id'])['last_face_attempt'],
            p['track_id']))
        face_calls = 0
        for person in candidates:
            tid = person['track_id']
            if tid is None:
                continue

            state = self._state(tid)
            registering_this_track = (
                self.registration is not None
                and self.registration.get('track_id') == tid
            )

            # Confirmed identity is revalidated periodically or after ambiguity.
            # Missing faces do not spend the embedding budget.
            cycle = state['cycle']
            recognize = bool(registering_this_track or has_profiles)
            if not registering_this_track:
                if cycle.status == 'exhausted':
                    if self.frame_no - cycle.closed_frame < self.recognition_retry_frames:
                        recognize = False
                    else:
                        cycle.reset()
                        state['face_history'].clear()
                if cycle.status == 'confirmed':
                    if self.frame_no - state['last_face_frame'] < self.face_revalidate_frames:
                        recognize = False
                    else:
                        cycle.reset()
                        state['face_history'].clear()
            if not recognize and tid != selected:
                continue

            x1, y1, x2, y2 = person['bbox_tuple']
            if y2 - y1 < self.face_min_h:
                continue

            interval = 2 if registering_this_track else self.face_interval
            if self.frame_no - state['last_face_attempt'] < interval:
                continue

            crop = self._upper_body(frame, person['bbox_tuple'])
            # A foreground body can cover a distant body without covering its
            # face. Use head ownership, and reject neighbour faces below.
            if any(other is not person and face_regions_overlap(person['bbox_tuple'], other['bbox_tuple'])
                   for other in persons):
                continue
            if crop is None:
                continue
            if face_calls >= self.face_max_per_frame:
                break
            face_calls += 1
            state['last_face_attempt'] = self.frame_no
            exclusions = []
            for other in persons:
                if other is not person:
                    a, b, c, d = head_region(other['bbox_tuple'])
                    exclusions.append((a-x1, b-y1, c-x1, d-y1))
            emb = self.face.detect_best(
                crop, None if registering_this_track else (cycle.begin_execution if recognize else lambda: False),
                excluded_regions=exclusions,
                min_size=self.registration_min_face_size if registering_this_track else None,
            )
            box = getattr(self.face, 'last_face_box', None)
            state['face_detection_frame'] = self.frame_no
            state['face_box'] = ((box[0]+x1, box[1]+y1, box[2]+x1, box[3]+y1)
                                 if box is not None else None)
            if emb is None:
                if cycle.inflight:
                    self._identity_miss(tid)
                continue

            state['face_history'].append(emb)
            state['last_face_frame'] = self.frame_no

            # During registration, collect only facial evidence for the chosen
            # track. No clothing/body data is saved.
            if registering_this_track:
                self._collect_registration_face(emb)
                # While registering, do not compare this track against existing
                # identities. This prevents a temporary wrong name from being
                # locked while we are creating/refreshing the profile.
                continue

            state['last_face_frame'] = self.frame_no
            match = self._match_face(emb)
            # A turned/poorly visible face is not evidence of a different person.
            # Geometry, actual absence and a positive conflicting face still
            # revoke a name; a failed comparison alone must not erase it.
            if state['locked_pid'] is not None and match is not None and match[0] != state['locked_pid']:
                state['uncertain'] = True
                state['identity_reason'] = 'conflicting_face'
            if match is None:
                self._identity_miss(tid)
            else:
                pid, score = match
                self._add_evidence(tid, pid, score, 'face')

    def _attach_identity(self, persons):
        """Attach public identity only while its trajectory remains trusted."""
        for person in persons:
            tid = person['track_id']
            state = self.tracks.get(tid) if tid is not None else None
            person['tracking_state'] = ('stable' if state is not None and state['geometry_safe'] else 'uncertain')
            person['tracking_reacquired'] = bool(state and state['tracking_reacquired'])
            person['tracking_reason'] = state['tracking_reason'] if state else 'untracked_detection'
            person['identity_reason'] = state.get('identity_reason') if state else None
            person['identified'] = False
            person['person_id'] = None
            person['name'] = None
            person['identity_source'] = None
            person['identity_score'] = None
            person['candidate_name'] = None
            person['candidate_hits'] = 0
            if state is None:
                continue
            person['recognition_attempts'] = state['cycle'].attempts
            person['recognition_state'] = state['cycle'].status
            person['identity_state'] = ('uncertain' if state['uncertain'] else
                'temporarily_without_face' if state['locked_pid'] is not None and
                state['last_identity_frame'] != self.frame_no else 'detected')
            if state['locked_pid'] in self.people and not state['uncertain']:
                reg = self.people[state['locked_pid']]
                person['identified'] = True
                if state['last_identity_frame'] == self.frame_no:
                    person['identity_state'] = 'confirmed'
                person['person_id'] = reg['id']
                person['name'] = reg['name']
                person['identity_source'] = state['lock_source']
                person['identity_score'] = round(float(state['lock_score']), 3)
            elif state['cycle'].candidate in self.people:
                person['candidate_name'] = self.people[state['cycle'].candidate]['name']
                person['candidate_hits'] = int(state['cycle'].hits)
