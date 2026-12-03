"""Constrained, frame-local floor segmentation. No ROS or persistent plane state."""
from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class GroundSettings:
    distance_threshold: float = .03
    removal_threshold: float = .04
    expected_height: float = 0.
    height_tolerance: float = .15
    max_tilt_deg: float = 10.
    min_x: float = 0.
    max_x: float = 6.
    max_abs_y: float = 6.
    min_support_x: float = .3
    min_support_y: float = .2
    min_inliers: int = 100
    min_inlier_ratio: float = .45
    max_fit_points: int = 3000
    iterations: int = 120

    def __post_init__(self):
        for key, value in vars(self).items():
            if not math.isfinite(value):
                raise ValueError(f'Nonfinite {key}')
        if not (0 < self.distance_threshold <= .05 and
                self.distance_threshold <= self.removal_threshold <= .05 and
                self.distance_threshold < self.height_tolerance <= .3 and
                0 < self.max_tilt_deg <= 20 and 0 <= self.min_x < self.max_x <= 6 and
                0 < self.max_abs_y <= 6 and 0 < self.min_support_x < self.max_x-self.min_x and
                0 < self.min_support_y < 2*self.max_abs_y and
                0 < self.min_inlier_ratio <= 1):
            raise ValueError('Invalid floor geometry settings')
        if any(type(v) is not int for v in (self.min_inliers, self.max_fit_points, self.iterations)):
            raise ValueError('Counts must be integers')
        if not (20 <= self.min_inliers <= self.max_fit_points <= 10000 and
                10 <= self.iterations <= 500):
            raise ValueError('Invalid floor sampling limits')


@dataclass
class GroundResult:
    mask: np.ndarray
    state: str
    normal: object = None
    offset: object = None
    inlier_ratio: float = 0.
    rms: object = None


def segment_ground(points, settings=None):
    """Fit in base_footprint coordinates; remove only within the configured ROI.

    A large plane alone is insufficient: height, tilt, support along both axes,
    sample count and fraction must pass. Missing evidence leaves all points intact.
    Fitting and removal use separate tolerances: do not expand the plane fit
    just to cover noisy floor returns. No extrapolation from an earlier frame.
    The removal band can include the bottom 4 cm of an obstacle; higher returns
    must remain available for navigation.
    """
    cfg = settings or GroundSettings()
    points = np.asarray(points, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3:
        raise ValueError('Expected Nx3 points in base coordinates')
    empty = np.zeros(len(points), dtype=bool)
    roi = (np.isfinite(points).all(axis=1) &
           (points[:, 0] >= cfg.min_x) & (points[:, 0] <= cfg.max_x) &
           (np.abs(points[:, 1]) <= cfg.max_abs_y))
    # Restrict the candidate band before fitting so large walls/tables do not win.
    candidates = points[roi & (np.abs(points[:, 2]-cfg.expected_height) <= cfg.height_tolerance)]
    if len(candidates) < cfg.min_inliers:
        return GroundResult(empty, 'INSUFFICIENT_FLOOR_POINTS')
    rng = np.random.default_rng(17)
    sample = candidates
    if len(sample) > cfg.max_fit_points:
        sample = sample[rng.choice(len(sample), cfg.max_fit_points, replace=False)]
    min_normal_z = math.cos(math.radians(cfg.max_tilt_deg))

    def allowed(normal, offset):
        return (normal[2] >= min_normal_z and
                abs(-offset/normal[2]-cfg.expected_height) <= cfg.height_tolerance)

    best_mask, best_count = None, 0
    for _ in range(cfg.iterations):
        a, b, c = sample[rng.choice(len(sample), 3, replace=False)]
        normal = np.cross(b-a, c-a)
        length = np.linalg.norm(normal)
        if length < 1e-8:
            continue
        normal /= length
        if normal[2] < 0:
            normal = -normal
        offset = -float(np.sum(normal*a))
        if not allowed(normal, offset):
            continue
        mask = np.abs(np.sum(sample*normal, axis=1)+offset) <= cfg.distance_threshold
        count = np.count_nonzero(mask)
        if count > best_count:
            best_mask, best_count = mask, count
    if best_mask is None or best_count < cfg.min_inliers:
        return GroundResult(empty, 'NO_VALID_FLOOR_PLANE')
    # Refine only on current-frame inliers, then validate the refined plane again.
    support = sample[best_mask]
    center = support.mean(axis=0)
    _, _, vh = np.linalg.svd(support-center, full_matrices=False)
    normal = vh[-1]
    if normal[2] < 0:
        normal = -normal
    offset = -float(np.sum(normal*center))
    if not allowed(normal, offset):
        return GroundResult(empty, 'PLANE_OUTSIDE_LIMITS')
    residuals = np.abs(np.sum(sample*normal, axis=1)+offset)
    inliers = residuals <= cfg.distance_threshold
    ratio = float(inliers.mean())
    if np.count_nonzero(inliers) < cfg.min_inliers or ratio < cfg.min_inlier_ratio:
        return GroundResult(empty, 'WEAK_FLOOR_SUPPORT', inlier_ratio=ratio)
    low, high = np.quantile(sample[inliers, :2], [.05, .95], axis=0)
    if high[0]-low[0] < cfg.min_support_x or high[1]-low[1] < cfg.min_support_y:
        return GroundResult(empty, 'FLOOR_SUPPORT_TOO_NARROW', inlier_ratio=ratio)
    # A long diagonal strip can span both base axes without supporting a plane.
    xy = sample[inliers, :2]
    xy = xy-xy.mean(axis=0)
    _, _, axes = np.linalg.svd(xy, full_matrices=False)
    low, high = np.quantile(xy @ axes.T, [.05, .95], axis=0)
    if min(high-low) < min(cfg.min_support_x, cfg.min_support_y):
        return GroundResult(empty, 'FLOOR_SUPPORT_TOO_NARROW', inlier_ratio=ratio)
    mask = roi & (np.abs(np.sum(points*normal, axis=1)+offset) <= cfg.removal_threshold)
    return GroundResult(mask, 'FLOOR_FOUND', normal, offset, ratio,
                        float(np.sqrt(np.mean(residuals[inliers]**2))))
