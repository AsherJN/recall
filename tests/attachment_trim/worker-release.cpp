#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <wrl/client.h>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>

using Microsoft::WRL::ComPtr;
constexpr GUID key{0xc8ec1754, 0x18a7, 0x44aa, {0xb3, 0x4f, 0x91, 0xfc, 0x35, 0x84, 0x27, 0x21}};
static DWORD caller;
static HANDLE ready, returned, destroyed;
static std::atomic<DWORD> callback_tid{0}, destroy_tid{0};
static std::atomic<ULONG> remaining{~0ul};

[[noreturn]] static void fail(const char *why, int code, unsigned long detail = 0) {
  std::fprintf(stderr, "worker-release ERROR %s code=%d detail=0x%08lx\n", why, code, detail);
  std::fflush(stderr);
  std::_Exit(code);
}
#define CHECK(call) do { HRESULT hr = (call); if (FAILED(hr)) fail(#call, 1, hr); } while (0)

static void waitFor(HANDLE event, const char *why, int code) {
  DWORD rc = WaitForSingleObject(event, 10000);
  if (rc != WAIT_OBJECT_0)
    fail(why, code, rc);
}

static void logThread(const char *what) {
  using GetDescription = HRESULT(WINAPI *)(HANDLE, PWSTR *);
  auto get = reinterpret_cast<GetDescription>(GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "GetThreadDescription"));
  PWSTR name = nullptr;
  if (get) get(GetCurrentThread(), &name);
  std::fprintf(stderr, "worker-release %s tid=%lu thread=%ls\n", what, GetCurrentThreadId(), name ? name : L"unknown");
  if (name) LocalFree(name);
  std::fflush(stderr);
}

struct Observer final : IUnknown {
  std::atomic<ULONG> refs{1};
  ID3D11Device *const owner;
  explicit Observer(ID3D11Device *d) : owner(d) {
    if (owner) owner->AddRef();
  }
  HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void **out) override {
    if (!out) return E_POINTER;
    *out = nullptr;
    if (iid != __uuidof(IUnknown)) return E_NOINTERFACE;
    *out = static_cast<IUnknown *>(this);
    AddRef();
    return S_OK;
  }
  ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
  ULONG STDMETHODCALLTYPE Release() override {
    ULONG n = --refs;
    if (n) return n;
    if (owner) {
      callback_tid = GetCurrentThreadId();
      logThread("query callback entered");
      if (callback_tid == caller) fail("query was destroyed on the application thread", 2);
      waitFor(ready, "application did not release references", 3);
      logThread("calling device Release");
      remaining = owner->Release();
      std::fprintf(stderr, "worker-release device Release returned %lu\n", remaining.load());
      std::fflush(stderr);
      SetEvent(returned);
    } else {
      // DXGI releases private data after the queue and pipeline cache. This callback also detects a leaked device.
      destroy_tid = GetCurrentThreadId();
      logThread("device private data destroyed");
      SetEvent(destroyed);
    }
    delete this;
    return 0;
  }
};

int main(int argc, char **argv) {
  bool control = argc == 2 && (!std::strcmp(argv[1], "control") || !std::strcmp(argv[1], "--control"));
  if (argc != 1 && !control) fail("usage: worker-release.exe [control]", 1);
  caller = GetCurrentThreadId();
  logThread(control ? "control" : "last reference");
  ready = CreateEventW(nullptr, TRUE, FALSE, nullptr);
  returned = CreateEventW(nullptr, TRUE, FALSE, nullptr);
  destroyed = CreateEventW(nullptr, TRUE, FALSE, nullptr);
  if (!ready || !returned || !destroyed) fail("CreateEvent", 1, GetLastError());

  ComPtr<ID3D11Device> device;
  ComPtr<ID3D11DeviceContext> immediate, deferred;
  CHECK(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0,
                         D3D11_SDK_VERSION, &device, nullptr, &immediate));
  CHECK(device->CreateDeferredContext(0, &deferred));
  auto *watch = new Observer(nullptr);
  CHECK(device->SetPrivateDataInterface(key, watch));
  watch->Release();
  ComPtr<ID3D11Query> query;
  D3D11_QUERY_DESC desc{D3D11_QUERY_EVENT, 0};
  CHECK(device->CreateQuery(&desc, &query));
  auto *drop = new Observer(device.Get());
  CHECK(query->SetPrivateDataInterface(key, drop));
  drop->Release();
  deferred->End(query.Get());
  ComPtr<ID3D11CommandList> list;
  CHECK(deferred->FinishCommandList(FALSE, &list));
  deferred.Reset();
  query.Reset();
  immediate->ExecuteCommandList(list.Get(), FALSE);
  list.Reset();  // The submitted chunk now owns the last reference to the command list.
  immediate->Flush();
  immediate.Reset();
  if (!control) device.Reset();
  SetEvent(ready);
  DWORD status = WaitForSingleObject(returned, 10000);
  if (status != WAIT_OBJECT_0)
    fail(callback_tid.load() ? "worker Release did not return" : "query callback did not start", 4, status);
  if (remaining != (control ? 1ul : 0ul)) fail("unexpected remaining device count", 5, remaining);
  device.Reset();
  waitFor(destroyed, "device destruction did not finish", 6);
  if (destroy_tid == callback_tid.load()) fail("device destroyed on queue worker", 7);
  std::fprintf(stderr, "worker-release PASS mode=%s caller=%lu callback=%lu destroy=%lu\n",
               control ? "control" : "final", caller, callback_tid.load(), destroy_tid.load());
  CloseHandle(ready);
  CloseHandle(returned);
  CloseHandle(destroyed);
  return 0;
}
