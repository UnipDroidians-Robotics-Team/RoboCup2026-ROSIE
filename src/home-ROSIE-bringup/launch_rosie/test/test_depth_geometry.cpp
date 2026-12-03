// Standalone tests of measured 3D evidence and the swept robot footprint.
#include "../src/depth_geometry.hpp"
#include <chrono>
#include <iostream>
#define CHECK(expr) do {if (!(expr)) {throw std::runtime_error(#expr);}} while (false)
using namespace rosie_depth;

// Existing geometry scenarios use a synthetic detector classifying every
// measured obstacle as static. Accelerate only the promotion duration here.
class StaticSceneMemory : public Memory {
public:
  explicit StaticSceneMemory(Settings s = {}) : Memory(test_settings(s)) {}
  static Settings test_settings(Settings s) {s.static_min_duration=.15; s.candidate_timeout=.75; return s;}
  bool update(const std::vector<Point> & obs, const std::vector<Point> & raw,
    Point origin, Point base, double stamp) {
    if (!Memory::update(obs,raw,origin,base,stamp)) {return false;}
    std::vector<ClassifiedPoint> labels;
    for (auto p : obs) {labels.push_back({p,1});}
    classify(labels,stamp);
    return true;
  }
};

int main()
{
  const Point camera{0.,0.,.775}, base{0.,0.,0.}, tabletop{1.025,.025,.775};
  const std::vector<Point> seen{tabletop};
  auto confirm=[&](auto & m,double t=1.) {
      for (int i=0;i<3;++i) {CHECK(m.update(seen,seen,camera,base,t+i*.1));}
      CHECK(m.points(true).size()==1);
    };
  {
    StaticSceneMemory m; confirm(m);
    // The camera continues seeing the floor; a table top in its blind spot is not cleared.
    for (int i=0;i<80;++i) {m.update({},{{2.,0.,0.}},camera,base,1.3+i*.1);}
    CHECK(m.points(true).size()==1);
    // Occluder BEFORE the remembered top also cannot clear it.
    for (int i=0;i<5;++i) {m.update({},{{.5,.012,.775}},camera,base,10.+i*.1);}
    CHECK(m.points(true).size()==1);
    // Missing returns are unknown, not free, even after minutes.
    m.update({}, {},camera,base,120.);
    CHECK(m.points(true).size()==1);
    // Real background at the SAME height, beyond the old surface, clears after 3 frames.
    Point background{2.05,.05,.775};
    for (int i=0;i<2;++i) {m.update({}, {background},camera,base,120.1+i*.1);}
    CHECK(m.points(true).size()==1);
    m.update({}, {background},camera,base,120.3);
    CHECK(m.points(true).empty());
  }
  {
    StaticSceneMemory m; confirm(m);
    // No footprint suppression when the robot moves onto remembered geometry.
    m.update({}, {},camera,tabletop,2.);
    CHECK(m.points(true).size()==1);
    CHECK(!trajectory_clear(m.points(true),{1.,0.,0.,0.},0.,.5,.23,.23,.05,.3,.3,1.5));
    m.prune({5.,0.,0.},3.);
    CHECK(m.points(true).empty());
  }
  {
    StaticSceneMemory m;
    m.update(seen,seen,camera,base,1.);
    CHECK(!m.update(seen,seen,camera,base,1.));
    CHECK(m.points(true).empty());
    m.update({}, {},camera,base,1.1);
    m.update(seen,seen,camera,base,1.2);
    CHECK(m.points(true).empty());
    m.prune(base,3.);
    CHECK(m.cells.empty());
    confirm(m,4.);
    // Foreground marks win over traversing free rays in a mixed-depth voxel.
    for (int i=0;i<5;++i) {m.update(seen,{{2.05,.05,.775}},camera,base,4.3+i*.1);}
    CHECK(m.points(true).size()==1);
  }
  {
    Settings cfg; cfg.max_cells=1; StaticSceneMemory m(cfg); confirm(m);
    m.update({{2.,0.,.8}}, {},camera,base,1.4);
    CHECK(m.overflow && m.points(true).size()==1);
    m.reset(); CHECK(!m.overflow && m.cells.empty());
  }
  {
    StaticSceneMemory m;
    // The origin can be far from odom zero; the camera is not the base pose.
    Point shifted_camera{10.,-3.,.775}, shifted_base{10.75,-3.,0.};
    std::vector<Point> p{{11.025,-2.975,.775}};
    for (int i=0;i<3;++i) {m.update(p,p,shifted_camera,shifted_base,1.+i*.1);}
    CHECK(m.points(true).size()==1);
  }
  {
    Memory m;
    const Point person{1.025,.425,1.225};
    // A stationary person stays collision-relevant but never permanent.
    // A table at a separate depth/voxel survives beside the same person.
    for (int i=0;i<61;++i) {
      const double t=1.+i*.1;
      m.update({tabletop,person},{tabletop,person},camera,base,t);
      m.classify({{tabletop,1},{person,2}},t);
    }
    CHECK(m.points(true).size()==1 && m.points(false).size()==2);
    CHECK(m.cells.at(m.key(tabletop)).confirmed);
    // Even a person box overlapping established furniture must not erase it.
    m.classify({{tabletop,2}},7.); // duplicate timestamp is ignored
    m.update({tabletop,person},{},camera,base,7.1);
    m.classify({{tabletop,2},{person,2}},7.1);
    m.update({}, {},camera,base,10.2);
    CHECK(m.points(false).size()==1 && m.points(true).size()==1);
    CHECK(m.cells.at(m.key(tabletop)).confirmed);
  }
  {
    Memory m;
    // A walking person leaves only bounded temporary history, not a wall.
    for (int i=0;i<40;++i) {
      const double t=1.+i*.1;
      Point walking{1.025,-.975+i*.05,1.225};
      m.update({walking},{walking},camera,base,t);
      m.classify({{walking,2}},t);
    }
    CHECK(m.points(true).empty() && !m.points(false).empty());
    m.update({}, {},camera,base,8.);
    CHECK(m.points(false).empty());
  }
  {
    Memory m;
    // Missing/stale detector: all depth still blocks immediately; none is
    // silently promoted to permanent memory by repetition alone.
    for (int i=0;i<51;++i) {m.update(seen,seen,camera,base,1.+i*.1);}
    CHECK(m.points(true).empty() && m.points(false).size()==1);
    m.update({}, {},camera,base,9.1);
    CHECK(m.cells.empty());
    // Late classifications cannot resurrect removed cells or a new occupant.
    m.classify({{tabletop,1}},5.9);
    CHECK(m.cells.empty());
    m.update(seen,seen,camera,base,10.);
    m.classify({{tabletop,1}},5.9);
    CHECK(m.cells.at(m.key(tabletop)).static_hits==0);
  }
  {
    Memory m;
    // Delayed labels use observation time. Replaying one result cannot promote.
    for (int i=0;i<31;++i) {
      const double t=1.+i*.1;
      m.update(seen,seen,camera,base,t);
      if (i>=3) {m.classify({{tabletop,1}},t-.3);}
    }
    CHECK(m.points(true).size()==1);
    Memory duplicate;
    duplicate.update(seen,seen,camera,base,1.);
    for (int i=0;i<50;++i) {duplicate.classify({{tabletop,1}},1.);}
    CHECK(duplicate.points(true).empty());
    // Person/unknown wins over static points inside the SAME voxel.
    Memory mixed;
    for (int i=0;i<31;++i) {
      double t=1.+i*.1;
      mixed.update(seen,seen,camera,base,t);
      mixed.classify({{tabletop,1},{tabletop,2},{tabletop,0}},t);
    }
    CHECK(mixed.points(true).empty());
    // A momentarily missed person cannot immediately become static.
    mixed.update(seen,seen,camera,base,4.1);
    mixed.classify({{tabletop,1}},4.1);
    CHECK(mixed.cells.at(mixed.key(tabletop)).static_hits==0);
  }
  {
    Pose pose{0.,0.,0.,0.};
    auto clear=[&](std::vector<Point> p,double v,double w) {
        return trajectory_clear(p,pose,v,w,.23,.23,.05,.3,.3,1.5);
      };
    CHECK(clear({{.7,0.,.75}},.16,0.));
    CHECK(!clear({{.33,0.,.75}},.16,0.));
    CHECK(clear({{.33,0.,.75}},-.16,0.));
    CHECK(!clear({{-.33,0.,.75}},-.16,0.));
    CHECK(!clear({{.30,0.,.75}},0.,1.)); // Corner sweeps into leg on pure rotation.
    CHECK(clear({{.7,0.,.75}},0.,1.));
    CHECK(!clear({{.1,0.,.75}},-.16,0.)); // No automatic escape through overlap.
    CHECK(clear({{.5,.5,.75}},.16,.1));
  }
  {
    // Representative input bound: 12k measured rays and a broad tabletop/wall.
    StaticSceneMemory m; std::vector<Point> raw,obstacles;
    for (int x=0;x<120;++x) {
      for (int y=0;y<100;++y) {
        raw.push_back({.5+x*.025,-1.5+y*.03,.75});
        if (x<80) {obstacles.push_back(raw.back());}
      }
    }
    const auto t=std::chrono::steady_clock::now();
    for (int i=0;i<8;++i) {m.update(obstacles,raw,camera,base,1.+i*.125);}
    const double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-t).count()/8.;
    CHECK(m.points(true).size()>100);
    std::cout << "Geometry update benchmark: " << ms << " ms/frame, " << raw.size() << " rays\n";
  }
  std::cout << "PASS: blind spots, occlusion, height-aware clearing, confirmation, bounded memory, "
    "overlap retention, shifted TF coordinates, forward/reverse/rotation braking.\n";
}
