"""Depth opening observation; no semantic door detector or motion command."""
import math
import numpy as np


class DoorOpening:
    def __init__(self, *, roi=(.4, .3, .6, .7), closed_distance=1.2, open_distance=1.8,
                 min_depth=.2, max_depth=6., min_valid_fraction=.8, min_clear_fraction=.9,
                 confirmation_seconds=.5, confirmation_frames=3, max_age=.5, require_closed=True):
        values = (*roi, closed_distance, open_distance, min_depth, max_depth,
                  min_valid_fraction, min_clear_fraction, confirmation_seconds, max_age)
        if (len(roi) != 4 or not all(math.isfinite(v) for v in values)
                or not 0 <= roi[0] < roi[2] <= 1 or not 0 <= roi[1] < roi[3] <= 1
                or not 0 < min_depth < closed_distance < open_distance < max_depth
                or not 0 < min_valid_fraction <= 1 or not 0 < min_clear_fraction <= 1
                or confirmation_seconds <= 0 or confirmation_frames < 2 or max_age <= 0):
            raise ValueError('Configuração inválida para observação de abertura.')
        self.roi = roi
        self.closed_distance, self.open_distance = closed_distance, open_distance
        self.min_depth, self.max_depth = min_depth, max_depth
        self.min_valid_fraction, self.min_clear_fraction = min_valid_fraction, min_clear_fraction
        self.confirmation_seconds, self.confirmation_frames = confirmation_seconds, confirmation_frames
        self.max_age, self.require_closed = max_age, require_closed
        self.last_stamp = None
        self.received = None
        self.seen_closed = False
        self.invalidate()

    def invalidate(self):
        self.candidate, self.since, self.frames = None, None, 0
        self.result = dict(state='UNKNOWN', distance_m=-1., valid_fraction=0., opened=False,
                           message='Aguardando profundidade recente e válida.')

    def observe(self, depth_m, *, stamp_ns, now, ros_now_ns):
        age = (ros_now_ns-stamp_ns) / 1e9
        if stamp_ns <= 0 or not -.1 <= age <= self.max_age:
            self.invalidate()
            return
        if self.last_stamp is not None and stamp_ns <= self.last_stamp:
            # Repeated timestamps cannot advance confirmation or refresh age.
            return
        if self.received is not None and (now < self.received or now-self.received > self.max_age):
            self.invalidate()
        self.last_stamp, self.received = stamp_ns, now
        if depth_m.ndim != 2 or not depth_m.size:
            self.invalidate()
            return
        h, w = depth_m.shape
        x1, y1, x2, y2 = self.roi
        roi = depth_m[int(y1*h):int(math.ceil(y2*h)), int(x1*w):int(math.ceil(x2*w))]
        valid = np.isfinite(roi) & (roi >= self.min_depth) & (roi <= self.max_depth)
        fraction = float(valid.mean()) if roi.size else 0.
        if fraction < self.min_valid_fraction:
            self.invalidate()
            self.result['valid_fraction'] = fraction
            return
        # Fractions use all pixels: missing depth can never vote for open space.
        near = float((valid & (roi <= self.closed_distance)).mean())
        far = float((valid & (roi >= self.open_distance)).mean())
        candidate = ('OPEN' if far >= self.min_clear_fraction else
                     'CLOSED' if near >= self.min_clear_fraction else 'UNKNOWN')
        distance = float(np.quantile(roi[valid], .1))
        if candidate == 'UNKNOWN':
            self.invalidate()
            self.result.update(distance_m=distance, valid_fraction=fraction)
            return
        if self.candidate != candidate:
            self.candidate, self.since, self.frames = candidate, now, 0
        self.frames += 1
        confirmed = (self.frames >= self.confirmation_frames and now-self.since >= self.confirmation_seconds)
        if confirmed and candidate == 'CLOSED':
            self.seen_closed = True
        opened = bool(confirmed and candidate == 'OPEN' and (self.seen_closed or not self.require_closed))
        self.result = dict(state=candidate if confirmed else 'STABILIZING', distance_m=distance,
                           valid_fraction=fraction, opened=opened,
                           message=('Abertura observada na região configurada.' if opened else
                                    'Aguardando confirmação de porta fechada e abertura.' if self.require_closed
                                    else 'Aguardando abertura estável.'))

    def snapshot(self, *, now, ros_now_ns):
        if (self.received is None or not 0 <= now-self.received <= self.max_age
                or not -.1 <= (ros_now_ns-self.last_stamp)/1e9 <= self.max_age):
            self.invalidate()
        return dict(self.result)
