#include <array>
#include <bitset>
#include <cassert>
#include <thread>

using obj_handle_t = unsigned;
enum { WMTPixelFormatInvalid, WMTLoadActionLoad, WMTLoadActionClear, WMTStoreActionStore,
       WMTStoreActionDontCare, WMTRenderCommandSetPSO };
struct wmtcmd_render_setpso { unsigned type, pso; };
struct WMTRenderPipelineInfo { struct { unsigned pixel_format, write_mask = 15; } colors[8]; };
namespace WMT {
template <class T> using Reference = T;
struct RenderPipelineState {
  unsigned handle = 0;
  explicit operator bool() const { return handle != 0; }
};
}
namespace dxmt {
enum TextureAllocationFlag { GpuPrivate, GpuManaged, Shared, NoTracking, ShaderReadonly };
}

#include "dxmt_attachment_trim.hpp"

using namespace dxmt;
struct Allocation {
  std::bitset<5> bits{1u << GpuPrivate};
  auto flags() const { return bits; }
};
struct View {
  Allocation *allocation;
  struct { unsigned mip_start = 0, array_start = 0, mip_end = 1, array_end = 1; } key;
};
struct Color {
  View *attachment = nullptr, *resolve_attachment = nullptr;
  unsigned level = 0, slice = 0, depth_plane = 0;
  unsigned load_action = WMTLoadActionLoad, store_action = WMTStoreActionStore;
};

struct CountingVariant : TrimVariant {
  using TrimVariant::TrimVariant;
  std::atomic<unsigned> submissions{0};
  mutable std::atomic<unsigned> creations{0};
  mutable CountingVariant *child = nullptr;
  bool busy = false;
  std::unique_ptr<TrimVariant> makeSecond() const override {
    assert(++creations == 1);
    auto result = std::make_unique<CountingVariant>(info, count, outputs);
    result->busy = busy;
    child = result.get();
    return result;
  }
  bool schedule() override {
    assert(requested.load() && !(requested.load() & outputs));
    ++submissions;
    return !busy;
  }
  void complete(unsigned handle) {
    assert(requested && !done);
    reduced.handle = handle;
    done.store(true, std::memory_order_release);
  }
};

struct Arena {
  std::vector<std::unique_ptr<AttachmentTrim::Batch>> batches;
  template<class T> T *allocate() {
    return batches.emplace_back(std::make_unique<T>()).get();
  }
};

struct Pass {
  Arena arena;
  std::array<Color, 8> colors;
  Color depth, stencil;
  Allocation allocations[9];
  View views[9]{};
  unsigned render_target_count = 4, render_target_width = 64, render_target_height = 64;
  unsigned render_target_array_length = 0, dsv_readonly_flags = 0;
  bool use_geometry = false, use_tessellation = false, use_emulated_so = false, use_visibility_result = false;
  struct { unsigned raster_sample_count = 1, color_formats[8]{}; } tile_barrier_pso_key;
  wmtcmd_render_setpso a{WMTRenderCommandSetPSO, 1}, b{WMTRenderCommandSetPSO, 2};
  std::shared_ptr<CountingVariant> x, y;
  AttachmentTrim trim;

  Pass(unsigned first = 1, unsigned second = 2, bool merge = false, unsigned n = 4)
      : render_target_count(n) {
    views[8].allocation = &allocations[8];
    WMTRenderPipelineInfo info{};
    for (unsigned i = 0; i < render_target_count; ++i) {
      views[i].allocation = &allocations[i];
      colors[i].attachment = &views[i];
      info.colors[i].pixel_format = tile_barrier_pso_key.color_formats[i] = 10 + i;
    }
    x = std::make_shared<CountingVariant>(info, render_target_count, first);
    y = std::make_shared<CountingVariant>(info, render_target_count, second);
    AttachmentTrim earlier;
    earlier.eligible = trim.eligible = true;
    auto &source = merge ? earlier : trim;
    ++source.pso_count;
    source.bind(arena, a, x);
    ++trim.pso_count;
    trim.bind(arena, b, y);
    if (merge)
      trim.merge(earlier);
  }

  bool fallback() {
    const auto old_a = a.pso, old_b = b.pso;
    return trim.finish(*this) == 0 && a.pso == old_a && b.pso == old_b;
  }

  void check(unsigned mask, unsigned a_pso, unsigned b_pso) {
    assert(trim.finish(*this) == mask && a.pso == a_pso && b.pso == b_pso);
    a.pso = 1;
    b.pso = 2;
  }

  void cached(unsigned first, unsigned second) {
    x->requested = first;
    y->requested = second;
    x->reduced.handle = 11;
    y->reduced.handle = 12;
    x->done = y->done = true;
  }
};

bool rejected(void (*change)(Pass &)) {
  Pass p(1, 6);
  change(p);
  if (!p.fallback() || p.x->requested || p.y->requested)
    return false;
  p.cached(8, 8);
  return p.fallback();
}

// A mask from the wrong encoder can still point to a valid pipeline. Distinct handles expose the mismatch.
void raceRequests() {
  Pass a, b;
  b.colors[2].load_action = WMTLoadActionClear;
  b.trim.binds[0].variant = a.x;
  b.trim.binds[1].variant = a.y;
  std::atomic<unsigned> started{0};
  auto encode = [&](Pass &p, bool clear) {
    ++started;
    while (started.load() < 2)
      std::this_thread::yield();
    unsigned omit = p.trim.finish(p);
    if (!omit) {
      assert(p.a.pso == 1 && p.b.pso == 2);
      while (!a.x->done.load() || !a.y->done.load())
        std::this_thread::yield();
      omit = p.trim.finish(p);
    }
    if (!omit) {
      assert(p.a.pso == 1 && p.b.pso == 2);
      assert(a.x->requested != a.y->requested || (clear && a.x->requested == 12));
    } else {
      assert((omit == 8 || (omit == 12 && !clear)) && p.a.pso == 100 + omit && p.b.pso == 200 + omit);
    }
  };
  std::thread other([&] { encode(b, true); });
  std::thread publish([&] {
    while (!a.x->requested.load() || !a.y->requested.load())
      std::this_thread::yield();
    a.x->reduced.handle = 100 + a.x->requested.load();
    a.x->done.store(true, std::memory_order_release);
    a.y->reduced.handle = 200 + a.y->requested.load();
    a.y->done.store(true, std::memory_order_release);
  });
  encode(a, false);
  other.join();
  publish.join();
  assert(a.x->submissions == 1 && a.y->submissions == 1);
}

void repeatedBinds() {
  Pass p;
  constexpr auto capacity = std::size(AttachmentTrim::Batch{}.commands);
  std::array<wmtcmd_render_setpso, 8 * capacity + 4> commands;
  AttachmentTrim earlier;
  earlier.eligible = true;
  for (unsigned i = 0; i < commands.size(); ++i) {
    const bool even = i % 2 == 0;
    auto &history = i < commands.size() / 2 ? earlier : p.trim;
    commands[i] = even ? p.a : p.b;
    ++history.pso_count;
    history.bind(p.arena, commands[i], even ? p.x : p.y);
  }
  auto *tail = p.trim.repeats;
  auto z = std::make_shared<CountingVariant>(p.x->info, 4, 1);
  wmtcmd_render_setpso c{WMTRenderCommandSetPSO, 3}, d = p.a, e = p.a;
  earlier.bind(p.arena, c, z);
  earlier.bind(p.arena, d, p.x);
  earlier.bind(p.arena, e, p.x);
  earlier.pso_count += 3;
  p.trim.merge(earlier);
  assert(tail && tail->count);
  const auto base = tail->base;
  auto firstIndex = tail->indices[0];
  tail->indices[0] = unsigned(-1);
  assert(p.fallback() && !p.x->submissions && !p.y->submissions && !z->submissions);
  tail->indices[0] = firstIndex;
  tail->base = size_t(-1);
  assert(p.fallback() && !p.x->submissions && !p.y->submissions && !z->submissions);
  tail->base = base;
  auto *batch = p.arena.batches.back().get();
  auto *previous = batch->previous;
  batch->previous = batch;
  assert(p.fallback() && !p.x->submissions && !p.y->submissions && !z->submissions);
  batch->previous = previous;
  const auto count = batch->count;
  batch->count = 0;
  assert(p.fallback());
  batch->count = capacity + 1;
  assert(p.fallback());
  batch->count = count;
  ++e.pso;
  assert(p.fallback() && !p.x->submissions && !p.y->submissions && !z->submissions);
  --e.pso;
  assert(p.fallback() && p.x->submissions == 1 && p.y->submissions == 1 && z->submissions == 1);
  z->reduced.handle = 13;
  z->done = true;
  p.cached(12, 12);
  auto *saved = tail->commands[0];
  tail->commands[0] = nullptr;
  assert(p.fallback());
  tail->commands[0] = saved;
  auto &stale = commands[2 * capacity - 1];
  stale.type = 0;
  assert(p.fallback());
  for (unsigned i = 0; i < commands.size(); ++i)
    assert(commands[i].pso == 1 + i % 2);
  assert(c.pso == 3 && d.pso == 1 && e.pso == 1);
  stale.type = WMTRenderCommandSetPSO;
  p.x.reset();
  p.y.reset();
  z.reset();
  assert(p.trim.finish(p) == 12);
  assert(p.a.pso == 11 && p.b.pso == 12);
  assert(c.pso == 13 && d.pso == 11 && e.pso == 11);
  for (unsigned i = 0; i < commands.size(); ++i)
    assert(commands[i].pso == 11 + i % 2);
}

void bindHints() {
  constexpr unsigned count = 137;
  Pass source;
  std::array<std::shared_ptr<CountingVariant>, count> pipelines;
  for (unsigned i = 0; i < count; ++i) {
    auto &v = pipelines[i];
    v = std::make_shared<CountingVariant>(source.x->info, 4, 3);
    v->requested = 12;
    v->reduced.handle = 1000 + i;
    v->done = true;
  }
  auto encode = [&](unsigned start, bool check_reuse) {
    Pass p;
    p.cached(12, 12);
    std::array<wmtcmd_render_setpso, count * 19> commands;
    AttachmentTrim earlier;
    earlier.eligible = true;
    for (unsigned i = 0; i < commands.size(); ++i) {
      const auto id = (i + start) % count;
      commands[i] = {WMTRenderCommandSetPSO, 20 + id};
      auto &history = !check_reuse && i < commands.size() / 2 ? earlier : p.trim;
      ++history.pso_count;
      history.bind(p.arena, commands[i], pipelines[id]);
    }
    if (check_reuse)
      assert(p.trim.binds.size() == count + 2);
    else
      p.trim.merge(earlier);
    // Another encoder can replace the hint with an index that belongs to a different pipeline here.
    pipelines[start]->last_bind = 0;
    auto first = commands.front(), last = commands.back();
    p.trim.bind(p.arena, first, pipelines[start]);
    pipelines[(start + count - 1) % count]->last_bind = size_t(-1);
    p.trim.bind(p.arena, last, pipelines[(start + count - 1) % count]);
    p.trim.pso_count += 2;
    ++commands.back().pso;
    assert(p.fallback() && commands.front().pso == 20 + start);
    --commands.back().pso;
    assert(p.trim.finish(p) == 12 && first.pso == 1000 + start);
    assert(last.pso == 1000 + (start + count - 1) % count);
    for (unsigned i = 0; i < commands.size(); ++i)
      assert(commands[i].pso == 1000 + (i + start) % count);
  };
  encode(0, true);
  std::thread a(encode, 17, false);
  encode(95, false);
  a.join();
}

void mergedHistories() {
  Pass p;
  p.cached(12, 12);
  std::array<AttachmentTrim, 4> histories;
  std::array<std::shared_ptr<CountingVariant>, 4> variants;
  std::array<std::array<wmtcmd_render_setpso, 131>, 4> commands;
  std::array<wmtcmd_render_setpso, 4> late;
  for (unsigned i = 0; i < histories.size(); ++i) {
    auto &v = variants[i];
    v = std::make_shared<CountingVariant>(p.x->info, 4, 3);
    v->requested = 12;
    v->reduced.handle = 100 + i;
    v->done = true;
    auto &history = histories[i];
    history.eligible = true;
    for (auto &cmd : commands[i]) {
      cmd = {WMTRenderCommandSetPSO, 50 + i};
      ++history.pso_count;
      history.bind(p.arena, cmd, v);
    }
  }
  histories[1].merge(histories[0]);
  histories[3].merge(histories[2]);
  histories[3].merge(histories[1]);
  p.trim.merge(histories[3]);
  for (unsigned i = 0; i < histories.size(); ++i) {
    late[i] = commands[i].front();
    ++p.trim.pso_count;
    p.trim.bind(p.arena, late[i], variants[i]);
    variants[i].reset();
  }
  ++commands[2][85].pso;
  assert(p.fallback());
  --commands[2][85].pso;
  for (unsigned i = 0; i < histories.size(); ++i) {
    for (auto &cmd : commands[i])
      assert(cmd.pso == 50 + i);
    assert(late[i].pso == 50 + i);
  }
  assert(p.trim.finish(p) == 12);
  for (unsigned i = 0; i < histories.size(); ++i) {
    for (auto &cmd : commands[i])
      assert(cmd.pso == 100 + i);
    assert(late[i].pso == 100 + i);
  }
}

void busyWorkers() {
  Pass p;
  p.x->busy = true;
  assert(p.fallback() && p.x->submissions == 1 && p.y->submissions == 0);
  assert(!p.x->requested && !p.y->requested);
  p.colors[2].load_action = WMTLoadActionClear;
  p.x->busy = false;
  p.y->busy = true;
  assert(p.fallback() && p.x->requested == 8 && !p.y->requested);
  assert(p.fallback() && p.x->submissions == 2 && p.y->submissions == 2);
  p.x->reduced.handle = 11;
  p.x->done = true;
  p.y->busy = false;
  assert(p.fallback() && p.y->requested == 8);
  assert(p.x->submissions == 2 && p.y->submissions == 3);
  p.y->reduced.handle = 12;
  p.y->done = true;
  p.colors[2].load_action = WMTLoadActionLoad;
  assert(p.trim.finish(p) == 8 && p.a.pso == 11 && p.b.pso == 12);
  assert(p.x->child->requested == 12 && p.y->child->requested == 12);
}

void concurrentRetry() {
  struct Deferred final : CountingVariant {
    using CountingVariant::CountingVariant;
    std::atomic<bool> reserved{false}, release{false};
    bool schedule() override {
      if (reserved.exchange(true))
        return true;
      while (!release.load())
        std::this_thread::yield();
      return false;
    }
  };
  Pass a, b;
  auto x = std::make_shared<Deferred>(a.x->info, 4, 1);
  a.trim.binds[0].variant = b.trim.binds[0].variant = x;
  b.trim.binds[1].variant = a.y;
  b.colors[2].load_action = WMTLoadActionClear;
  std::thread first([&] { assert(a.fallback()); });
  while (!x->reserved.load())
    std::this_thread::yield();
  // Only the encoder that reserved this mask can cancel the request.
  assert(b.fallback() && x->requested == 12 && !a.y->requested);
  x->release = true;
  first.join();
  assert(!x->requested && !a.y->requested);
  assert(b.fallback() && x->requested == 8 && a.y->requested == 8);
  x->reduced.handle = 11;
  a.y->reduced.handle = 12;
  x->done = a.y->done = true;
  assert(a.trim.finish(a) == 8 && a.a.pso == 11 && a.b.pso == 12);
  assert(b.trim.finish(b) == 8 && b.a.pso == 11 && b.b.pso == 12);
}

// A folded clear can change the safe layout even when the draws stay the same.
void layoutOrder(bool clearFirst) {
  Pass p(1, 1, true, 5);
  const unsigned first = clearFirst ? 0x16 : 0x1e;
  const unsigned second = clearFirst ? 0x1e : 0x16;
  auto select = [&](bool clear) {
    p.colors[3].load_action = clear ? WMTLoadActionClear : WMTLoadActionLoad;
  };
  select(clearFirst);
  assert(p.fallback() && p.x->requested == first && p.y->requested == first);
  select(!clearFirst);
  assert(p.fallback() && !p.x->child && !p.y->child);
  p.x->complete(11);
  p.y->complete(12);
  select(clearFirst);
  p.check(first, 11, 12);
  assert(!p.x->creations && !p.y->creations);
  select(!clearFirst);
  auto pending = [&] {
    if (clearFirst)
      p.check(first, 11, 12);
    else
      assert(p.fallback());
  };
  pending();
  assert(p.x->child->requested == second && p.y->child->requested == second);
  p.x->child->complete(21);
  p.y->child->reduced.handle = 22;
  pending();
  p.y->child->complete(22);
  p.check(second, 21, 22);
  select(clearFirst);
  p.check(first, 11, 12);
  select(!clearFirst);
  p.check(second, 21, 22);
  p.colors[1].load_action = WMTLoadActionClear;
  assert(p.fallback());
  for (auto &v : {p.x, p.y}) {
    assert(v->submissions == 1 && v->creations == 1);
    assert(v->child->submissions == 1 && !v->child->creations);
  }
}

void partialLayouts() {
  Pass different;
  different.cached(4, 8);
  assert(different.fallback());
  assert(different.x->child->requested == 12 && different.y->child->requested == 12);
  different.x->child->complete(21);
  assert(different.fallback());
  different.y->child->complete(22);
  different.check(12, 21, 22);

  // Either slot is safe. Both pipelines must omit the same one.
  Pass full;
  full.cached(4, 12);
  assert(full.x->request(8));
  full.x->child->complete(21);
  assert(full.fallback() && full.y->child);
  const auto shared = full.y->child->requested.load();
  assert(shared == 4 || shared == 8);
  full.y->child->complete(22);
  full.check(shared, shared == 4 ? 11 : 21, 22);
  assert(full.x->creations == 1 && !full.x->child->creations);

  Pass delayed;
  delayed.cached(4, 4);
  delayed.x->busy = true;
  delayed.check(4, 11, 12);
  assert(delayed.x->child && !delayed.x->child->requested && !delayed.y->child);
  delayed.x->child->busy = false;
  delayed.check(4, 11, 12);
  assert(delayed.x->child->requested == 12 && delayed.y->child->requested == 12);
  delayed.x->child->complete(0);
  delayed.y->child->complete(22);
  delayed.check(4, 11, 12);
  assert(delayed.x->creations == 1 && delayed.x->child->submissions == 2);
}

void repeatedLayouts() {
  Pass p;
  p.cached(12, 8);
  AttachmentTrim earlier;
  earlier.eligible = true;
  std::array<wmtcmd_render_setpso, 140> commands;
  for (unsigned i = 0; i < commands.size(); ++i) {
    auto &history = i < commands.size() / 2 ? earlier : p.trim;
    commands[i] = i % 2 ? p.b : p.a;
    ++history.pso_count;
    history.bind(p.arena, commands[i], i % 2 ? p.y : p.x);
  }
  p.trim.merge(earlier);
  ++commands.back().pso;
  assert(p.fallback() && !p.x->child && !p.y->child);
  --commands.back().pso;
  assert(p.fallback() && !p.x->child && p.y->child->requested == 12);
  p.y->child->complete(22);
  ++commands[63].pso;
  assert(p.fallback());
  --commands[63].pso;
  for (unsigned i = 0; i < commands.size(); ++i)
    assert(commands[i].pso == 1 + i % 2);
  p.x.reset();
  p.y.reset();
  assert(p.trim.finish(p) == 12 && p.a.pso == 11 && p.b.pso == 22);
  for (unsigned i = 0; i < commands.size(); ++i)
    assert(commands[i].pso == (i % 2 ? 22u : 11u));
}

void raceSecond() {
  Pass shared;
  shared.cached(4, 4);
  std::atomic<unsigned> started{0};
  auto encode = [&](bool clear) {
    Pass local;
    local.trim.binds[0].variant = shared.x;
    local.trim.binds[1].variant = shared.y;
    if (clear)
      local.colors[2].load_action = WMTLoadActionClear;
    ++started;
    while (started.load() < 2)
      std::this_thread::yield();
    if (clear)
      assert(local.fallback());
    else
      local.check(4, 11, 12);
  };
  std::thread other(encode, true);
  encode(false);
  other.join();
  assert(shared.x->creations == 1 && shared.y->creations == 1);
  auto *x = shared.x->child, *y = shared.y->child;
  assert(x->submissions == 1 && y->submissions == 1);
  const unsigned mask = x->requested;
  assert((mask == 8 || mask == 12) && y->requested == mask);
  x->complete(21);
  y->complete(22);
  if (mask == 8)
    shared.colors[2].load_action = WMTLoadActionClear;
  shared.check(mask, 21, 22);
}

int main() {
  layoutOrder(false);
  layoutOrder(true);
  partialLayouts();
  repeatedLayouts();
  busyWorkers();
  concurrentRetry();
  repeatedBinds();
  bindHints();
  mergedHistories();
  for (unsigned i = 0; i < 32; ++i) {
    raceRequests();
    raceSecond();
  }
  WMTRenderPipelineInfo info{};
  for (unsigned enabled = 0; enabled < 256; ++enabled) {
    for (unsigned i = 0; i < 8; ++i)
      info.colors[i].write_mask = (enabled & (1u << i)) ? 1u << (i % 4) : 0;
    for (unsigned declared = 0; declared < 256; ++declared)
      assert(writableColorMask(info, 8, declared) == (declared & enabled));
  }

  for (unsigned n = 1; n <= 8; ++n) {
    unsigned all = (1u << n) - 1;
    for (bool merge : {false, true}) {
      for (unsigned x = 0; x <= all; ++x) {
        for (unsigned y = 0; y <= all; ++y) {
          Pass p(x, y, merge, n);
          p.depth.attachment = &p.views[8];
          p.use_visibility_result = true;
          const unsigned omitted = all & ~(x | y);
          assert(p.fallback());
          assert(p.x->requested == omitted && p.y->requested == omitted);
          if (!omitted)
            continue;
          p.x->reduced.handle = 11;
          p.x->done = true;
          assert(p.fallback());
          p.y->reduced.handle = 12;
          assert(p.fallback());
          p.y->done = true;
          p.x.reset();  // Only the pass keeps the replacements alive until Metal reads the commands.
          p.y.reset();
          assert(p.trim.finish(p) == omitted && p.a.pso == 11 && p.b.pso == 12);
        }
      }
    }
  }

  assert(rejected([](Pass &p) { p.colors[1].attachment = nullptr; }));
  assert(rejected([](Pass &p) { p.colors[3].attachment = nullptr; }));
  assert(rejected([](Pass &p) { p.colors[4].attachment = &p.views[1]; }));
  assert(rejected([](Pass &p) { p.views[3].allocation = p.views[0].allocation; }));
  assert(rejected([](Pass &p) { p.depth.attachment = &p.views[3]; }));
  assert(rejected([](Pass &p) { p.stencil.attachment = &p.views[3]; }));
  assert(rejected([](Pass &p) { p.colors[3].resolve_attachment = &p.views[1]; }));
  assert(rejected([](Pass &p) { p.colors[3].load_action = WMTLoadActionClear; }));
  assert(rejected([](Pass &p) { p.colors[3].store_action = WMTStoreActionDontCare; }));
  assert(rejected([](Pass &p) { p.allocations[3].bits.reset(GpuPrivate); }));
  for (auto flag : {GpuManaged, Shared, NoTracking, ShaderReadonly}) {
    Pass p(1, 6);
    p.allocations[3].bits.set(flag);
    assert(p.fallback() && !p.x->requested);
  }
  assert(rejected([](Pass &p) { p.colors[3].slice = 1; }));
  assert(rejected([](Pass &p) { p.colors[3].level = 1; }));
  assert(rejected([](Pass &p) { p.colors[3].depth_plane = 1; }));
  assert(rejected([](Pass &p) { p.views[3].key.mip_end = 2; }));
  assert(rejected([](Pass &p) { p.views[3].key.array_end = 2; }));
  assert(rejected([](Pass &p) { ++p.trim.pso_count; }));
  assert(rejected([](Pass &p) { p.b.type = 0; }));
  assert(rejected([](Pass &p) { p.b.pso = 99; }));
  assert(rejected([](Pass &p) { p.trim.bind(p.arena, p.b, nullptr); }));
  assert(rejected([](Pass &p) { ++p.tile_barrier_pso_key.color_formats[2]; }));
  assert(rejected([](Pass &p) { p.tile_barrier_pso_key.raster_sample_count = 4; }));
  assert(rejected([](Pass &p) { p.render_target_count = 9; }));
  assert(rejected([](Pass &p) { p.render_target_width = 0; }));
  assert(rejected([](Pass &p) { p.render_target_array_length = 2; }));
  assert(rejected([](Pass &p) { p.use_tessellation = true; }));
  assert(rejected([](Pass &p) { p.use_geometry = true; }));
  assert(rejected([](Pass &p) { p.use_emulated_so = true; }));
  assert(rejected([](Pass &p) { AttachmentTrim ineligible; p.trim.merge(ineligible); }));

  Pass empty(0, 0);
  assert(empty.fallback() && !empty.x->requested);
  Pass outOfBounds(1, 16);
  assert(outOfBounds.fallback() && !outOfBounds.y->requested);

  Pass failed;
  failed.x->requested = failed.y->requested = 12;
  failed.x->reduced.handle = 11;
  failed.x->done = failed.y->done = true;
  assert(failed.fallback());
}
