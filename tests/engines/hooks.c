/* hooks.exe: may a Windows program hook the engine's Direct3D methods? (#104)
 *
 * Overlays and anti-cheats write an Intel jump over the first bytes of a method they find in an object's
 * method table; the Korean build of Overwatch does it to IDXGIFactory::CreateSwapChain. In the FEX engine
 * DXMT is ARM code, and such a jump is only read as one where the table holds an x86-64 stub
 * (patches/dxmt-hookable-methods.patch). For every method of the DXGI and Direct3D 11 objects a game holds,
 * this asks Windows whether its first byte is ARM code (RtlIsEcCode, on ARM64EC Windows only). Then it
 * hooks CreateSwapChain as the Korean build does and calls it.
 * Prints "methods N arm M", then "hook ran"; exit 0 when no method is ARM code and the hook ran. */
#define COBJMACROS
#include <windows.h>
#include <d3d11_4.h>
#include <dxgi1_6.h>
#include <stdio.h>
#include <string.h>
#include <stdint.h>

static BOOLEAN (WINAPI *is_arm)(DWORD64);

static HRESULT STDMETHODCALLTYPE hook(IDXGIFactory *factory, IUnknown *device, DXGI_SWAP_CHAIN_DESC *desc, IDXGISwapChain **chain) {
    (void)factory; (void)device; (void)desc; (void)chain;
    return (HRESULT)0x12345678;
}

static LONG CALLBACK crashed(EXCEPTION_POINTERS *info) {
    if (info->ExceptionRecord->ExceptionCode < 0xC0000000u) return EXCEPTION_CONTINUE_SEARCH;
    printf("crashed %08lx at %p\n", (unsigned long)info->ExceptionRecord->ExceptionCode, info->ExceptionRecord->ExceptionAddress);
    ExitProcess(3);
}

/* The five bytes of a jump to a relay within 2 GB, which jumps on to the hook. */
static int write_hook(unsigned char *target) {
    unsigned char *relay = NULL, jump[5] = {0xE9};
    uint64_t to = (uint64_t)(uintptr_t)hook; DWORD before;
    for (uintptr_t at = ((uintptr_t)target & ~(uintptr_t)0xFFFF) - 0x10000; !relay && at > (uintptr_t)target - 0x70000000u; at -= 0x10000)
        relay = VirtualAlloc((void *)at, 0x1000, MEM_RESERVE | MEM_COMMIT, PAGE_EXECUTE_READWRITE);
    if (!relay || !VirtualProtect(target, sizeof(jump), PAGE_EXECUTE_READWRITE, &before)) return 0;
    memcpy(relay, "\xFF\x25\0\0\0\0", 6); memcpy(relay + 6, &to, sizeof(to));
    int32_t distance = (int32_t)((intptr_t)relay - (intptr_t)(target + sizeof(jump)));
    memcpy(jump + 1, &distance, sizeof(distance)); memcpy(target, jump, sizeof(jump));
    VirtualProtect(target, sizeof(jump), before, &before); FlushInstructionCache(GetCurrentProcess(), target, sizeof(jump));
    return 1;
}

int main(void) {
    IDXGIFactory1 *factory = NULL; IDXGIFactory6 *factory6 = NULL; IDXGIAdapter1 *adapter = NULL; IDXGIAdapter4 *adapter4 = NULL;
    ID3D11Device *device = NULL; ID3D11Device5 *device5 = NULL; ID3D11DeviceContext *context = NULL; ID3D11DeviceContext4 *context4 = NULL;
    IDXGIDevice *dxgi = NULL; ID3D11Texture2D *texture = NULL; ID3D11Buffer *buffer = NULL;
    D3D11_TEXTURE2D_DESC td = {16, 16, 1, 1, DXGI_FORMAT_R8G8B8A8_UNORM, {1, 0}, D3D11_USAGE_DEFAULT, D3D11_BIND_SHADER_RESOURCE, 0, 0};
    D3D11_BUFFER_DESC bd = {256, D3D11_USAGE_DYNAMIC, D3D11_BIND_CONSTANT_BUFFER, D3D11_CPU_ACCESS_WRITE, 0, 0};
    int methods = 0, arm = 0;

    setvbuf(stdout, NULL, _IONBF, 0);
    is_arm = (void *)GetProcAddress(GetModuleHandleA("ntdll.dll"), "RtlIsEcCode");
    if (FAILED(CreateDXGIFactory1(&IID_IDXGIFactory1, (void **)&factory)) || FAILED(IDXGIFactory1_EnumAdapters1(factory, 0, &adapter))) { printf("no graphics card\n"); return 2; }
    if (FAILED(D3D11CreateDevice((IDXGIAdapter *)adapter, D3D_DRIVER_TYPE_UNKNOWN, NULL, 0, NULL, 0, D3D11_SDK_VERSION, &device, NULL, &context))) { printf("no Direct3D 11\n"); return 2; }
    IDXGIFactory1_QueryInterface(factory, &IID_IDXGIFactory6, (void **)&factory6); IDXGIAdapter1_QueryInterface(adapter, &IID_IDXGIAdapter4, (void **)&adapter4);
    ID3D11Device_QueryInterface(device, &IID_ID3D11Device5, (void **)&device5); ID3D11DeviceContext_QueryInterface(context, &IID_ID3D11DeviceContext4, (void **)&context4);
    ID3D11Device_QueryInterface(device, &IID_IDXGIDevice, (void **)&dxgi);
    ID3D11Device_CreateTexture2D(device, &td, NULL, &texture); ID3D11Device_CreateBuffer(device, &bd, NULL, &buffer);

    struct { const char *name; void *object; size_t bytes; } objects[] = {
        {"factory", factory6, sizeof(IDXGIFactory6Vtbl)}, {"adapter", adapter4, sizeof(IDXGIAdapter4Vtbl)},
        {"device", device5, sizeof(ID3D11Device5Vtbl)}, {"context", context4, sizeof(ID3D11DeviceContext4Vtbl)},
        {"dxgi device", dxgi, sizeof(IDXGIDeviceVtbl)}, {"texture", texture, sizeof(ID3D11Texture2DVtbl)}, {"buffer", buffer, sizeof(ID3D11BufferVtbl)},
    };
    for (size_t i = 0; i < ARRAYSIZE(objects); i++) {
        if (!objects[i].object) { printf("no %s\n", objects[i].name); return 2; }
        void **table = *(void ***)objects[i].object;
        for (size_t m = 0; m < objects[i].bytes / sizeof(void *); m++, methods++)
            if (is_arm && is_arm((DWORD64)(uintptr_t)table[m])) { if (!arm++) printf("ARM code: %s method %d\n", objects[i].name, (int)m); }
    }
    printf("methods %d arm %d\n", methods, arm);

    AddVectoredExceptionHandler(1, crashed);
    if (!write_hook((*(unsigned char ***)factory)[10])) { printf("no room for the hook\n"); return 2; }
    HRESULT hr = IDXGIFactory1_CreateSwapChain(factory, NULL, NULL, NULL);
    printf(hr == (HRESULT)0x12345678 ? "hook ran\n" : "the hook did not run: %08lx\n", (unsigned long)hr);
    return hr == (HRESULT)0x12345678 && !arm ? 0 : 1;
}
