// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace rosie_depth
{
struct Point {double x, y, z;};
struct Pose {double x, y, z, yaw;};
struct Key
{
  int x, y, z;
  bool operator==(const Key & b) const {return x == b.x && y == b.y && z == b.z;}
};
struct Hash
{
  size_t operator()(const Key & k) const
  {
    return (static_cast<uint64_t>(static_cast<uint32_t>(k.x))*73856093ULL) ^
           (static_cast<uint64_t>(static_cast<uint32_t>(k.y))*19349663ULL) ^
           (static_cast<uint64_t>(static_cast<uint32_t>(k.z))*83492791ULL);
  }
};
struct Cell {
  double last_seen, first_seen{0.}, last_classified{-1.}, static_since{-1.}, person_until{-1.};
  int hits{1}, misses{0}, static_hits{0};
  bool confirmed{false};
};
struct ClassifiedPoint {Point point; int label;}; // 0 unknown, 1 static eligible, 2 person
struct Settings
{
  double voxel{.05}, radius{3.0}, candidate_timeout{3.0}, max_gap{.6}, clear_margin{.10};
  double static_min_duration{2.0}, classification_max_gap{1.2};
  int confirmations{3}, clear_confirmations{3};
  size_t max_cells{60000};
};

// Sparse, bounded odom-frame memory. There is deliberately NO age-based expiry
// for confirmed nearby geometry. Only measured 3D free rays remove it.
class Memory
{
public:
  explicit Memory(Settings settings = {}) : cfg(settings)
  {
    if (!std::isfinite(cfg.voxel) || cfg.voxel < .02 || cfg.voxel > .2 ||
      !std::isfinite(cfg.radius) || cfg.radius < 1. || cfg.radius > 6. ||
      cfg.confirmations < 2 || cfg.clear_confirmations < 2 || cfg.max_cells == 0 ||
      !std::isfinite(cfg.max_gap) || cfg.max_gap <= 0 ||
      !std::isfinite(cfg.candidate_timeout) || cfg.candidate_timeout <= 0 ||
      !std::isfinite(cfg.static_min_duration) || cfg.static_min_duration < 0 ||
      !std::isfinite(cfg.classification_max_gap) || cfg.classification_max_gap <= 0 ||
      !std::isfinite(cfg.clear_margin) || cfg.clear_margin < cfg.voxel)
    {throw std::invalid_argument("Invalid depth memory settings");}
  }

  static bool finite(Point p)
  {return std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z) &&
      std::abs(p.x) < 1e5 && std::abs(p.y) < 1e5 && std::abs(p.z) < 1e5;}
  Key key(Point p) const
  {return {static_cast<int>(std::floor(p.x/cfg.voxel)),
      static_cast<int>(std::floor(p.y/cfg.voxel)), static_cast<int>(std::floor(p.z/cfg.voxel))};}
  Point center(Key k) const
  {return {(k.x+.5)*cfg.voxel, (k.y+.5)*cfg.voxel, (k.z+.5)*cfg.voxel};}

  void reset() {cells.clear(); last_stamp = -1.; overflow = false; cleared = 0;}
  void prune(Point base, double now)
  {
    for (auto it = cells.begin(); it != cells.end();) {
      const auto p = center(it->first);
      if (std::hypot(p.x-base.x, p.y-base.y) > cfg.radius ||
        (!it->second.confirmed && now-it->second.last_seen > cfg.candidate_timeout))
      {it = cells.erase(it);} else {++it;}
    }
  }

  bool update(const std::vector<Point> & obstacles, const std::vector<Point> & raw,
    Point origin, Point base, double stamp)
  {
    if (!finite(origin) || !finite(base) || !std::isfinite(stamp) || stamp <= last_stamp) {
      return false;
    }
    prune(base, stamp);
    std::unordered_set<Key, Hash> observed, free;
    for (const auto & p : obstacles) {
      if (finite(p) && std::hypot(p.x-base.x, p.y-base.y) <= cfg.radius) {observed.insert(key(p));}
    }
    // A real ray ends BEFORE its measured surface. No-return pixels, LiDAR
    // rays at another height and missing images never create free evidence.
    for (const auto & p : raw) {
      if (finite(p)) {trace(origin, p, free);}
    }
    cleared = 0;
    for (auto it = cells.begin(); it != cells.end();) {
      auto & cell = it->second;
      if (!observed.count(it->first)) {
        cell.misses = free.count(it->first) && stamp-last_stamp <= cfg.max_gap ? cell.misses+1 : 0;
        if (!cell.confirmed) {cell.hits = 0;}
        if (cell.misses >= cfg.clear_confirmations) {it = cells.erase(it); ++cleared; continue;}
      }
      ++it;
    }
    for (const auto & k : observed) {
      auto it = cells.find(k);
      if (it == cells.end()) {
        if (cells.size() >= cfg.max_cells) {overflow = true; continue;}
        Cell cell{stamp}; cell.first_seen=stamp;
        cells.emplace(k, cell);
      } else {
        auto & c = it->second;
        if (stamp-c.last_seen > cfg.max_gap) {c.static_hits=0; c.static_since=-1.;}
        c.hits = stamp-c.last_seen <= cfg.max_gap ? std::min(c.hits+1, cfg.confirmations) : 1;
        c.last_seen = stamp; c.misses = 0;
      }
    }
    last_stamp = stamp;
    return true;
  }

  // Delayed detector results refer to HISTORICAL measured points transformed
  // with their original TF. They can promote a live candidate, never insert or
  // delete cells. In particular, a box over a table cannot erase that table.
  void classify(const std::vector<ClassifiedPoint> & points, double stamp)
  {
    std::unordered_map<Key,int,Hash> labels;
    for (const auto & p : points) {
      if (!finite(p.point) || p.label<0 || p.label>2) {continue;}
      auto result=labels.emplace(key(p.point),p.label);
      if (!result.second) {
        auto & old=result.first->second;
        if (p.label==2 || (p.label==0 && old!=2)) {old=p.label;}
      }
    }
    for (const auto & item : labels) {
      auto it=cells.find(item.first);
      if (it==cells.end()) {continue;}
      auto & c=it->second;
      if (stamp<c.first_seen-1e-6 || stamp>c.last_seen+1e-6 || stamp<=c.last_classified) {continue;}
      const double gap=stamp-c.last_classified;
      c.last_classified=stamp;
      if (item.second!=1) {
        c.static_hits=0; c.static_since=-1.;
        if (item.second==2) {c.person_until=stamp+cfg.candidate_timeout;}
        continue;
      }
      if (stamp<=c.person_until) {continue;}
      if (gap>cfg.classification_max_gap || c.static_hits==0) {
        c.static_since=stamp; c.static_hits=0;
      }
      ++c.static_hits;
      if (c.static_hits>=cfg.confirmations && stamp-c.static_since>=cfg.static_min_duration) {
        c.confirmed=true;
      }
    }
  }

  std::vector<Point> points(bool confirmed_only) const
  {
    std::vector<Point> out;
    for (const auto & kv : cells) {
      if (!confirmed_only || kv.second.confirmed) {out.push_back(center(kv.first));}
    }
    return out;
  }
  Settings cfg;
  std::unordered_map<Key, Cell, Hash> cells;
  double last_stamp{-1.};
  bool overflow{false};  // Latched: never silently drop protection on saturation.
  size_t cleared{0};

private:
  void trace(Point o, Point p, std::unordered_set<Key, Hash> & free) const
  {
    const double d[3] = {p.x-o.x, p.y-o.y, p.z-o.z};
    const double length = std::sqrt(d[0]*d[0]+d[1]*d[1]+d[2]*d[2]);
    if (length <= cfg.clear_margin || length > 10.) {return;}
    const double end = 1.-cfg.clear_margin/length;
    Key k = key(o);
    int * coords[3] = {&k.x, &k.y, &k.z};
    const double start[3] = {o.x, o.y, o.z};
    double next[3], delta[3]; int step[3];
    for (int i=0; i<3; ++i) {
      step[i] = d[i] > 0 ? 1 : -1;
      if (std::abs(d[i]) < 1e-12) {next[i] = delta[i] = std::numeric_limits<double>::infinity();}
      else {
        next[i] = ((*coords[i]+(step[i]>0 ? 1 : 0))*cfg.voxel-start[i])/d[i];
        delta[i] = cfg.voxel/std::abs(d[i]);
      }
    }
    for (int iterations=0; iterations<2000; ++iterations) {
      const double t = std::min({next[0], next[1], next[2]});
      // Clear only fully traversed cells, not the shortened ray's last cell.
      if (t >= end) {break;}
      if (cells.count(k)) {free.insert(k);}
      // Step tied axes together: merely touching a cell corner is NOT evidence.
      for (int i=0; i<3; ++i) {
        if (next[i] <= t+1e-12) {*coords[i] += step[i]; next[i] += delta[i];}
      }
    }
  }
};

inline bool inside_body(Point p, Pose base, double half_x, double half_y)
{
  const double dx=p.x-base.x, dy=p.y-base.y;
  const double x=std::cos(base.yaw)*dx+std::sin(base.yaw)*dy;
  const double y=-std::sin(base.yaw)*dx+std::cos(base.yaw)*dy;
  return std::abs(x) <= half_x && std::abs(y) <= half_y;
}

// Predict the swept rectangle including voxel extent, reaction time and braking.
// This gate may only reduce the requested twist, never invent an escape motion.
inline bool trajectory_clear(const std::vector<Point> & points, Pose pose, double v, double w,
  double half_x, double half_y, double voxel, double reaction, double decel, double angular_decel)
{
  const double padding=voxel*std::sqrt(2.)/2.;
  const double horizon=reaction+std::max(std::abs(v)/decel, std::abs(w)/angular_decel);
  const int steps=std::max(1, static_cast<int>(std::ceil(horizon/.025)));
  // Bound inter-sample corner movement, so a thin leg cannot fit between samples.
  const double swept_padding=(std::abs(v)+std::abs(w)*std::hypot(half_x,half_y))*horizon/steps;
  for (int i=0; i<=steps; ++i) {
    const double t=horizon*i/steps;
    Pose predicted=pose;
    if (std::abs(w) < 1e-6) {
      predicted.x+=v*t*std::cos(pose.yaw); predicted.y+=v*t*std::sin(pose.yaw);
    } else {
      predicted.x+=v/w*(std::sin(pose.yaw+w*t)-std::sin(pose.yaw));
      predicted.y-=v/w*(std::cos(pose.yaw+w*t)-std::cos(pose.yaw));
    }
    predicted.yaw+=w*t;
    for (const auto & p : points) {
      if (inside_body(p, predicted, half_x+padding+swept_padding, half_y+padding+swept_padding)) {
        return false;
      }
    }
  }
  return true;
}
}  // namespace rosie_depth
