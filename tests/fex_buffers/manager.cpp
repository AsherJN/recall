// Compile the actual FEX buffer implementation with a non-executable allocator and no guest.
#include <algorithm>
#include <array>
#include <atomic>
#include <barrier>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <sys/mman.h>
#include <memory>
#include <mutex>
#include <thread>
#include <vector>
namespace fextl = std;
namespace FEXCore {
struct GuestToHostMap {};
inline uintptr_t AlignUp(uintptr_t n, size_t size) { return (n + size - 1) & ~(size - 1); }
inline uintptr_t AlignDown(uintptr_t n, size_t size) { return n & ~(size - 1); }
namespace Utils { constexpr size_t FEX_PAGE_SIZE = 4096; }
namespace Allocator {
enum class ProtectOptions { None };
enum class THPControl { Enable };
void* VirtualAllocJIT(size_t n) {
    void* ptr = mmap(nullptr, n, PROT_NONE, MAP_PRIVATE | MAP_ANON, -1, 0);
    assert(ptr != MAP_FAILED);
    return ptr;
}
void VirtualFree(void* ptr, size_t n) { assert(munmap(ptr, n) == 0); }
bool VirtualProtect(void*, size_t, ProtectOptions) { return true; }
void VirtualName(const char*, void*, size_t) {}
void VirtualTHPControl(void*, size_t, THPControl) {}
}
}
namespace LogMan::Msg { void EFmt(const char*, ...) { std::abort(); } }
#define FEX_CONFIG_OPT(name, ignored) constexpr bool name = false
#define LOGMAN_THROW_A_FMT(cond, ...) assert(cond)
#define PR_GET_MDWE 0
int prctl(int, ...) { return 0; }
#include "Interface/Core/SharedCodeBufferManager.cpp"
using namespace FEXCore::CPU;

struct TestManager final : SharedCodeBufferManager {
    std::atomic<unsigned> allocations = 0;
    void OnCodeBufferAllocated(const std::shared_ptr<CodeBuffer>&) override { ++allocations; }
};

static_assert(INITIAL_CODE_SIZE == 16 * 1024 * 1024);
static_assert(MAX_CODE_SIZE == 128 * 1024 * 1024);

int main() {
    TestManager manager;
    auto initial = manager.GetLatest();
    assert(initial->TotalAllocationSize() == INITIAL_CODE_SIZE);
#ifdef CONTROL
    // Two callers failed before either acquired the old buffer's write lock.
    assert(initial->AtomicAllocateBuffer(initial->UsableSize()).BufferAllocationOffset);
    assert(!initial->AtomicAllocateBuffer(16).BufferAllocationOffset);
    assert(!initial->AtomicAllocateBuffer(16).BufferAllocationOffset);
    auto first = manager.StartLargerCodeBuffer();
    auto second = manager.StartLargerCodeBuffer();
    assert(first != second && first->TotalAllocationSize() == 2 * INITIAL_CODE_SIZE);
    assert(second->TotalAllocationSize() == 4 * INITIAL_CODE_SIZE);
    puts("Control allocated twice for one full buffer.");
#else
    constexpr size_t N = 16;
    initial.reset();
    for (unsigned i = 0; i < 8; ++i) {
        auto previous = manager.GetLatest();
        std::weak_ptr<CodeBuffer> retired = previous;
        assert(manager.IsLatest(*previous));
        assert(previous->AtomicAllocateBuffer(previous->UsableSize() - previous->AllocatedSpaceUsed()).BufferAllocationOffset);
        assert(!previous->AtomicAllocateBuffer(1).BufferAllocationOffset);
        std::barrier start(static_cast<ptrdiff_t>(N + 1));
        std::atomic<unsigned> completed = 0;
        std::array<std::shared_ptr<CodeBuffer>, N> results;
        std::vector<std::thread> threads;
        // A new backend may ask for a strong reference while a replacement is being published.
        std::thread reader([&] {
            start.arrive_and_wait();
            do {
                auto snapshot = manager.GetLatest();
                if (snapshot != previous) {
                    assert(snapshot && manager.IsLatest(*snapshot));
                    assert(!manager.IsLatest(*previous));
                }
                std::this_thread::yield();
            } while (completed.load() < N);
        });
        for (size_t j = 0; j < N; ++j) {
            threads.emplace_back([&, j] {
                assert(!previous->AtomicAllocateBuffer(16).BufferAllocationOffset);
                start.arrive_and_wait();
                results[j] = manager.StartLargerCodeBuffer(previous.get());
                assert(manager.IsLatest(*results[j]));
                assert(results[j]->AtomicAllocateBuffer(16).BufferAllocationOffset);
                ++completed;
            });
        }
        for (auto& thread : threads) thread.join();
        reader.join();
        auto winner = manager.GetLatest();
        for (auto& result : results) assert(result == winner);
        assert(winner->TotalAllocationSize() == std::min(2 * previous->TotalAllocationSize(), MAX_CODE_SIZE));
        assert(winner->AllocatedSpaceUsed() == 16 * N);
        assert(!manager.IsLatest(*previous));
        assert(manager.allocations == i + 2);
        previous.reset();
        assert(retired.expired());
    }
    auto full = manager.StartMaximalCodeBuffer();
    assert(manager.GetLatest() == full && full->TotalAllocationSize() == MAX_CODE_SIZE);
    puts("Candidate made exactly one replacement in each of eight rounds with 16 workers.");
#endif
}
