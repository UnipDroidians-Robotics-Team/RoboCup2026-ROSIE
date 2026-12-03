"""Profundidade: nuvem de pontos, profundidade da pessoa, persistência e calibração do chão.

Agrupa os antigos módulos: depth_cloud, person_depth, depth_persistence, floor_calibration.
"""
from __future__ import annotations

import numpy as np
import math
import cv2


# ---------------------------------------------------------------------------
# depth_cloud
# Depth projection for Nav2: measured XYZ only, without detector or ROS state.
# ---------------------------------------------------------------------------

def image_depth_array(data, width, height, step, encoding, bigendian=False):
    """Respect row padding, endianness and ROS depth units."""
    types = {'16UC1': 'u2', '32FC1': 'f4'}
    if encoding not in types:
        raise ValueError('Depth must use 16UC1 (mm) or 32FC1 (m).')
    dtype = np.dtype(('>' if bigendian else '<') + types[encoding])
    if width <= 0 or height <= 0 or step < width*dtype.itemsize or len(data) != height*step:
        raise ValueError('Invalid depth image dimensions/stride/data length.')
    return np.ndarray((height, width), dtype=dtype, buffer=data,
                      strides=(step, dtype.itemsize))


def project_depth(depth, intrinsics, pixel_stride=4, min_depth=.2,
                  max_depth=6., voxel_size=.04):
    """Sample pixels and retain one actual measurement per voxel, never a mean.

    Keep floor/ceiling rays here: Nav2 separates marking heights from clearing
    heights after transforming the cloud into its map/odom frame.
    """
    k = np.asarray(intrinsics, dtype=np.float64).reshape(3, 3)
    if (not np.isfinite(k).all() or k[0, 0] <= 0 or k[1, 1] <= 0
            or type(pixel_stride) is not int or pixel_stride < 1
            or not 0 < min_depth < max_depth or not np.isfinite(max_depth)
            or not np.isfinite(voxel_size) or voxel_size <= 0):
        raise ValueError('Invalid depth projection settings/calibration.')
    if depth.ndim != 2 or depth.dtype.kind not in ('u', 'f'):
        raise ValueError('Expected a 2D depth image.')
    z = depth[::pixel_stride, ::pixel_stride].astype(np.float32)
    if depth.dtype.kind == 'u':
        z /= 1000.
    rows, cols = np.nonzero(np.isfinite(z) & (z >= min_depth) & (z <= max_depth))
    z = z[rows, cols]
    xyz = np.column_stack(((cols*pixel_stride-k[0, 2])*z/k[0, 0],
                           (rows*pixel_stride-k[1, 2])*z/k[1, 1], z)).astype('<f4')
    if len(xyz):
        cells = np.floor(xyz/voxel_size).astype(np.int64)
        lower = cells.min(axis=0)
        keys = np.ravel_multi_index((cells-lower).T, tuple(cells.max(axis=0)-lower+1))
        _, indices = np.unique(keys, return_index=True)
        xyz = xyz[indices]
    return np.ascontiguousarray(xyz, dtype='<f4')


# ---------------------------------------------------------------------------
# person_depth
# Foreground depth sampling inside a person box (no identity/temporal state).
# ---------------------------------------------------------------------------

def person_depth_sample(depth, bbox):
    """Return (u, v, metres) on a supported foreground surface, or None.

    A bounding box is not a person mask: foreground occluders can still win.
    Require a connected surface rather than taking the closest single pixel.
    """
    if depth is None or depth.ndim != 2:
        return None
    h, w = depth.shape
    x1, y1, x2, y2 = bbox
    x1, x2 = max(0, x1), min(w, x2)
    y1, y2 = max(0, y1), min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return None
    bw, bh = x2 - x1, y2 - y1
    # Wider than the old center patch: a turned torso can be off-center.
    xa, xb = x1 + int(.10 * bw), x1 + int(.90 * bw)
    ya, yb = y1 + int(.15 * bh), y1 + int(.70 * bh)
    # Bound per-person CPU cost, preserving source pixel coordinates.
    step = max(1, math.ceil(max(xb - xa, yb - ya) / 160))
    values = depth[ya:yb:step, xa:xb:step].astype(np.float32)
    if depth.dtype == np.uint16:
        values *= .001
    valid = np.isfinite(values) & (values > .15) & (values < 10.0)
    ordered = np.sort(values[valid])
    minimum = max(12, math.ceil(values.size * .03))
    if ordered.size < minimum:
        return None
    # Separate foreground and background at actual gaps in depth (>= 12 cm).
    splits = np.flatnonzero(np.diff(ordered) > .12) + 1
    for group in np.split(ordered, splits):
        if group.size < minimum:
            continue
        mask = (valid & (values >= group[0]) & (values <= group[-1])).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        candidates = [i for i in range(1, count)
                      if stats[i, cv2.CC_STAT_AREA] >= minimum
                      and stats[i, cv2.CC_STAT_WIDTH] >= 3
                      and stats[i, cv2.CC_STAT_HEIGHT] >= 3]
        if not candidates:
            continue
        component = max(candidates, key=lambda i: stats[i, cv2.CC_STAT_AREA])
        rows, cols = np.nonzero(labels == component)
        surface = values[rows, cols]
        median = float(np.median(surface))
        # Pick an actual pixel near the component center and median depth,
        # rather than projecting its depth through the bounding-box center.
        close = np.abs(surface - median) <= .05
        rows, cols = rows[close], cols[close]
        if not rows.size:
            continue
        score = (rows - np.median(rows)) ** 2 + (cols - np.median(cols)) ** 2
        i = int(np.argmin(score))
        return int(xa + cols[i] * step), int(ya + rows[i] * step), median
    return None


# ---------------------------------------------------------------------------
# depth_persistence
# Classify measured depth for memory promotion, never for collision removal.
#
# 0 = unknown, 1 = eligible for static confirmation, 2 = person surface.
# A box is NOT a segmentation mask. Its other depths remain unknown, and no
# classification is allowed to erase already confirmed geometry.
# ---------------------------------------------------------------------------

def classify_points(points, depth, intrinsics, metadata, frame_id):
    h, w = depth.shape
    if (metadata.get('frame_id') != frame_id or metadata.get('width') != w
            or metadata.get('height') != h or not isinstance(metadata.get('persons'), list)):
        raise ValueError('Person metadata does not match the aligned depth camera.')
    k = np.asarray(intrinsics).reshape(3, 3)
    u = points[:, 0] * k[0, 0] / points[:, 2] + k[0, 2]
    v = points[:, 1] * k[1, 1] / points[:, 2] + k[1, 2]
    labels = np.ones(len(points), dtype='<f4')
    for person in metadata['persons']:
        box = person['bbox']
        coords = [float(box[key]) for key in ('x1', 'y1', 'x2', 'y2')]
        if not all(math.isfinite(c) for c in coords):
            raise ValueError('Invalid person box.')
        x1, y1, x2, y2 = coords
        if not 0 <= x1 < x2 <= w or not 0 <= y1 < y2 <= h:
            raise ValueError('Person box is outside the image.')
        # Small image margin only; no disk or deletion around the person.
        px, py = max(4., .03*(x2-x1)), max(4., .03*(y2-y1))
        inside = (u >= x1-px) & (u <= x2+px) & (v >= y1-py) & (v <= y2+py)
        labels[inside & (labels != 2)] = 0
        sample = person_depth_sample(depth, tuple(int(c) for c in coords))
        if sample is not None:
            on_surface = inside & (np.abs(points[:, 2]-sample[2]) <= .45)
            labels[on_surface] = 2
    return labels


def metadata_stamp(metadata):
    stamp = metadata['stamp']
    sec, ns = stamp['sec'], stamp['nanosec']
    if type(sec) is not int or type(ns) is not int or sec < 0 or not 0 <= ns < 10**9:
        raise ValueError('Invalid detection timestamp.')
    return sec + ns/1e9


def matching_frame(history, metadata, now, max_age=1., max_skew=.075):
    """Match historical pixels, never apply old boxes to the current image."""
    stamp = metadata_stamp(metadata)
    if not -.1 <= now-stamp <= max_age or not history:
        return None
    entry = min(history, key=lambda item: abs(item['stamp']-stamp))
    if (entry['used'] or abs(entry['stamp']-stamp) > max_skew
            or not -.1 <= now-entry['stamp'] <= max_age):
        return None
    return entry


# ---------------------------------------------------------------------------
# floor_calibration
# Read-only floor-plane tilt estimation; no robot mounting TF or height input.
# ---------------------------------------------------------------------------

def quaternion_matrix(q):
    """Rotation from source to target for a ROS xyzw quaternion."""
    values = np.array([q.x, q.y, q.z, q.w], dtype=float)
    norm = np.linalg.norm(values)
    if not np.isfinite(values).all() or norm < 1e-9:
        raise ValueError('Quaternion interno da câmera inválido.')
    x, y, z, w = values / norm
    return np.array([
        [1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
        [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
        [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)],
    ])


def roi_points(depth, k, distortion, distortion_model, roi, stride=4):
    """Deproject an aligned depth ROI in its optical frame, in metres.

    Returns XYZ and matching image pixel coordinates. Pixel rays are corrected
    using CameraInfo distortion rather than assuming raw RGB is rectified.
    """
    import cv2
    x, y, width, height = map(int, roi)
    rows, cols = depth.shape
    if width < 16 or height < 16 or x < 0 or y < 0 or x+width > cols or y+height > rows:
        raise ValueError('Selecione um retângulo de chão maior, dentro da imagem.')
    k = np.asarray(k, dtype=float).reshape(3, 3)
    d = np.asarray(distortion, dtype=float)
    if not np.isfinite(k).all() or not np.isfinite(d).all() or k[0, 0] <= 0 or k[1, 1] <= 0:
        raise ValueError('CameraInfo inválida.')
    v, u = np.mgrid[y:y+height:stride, x:x+width:stride]
    z = depth[v, u].astype(float)
    if depth.dtype.kind == 'u':
        z *= .001
    valid = np.isfinite(z) & (z >= .3) & (z <= 5.)
    pixels = np.column_stack((u[valid], v[valid]))
    z = z[valid]
    if len(z) < 150:
        raise ValueError('Poucos pontos válidos de chão (mínimo 150, entre 0,3 e 5 m).')
    image_points = pixels.astype(float).reshape(-1, 1, 2)
    if not d.size or not np.any(d):
        rays = (pixels - k[:2, 2]) / np.array([k[0, 0], k[1, 1]])
    elif distortion_model in ('plumb_bob', 'rational_polynomial'):
        rays = cv2.undistortPoints(image_points, k, d).reshape(-1, 2)
    elif distortion_model == 'equidistant' and len(d) == 4:
        rays = cv2.fisheye.undistortPoints(image_points, k, d).reshape(-1, 2)
    else:
        raise ValueError(f'Modelo de distorção não suportado: {distortion_model}')
    return np.column_stack((rays*z[:, None], z)), pixels


def fit_floor(points, optical_to_link, *, rng=None):
    """Fit a user-selected floor, rejecting insufficient area and poor planes.

    The floor must be horizontal and the robot stationary on level ground.
    Rotation uses ONLY the driver's internal optical -> camera_link TF.
    """
    points = np.asarray(points, dtype=float)
    rotation = np.asarray(optical_to_link, dtype=float)
    if (points.ndim != 2 or points.shape[1] != 3 or len(points) < 150
            or not np.isfinite(points).all()):
        raise ValueError('Nuvem insuficiente ou inválida.')
    if (rotation.shape != (3, 3) or not np.isfinite(rotation).all()
            or not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-5)
            or not np.isclose(np.linalg.det(rotation), 1., atol=1e-5)):
        raise ValueError('Rotação interna da câmera inválida.')
    rng = rng if rng is not None else np.random.default_rng()
    sample = points[rng.choice(len(points), min(2500, len(points)), replace=False)]
    threshold = .025
    best = None
    best_count = 0
    for _ in range(180):
        a, b, c = sample[rng.choice(len(sample), 3, replace=False)]
        normal = np.cross(b-a, c-a)
        length = np.linalg.norm(normal)
        if length < 1e-8:
            continue
        normal /= length
        inliers = np.abs(sample @ normal - np.dot(a, normal)) < threshold
        count = int(inliers.sum())
        if count > best_count:
            best_count, best = count, inliers
    if best is None or best_count < 150:
        raise ValueError('Não foi encontrado um plano suficiente.')
    for _ in range(3):
        center = sample[best].mean(axis=0)
        _, _, axes = np.linalg.svd(sample[best]-center, full_matrices=False)
        normal = axes[-1]
        d = -float(normal @ center)
        best = np.abs(sample @ normal + d) < threshold
        if best.sum() < 150:
            raise ValueError('Plano perdeu suporte durante o ajuste.')
    # Final estimate uses all ROI points supporting the candidate plane.
    mask = np.abs(points @ normal + d) < threshold
    if mask.mean() < .8:
        raise ValueError('Menos de 80% da região pertence ao mesmo plano; selecione só o chão.')
    center = points[mask].mean(axis=0)
    _, _, axes = np.linalg.svd(points[mask]-center, full_matrices=False)
    normal = axes[-1]
    d = -float(normal @ center)
    if d < 0:  # Floor normal points toward the camera above the floor.
        normal, d = -normal, -d
    residual = points @ normal + d
    mask = np.abs(residual) < threshold
    fraction = float(mask.mean())
    rms = float(np.sqrt(np.mean(residual[mask]**2)))
    if fraction < .8 or rms > .015:
        raise ValueError('Profundidade irregular: plano com muito ruído ou obstáculos.')
    coordinates = (points[mask]-center) @ axes[:2].T
    spans = np.percentile(coordinates, 95, axis=0) - np.percentile(coordinates, 5, axis=0)
    if max(spans) < .4 or min(spans) < .25:
        raise ValueError('Área de chão estreita demais: selecione uma região mais ampla.')
    normal_link = rotation @ normal
    # R_base_camera = Rz(yaw) Ry(pitch) Rx(roll).
    # R_base_camera.T * up = [-sin(p), sin(r)*cos(p), cos(r)*cos(p)].
    # Yaw cancels and cannot be recovered from a horizontal plane.
    pitch = math.atan2(-normal_link[0], math.hypot(normal_link[1], normal_link[2]))
    roll = math.atan2(normal_link[1], normal_link[2])
    if normal_link[2] <= 0 or abs(math.degrees(pitch)) > 45 or abs(math.degrees(roll)) > 20:
        raise ValueError('Plano incompatível com o piso nesta montagem; confira a região e o TF interno.')
    return dict(pitch_deg=math.degrees(pitch), roll_deg=math.degrees(roll),
                pitch_rad=pitch, roll_rad=roll, inlier_fraction=fraction,
                rms_m=rms, inlier_mask=mask)


def summarize(estimates):
    if len(estimates) < 20:
        raise ValueError('São necessárias pelo menos 20 medições válidas.')
    angles = np.array([[e['roll_deg'], e['pitch_deg']] for e in estimates])
    median = np.median(angles, axis=0)
    spread = np.percentile(angles, 95, axis=0) - np.percentile(angles, 5, axis=0)
    if np.any(spread > 1.) or np.any(np.max(np.abs(angles-median), axis=0) > 1.):
        raise ValueError('Ângulo instável entre imagens; mantenha o robô parado e selecione uma área maior.')
    return dict(roll_deg=float(median[0]), pitch_deg=float(median[1]),
                roll_rad=math.radians(median[0]), pitch_rad=math.radians(median[1]),
                roll_spread_deg=float(spread[0]), pitch_spread_deg=float(spread[1]),
                frames=len(estimates), rms_m=float(np.median([e['rms_m'] for e in estimates])),
                inlier_fraction=float(np.median([e['inlier_fraction'] for e in estimates])))
