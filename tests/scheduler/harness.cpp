#include "dxmt_tasks.hpp"
#include <array>
#include <deque>
#include <iostream>
#include <limits>
#include <memory>
#include <stdexcept>

namespace scheduler_test {
struct Task {
  uint64_t id;
  std::vector<Task *> dependencies;
  std::atomic_bool done{false};
  uint64_t value = 0;
  bool gated = false;
};
std::atomic_uint64_t active{0}, peak{0}, completed{0}, failures{0};
std::mutex gate_mutex;
std::condition_variable gate_condition;
bool gate_open = false;
int expected_priority = THREAD_PRIORITY_NORMAL;
std::atomic_bool record_order{false};
std::mutex finished_mutex;
std::vector<uint64_t> finished;
}

namespace dxmt {
template <> struct task_trait<scheduler_test::Task *> {
  using Task = scheduler_test::Task;
  Task *run_task(Task *task) {
    using namespace scheduler_test;
    if (assigned_priority != expected_priority) failures.fetch_add(1);
    for (auto *dependency : task->dependencies) {
      if (!dependency->done.load()) return dependency;
    }
    auto count = active.fetch_add(1) + 1;
    auto previous = peak.load();
    while (previous < count && !peak.compare_exchange_weak(previous, count)) {}
    if (task->gated) {
      std::unique_lock lock(gate_mutex);
      gate_condition.wait(lock, [] { return gate_open; });
    }
    task->value = task->id + 1;
    for (auto *dependency : task->dependencies) task->value += dependency->value;
    std::this_thread::yield();
    active.fetch_sub(1);
    return task;
  }
  bool get_done(Task *task) { return task->done.load(); }
  void set_done(Task *task) {
    if (task->done.exchange(true)) scheduler_test::failures.fetch_add(1);
    if (scheduler_test::record_order.load()) {
      std::lock_guard lock(scheduler_test::finished_mutex);
      scheduler_test::finished.push_back(task->id);
    }
    scheduler_test::completed.fetch_add(1);
  }
};
}

void require(bool condition, const char *message) {
  if (!condition) throw std::runtime_error(message);
}

template <class Predicate>
void wait_for(Predicate predicate, const char *message) {
  auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
  while (!predicate()) {
    if (std::chrono::steady_clock::now() >= deadline) {
      std::cerr << "FAIL: " << message << std::endl;
      std::_Exit(1); // Avoid hanging shutdown if a bounded-worker test deadlocks.
    }
    std::this_thread::yield();
  }
}

void run_case(uint64_t requested, uint32_t hardware, uint64_t expected_cap, int priority) {
  using namespace scheduler_test;
  require(alive_threads.load() == 0, "previous scheduler must join workers");
  hardware_threads = hardware;
  created_threads = 0;
  priority_calls = 0;
  active = peak = completed = failures = 0;
  expected_priority = priority;
  gate_open = false;
  std::deque<Task> blockers;
  std::deque<Task> graph;
  constexpr uint64_t graph_count = 512;
  constexpr uint64_t queued_blockers = 48;
  for (uint64_t i = 0; i < expected_cap + queued_blockers; ++i) {
    blockers.emplace_back();
    blockers.back().id = i;
    blockers.back().gated = true;
  }
  for (uint64_t i = 0; i < graph_count; ++i) {
    graph.emplace_back();
    auto &task = graph.back();
    task.id = i;
    if (i > 0) task.dependencies.push_back(&graph[(i - 1) / 2]);
    if (i > 3) task.dependencies.push_back(&graph[i - 3]);
  }

  {
    dxmt::task_scheduler<Task *> scheduler(requested, priority);
    for (uint64_t i = 0; i < expected_cap; ++i) {
      scheduler.submit(&blockers[i]);
      wait_for([&] { return active.load() == i + 1; }, "pool should grow to configured capacity");
    }
    require(created_threads.load() == expected_cap, "pool must reach configured capacity");
    for (uint64_t i = expected_cap; i < blockers.size(); ++i) scheduler.submit(&blockers[i]);
    require(created_threads.load() == expected_cap, "queue pressure must not exceed worker cap");
    // Reverse submission gives blocked continuations and fan-out before roots.
    for (auto it = graph.rbegin(); it != graph.rend(); ++it) scheduler.submit(&*it);
    require(scheduler.get_running_threads() <= expected_cap, "reported concurrency exceeds cap");
    {
      std::lock_guard lock(gate_mutex);
      gate_open = true;
    }
    gate_condition.notify_all();
    wait_for([&] { return completed.load() == blockers.size() + graph.size(); }, "all dependencies and continuations must finish");
    require(peak.load() <= expected_cap, "actual task concurrency exceeds cap");
    require(failures.load() == 0, "duplicate completion or wrong priority");
    for (const auto &task : graph) {
      uint64_t expected_value = task.id + 1;
      for (auto *dependency : task.dependencies) expected_value += dependency->value;
      require(task.done.load() && task.value == expected_value, "dependency results must be available before dependent runs");
    }
    wait_for([&] { return scheduler.get_running_threads() == 0; }, "workers must become idle");
  }
  require(alive_threads.load() == 0, "destructor must join all workers");
  require(priority_calls.load() == created_threads.load(), "each worker must apply configured priority once");
  std::cout << "PASS: requested=" << requested << " hardware=" << hardware
            << " cap=" << expected_cap << " priority=" << priority
            << " completed=" << completed.load() << std::endl;
}

// The FEX engine's patches/dxmt-async-pipelines-waits.patch adds expedite() and
// patches/dxmt-attachment-trim.patch adds try_submit_if_idle(); the other engine's scheduler
// has neither.
template <typename Scheduler>
concept Expedites = requires(Scheduler &scheduler, scheduler_test::Task *task) { scheduler.expedite(task); };
template <typename Scheduler>
concept SubmitsWhenIdle = requires(Scheduler &scheduler, scheduler_test::Task *task) { scheduler.try_submit_if_idle(task, scheduler); };

template <typename Scheduler>
void test_contended_submission(Scheduler &locked) {
  using namespace scheduler_test;
  Task first{}, second{};
  Scheduler other(1, THREAD_PRIORITY_NORMAL);
  std::atomic_bool finished{false};
  bool accepted = false;
  std::thread submitter([&] {
    accepted = locked.try_submit_if_idle(&first, other) || other.try_submit_if_idle(&second, locked);
    finished = true;
  });
  wait_for([&] { return finished.load(); }, "optional submission waited for a scheduler lock");
  submitter.join();
  if (accepted) {
    std::cerr << "FAIL: a busy scheduler accepted optional work" << std::endl;
    std::_Exit(1);
  }
}

template <typename Scheduler>
void test_contended_submission_if_present(Scheduler &locked) {
  if constexpr (SubmitsWhenIdle<Scheduler>) test_contended_submission(locked);
}

void test_shutdown_handoff(bool check_contention = false) {
  using namespace scheduler_test;
  require(alive_threads.load() == 0, "shutdown test must start without workers");
  handoff_enabled = true;
  auto scheduler = std::make_unique<dxmt::task_scheduler<Task *>>(1, THREAD_PRIORITY_NORMAL);
  wait_for([] { return handoff_ready.load(); }, "worker must reach predicate-to-wait handoff");
  // The worker still holds the queue lock here. A busy task alone cannot expose a lock wait.
  if (check_contention) test_contended_submission_if_present(*scheduler);
  std::thread destroyer([&] { scheduler.reset(); });
  // With the fix, shutdown first tries to lock the worker mutex and blocks.
  // Without it, notify_all runs before the worker can start waiting. Both
  // paths publish an explicit handshake, so there is no scheduling guess.
  wait_for([] { return shutdown_lock_attempted.load() || early_notification.load(); },
           "shutdown must reach predicate synchronization or notification");
  handoff_release.store(true);
  handoff_release.notify_all();
  destroyer.join();
  handoff_enabled = false;
  require(!early_notification.load(), "shutdown notified before predicate-to-wait handoff: lost notification");
  require(!handoff_wait_timed_out.load(), "worker needed timeout recovery after missed shutdown notification");
  require(shutdown_lock_attempted.load(), "shutdown must lock the predicate mutex before notifying");
  require(alive_threads.load() == 0, "shutdown must join worker");
  std::cout << "PASS: deterministic predicate-to-wait shutdown handoff; notification cannot be lost.\n";
}

void test_cold_burst() {
  using namespace scheduler_test;
  require(alive_threads.load() == 0, "cold burst must start without workers");
  hold_worker_entry = true;
  release_worker_entry = false;
  gate_open = false;
  active = peak = completed = failures = 0;
  expected_priority = THREAD_PRIORITY_NORMAL;
  std::array<Task, 4> burst;
  {
    dxmt::task_scheduler<Task *> scheduler(4, THREAD_PRIORITY_NORMAL);
    // All requests arrive before any worker enters its loop. No later submit
    // can rescue an undersized pool; all four jobs must run concurrently.
    for (unsigned i = 0; i < burst.size(); ++i) {
      burst[i].id = i;
      burst[i].gated = true;
      scheduler.submit(&burst[i]);
    }
    release_worker_entry = true;
    release_worker_entry.notify_all();
    wait_for([] { return active.load() == 4; }, "cold burst must use all four configured workers without another submit");
    {
      std::lock_guard lock(gate_mutex);
      gate_open = true;
    }
    gate_condition.notify_all();
    wait_for([] { return completed.load() == 4; }, "cold burst must finish all jobs");
  }
  hold_worker_entry = false;
  require(alive_threads.load() == 0, "cold burst workers must join");
  require(peak.load() == 4 && failures.load() == 0, "cold burst concurrency and priority");
  std::cout << "PASS: four-job cold burst reaches configured concurrency without a later submit.\n";
}

template <typename Scheduler>
void test_idle_submission() {
  using namespace scheduler_test;
  require(alive_threads.load() == 0, "idle test must start without workers");
  hold_worker_entry = true;
  release_worker_entry = false;
  gate_open = false;
  active = peak = completed = failures = 0;
  expected_priority = THREAD_PRIORITY_NORMAL;
  Task required{}, optional{}, next{};
  required.gated = optional.gated = true;
  auto release = [] {
    {
      std::lock_guard lock(gate_mutex);
      gate_open = true;
    }
    gate_condition.notify_all();
  };
  {
    Scheduler primary(1, THREAD_PRIORITY_NORMAL);
    Scheduler background(2, THREAD_PRIORITY_NORMAL);
    primary.submit(&required);
    bool queued = background.try_submit_if_idle(&optional, primary);
    // Expedited work sits in a queue of its own, which counts as well.
    if constexpr (Expedites<Scheduler>) {
      primary.expedite(&required);
      queued = queued || background.try_submit_if_idle(&optional, primary);
    }
    release_worker_entry = true;
    release_worker_entry.notify_all();
    wait_for([] { return active.load() != 0; }, "primary worker never started");
    bool running = background.try_submit_if_idle(&optional, primary);
    release();
    wait_for([&] { return required.done.load(); }, "primary worker never completed");
    require(!queued && !running && !optional.done.load(), "optional work competed with required work");
    {
      std::lock_guard lock(gate_mutex);
      gate_open = false;
    }
    wait_for([&] { return background.try_submit_if_idle(&optional, primary); }, "idle submission failed");
    bool second = background.try_submit_if_idle(&next, primary);
    wait_for([] { return active.load() == 1; }, "optional worker never started");
    bool concurrent = background.try_submit_if_idle(&next, primary);
    release();
    require(!second && !concurrent, "background pool accepted a backlog");
    wait_for([&] { return background.try_submit_if_idle(&next, primary); }, "retry failed after completion");
    wait_for([&] { return next.done.load(); }, "retried task did not finish");
  }
  hold_worker_entry = false;
  require(peak == 1 && completed == 3 && failures == 0, "idle submissions overlapped or ran twice");
  require(alive_threads == 0, "idle test workers must join");
  std::cout << "PASS: optional work defers to both worker pools and retries after completion.\n";
}

template <typename Scheduler>
void test_idle_submission_if_present() {
  if constexpr (SubmitsWhenIdle<Scheduler>)
    test_idle_submission<Scheduler>();
  else
    std::cout << "SKIP: this source's scheduler takes no optional work.\n";
}

// What something waits for runs first, with what it depends on; the others keep their order.
template <typename Scheduler>
void test_expedite() {
  using namespace scheduler_test;
  require(alive_threads.load() == 0, "expedite test must start without workers");
  expected_priority = THREAD_PRIORITY_NORMAL;
  auto order_of = [](auto prepare) {
    active = peak = completed = failures = 0;
    gate_open = false;
    record_order = true;
    finished.clear();
    std::deque<Task> tasks;
    for (uint64_t i = 0; i < 12; ++i) {
      tasks.emplace_back();
      tasks.back().id = i;
    }
    tasks[0].gated = true; // holds the one worker while the others are queued
    {
      Scheduler scheduler(1, THREAD_PRIORITY_NORMAL);
      scheduler.submit(&tasks[0]);
      wait_for([] { return active.load() == 1; }, "the worker must be busy");
      prepare(scheduler, tasks);
      {
        std::lock_guard lock(gate_mutex);
        gate_open = true;
      }
      gate_condition.notify_all();
      wait_for([&] { return completed.load() == tasks.size(); }, "every task must finish");
    }
    record_order = false;
    require(failures.load() == 0, "a task must complete once");
    return finished;
  };
  using Order = std::vector<uint64_t>;
  auto submit_rest = [](auto &scheduler, auto &tasks) {
    for (size_t i = 1; i < tasks.size(); ++i) scheduler.submit(&tasks[i]);
  };

  require(order_of(submit_rest) == Order{0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11}, "without expedite the order is the submitted one");
  require(order_of([&](auto &scheduler, auto &tasks) {
    submit_rest(scheduler, tasks);
    scheduler.expedite(&tasks[9]);
    scheduler.expedite(&tasks[4]);
    scheduler.expedite(&tasks[9]); // again: no effect
  }) == Order{0, 9, 4, 1, 2, 3, 5, 6, 7, 8, 10, 11}, "expedited tasks run first, in the order asked");
  // 11 needs 10, which needs 8: a pipeline, its shader, and what that waits for.
  require(order_of([&](auto &scheduler, auto &tasks) {
    tasks[11].dependencies = {&tasks[10]};
    tasks[10].dependencies = {&tasks[8]};
    submit_rest(scheduler, tasks);
    scheduler.expedite(&tasks[11]);
  }) == Order{0, 8, 10, 11, 1, 2, 3, 4, 5, 6, 7, 9}, "what an expedited task depends on is expedited too");
  // 1 is picked up first and parked on 11 before anyone asks; 2 is held until the request is in.
  active = peak = completed = failures = 0;
  {
    std::deque<Task> tasks;
    for (uint64_t i = 0; i < 12; ++i) {
      tasks.emplace_back();
      tasks.back().id = i;
    }
    tasks[1].dependencies = {&tasks[11]};
    tasks[2].gated = true;
    gate_open = false;
    record_order = true;
    finished.clear();
    Scheduler scheduler(1, THREAD_PRIORITY_NORMAL);
    for (size_t i = 1; i < tasks.size(); ++i) scheduler.submit(&tasks[i]);
    wait_for([] { return active.load() == 1; }, "the worker must be past the parked task");
    scheduler.expedite(&tasks[1]);
    {
      std::lock_guard lock(gate_mutex);
      gate_open = true;
    }
    gate_condition.notify_all();
    wait_for([] { return completed.load() == 11; }, "every task must finish");
    record_order = false;
    require(finished == Order{2, 11, 1, 3, 4, 5, 6, 7, 8, 9, 10}, "a parked task's dependency is expedited");
    scheduler.expedite(&tasks[1]); // done: no effect
  }
  require(alive_threads.load() == 0 && failures.load() == 0, "expedite workers must join");

  // Requests from other threads at any moment of a dependency graph's life.
  for (unsigned round = 0; round < 40; ++round) {
    active = peak = completed = failures = 0;
    std::deque<Task> graph;
    constexpr uint64_t count = 600;
    for (uint64_t i = 0; i < count; ++i) {
      graph.emplace_back();
      auto &task = graph.back();
      task.id = i;
      if (i > 0) task.dependencies.push_back(&graph[(i - 1) / 2]);
      if (i > 3) task.dependencies.push_back(&graph[i - 3]);
    }
    {
      Scheduler scheduler(4, THREAD_PRIORITY_NORMAL);
      std::atomic_uint64_t submitted{0};
      std::vector<std::thread> askers;
      for (unsigned a = 0; a < 3; ++a)
        askers.emplace_back([&, a] {
          uint64_t x = round * 7919 + a * 104729 + 1;
          while (completed.load() < count) {
            x = x * 6364136223846793005ull + 1442695040888963407ull;
            if (auto n = submitted.load()) scheduler.expedite(&graph[count - 1 - (x >> 33) % n]);
            std::this_thread::yield();
          }
        });
      for (auto it = graph.rbegin(); it != graph.rend(); ++it) {
        scheduler.submit(&*it);
        submitted.fetch_add(1);
      }
      wait_for([&] { return completed.load() == count; }, "a graph with requests from other threads must finish");
      for (auto &asker : askers) asker.join();
    }
    require(failures.load() == 0 && peak.load() <= 4, "one completion each, within the pool");
    for (const auto &task : graph) {
      uint64_t expected_value = task.id + 1;
      for (auto *dependency : task.dependencies) expected_value += dependency->value;
      require(task.value == expected_value, "dependencies must still run before their dependents");
    }
  }
  require(alive_threads.load() == 0, "expedite workers must join");
  std::cout << "PASS: expedited tasks and what they depend on run first; the rest keep their order; "
               "40 graphs with requests from three threads finish.\n";
}

template <typename Scheduler>
void test_expedite_if_present() {
  if constexpr (Expedites<Scheduler>)
    test_expedite<Scheduler>();
  else
    std::cout << "SKIP: this source's scheduler has no expedite().\n";
}

int main(int argc, char **argv) try {
  if (argc == 2 && std::string(argv[1]) == "--expedite-only") {
    test_expedite_if_present<dxmt::task_scheduler<scheduler_test::Task *>>();
    return 0;
  }
  if (argc == 2 && std::string(argv[1]) == "--burst-only") {
    test_cold_burst();
    return 0;
  }
  if (argc == 2 && std::string(argv[1]) == "--shutdown-only") {
    test_shutdown_handoff();
    return 0;
  }
  run_case(1, 10, 1, THREAD_PRIORITY_NORMAL);
  run_case(2, 10, 2, THREAD_PRIORITY_NORMAL);
  run_case(4, 10, 4, THREAD_PRIORITY_NORMAL);
  run_case(0, 0, 2, THREAD_PRIORITY_TIME_CRITICAL);
  run_case(0, 3, 6, THREAD_PRIORITY_TIME_CRITICAL);
  run_case(std::numeric_limits<uint64_t>::max(), 10, 64, THREAD_PRIORITY_NORMAL);
  test_cold_burst();
  test_idle_submission_if_present<dxmt::task_scheduler<scheduler_test::Task *>>();
  test_shutdown_handoff(true);
  test_expedite_if_present<dxmt::task_scheduler<scheduler_test::Task *>>();
  std::cout << "PASS: scheduler bounds, dependency progress, priority selection, automatic fallback, "
               "override clamp, and shutdown.\n";
} catch (const std::exception &error) {
  std::cerr << "FAIL: " << error.what() << '\n';
  return 1;
}
