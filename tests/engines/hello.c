#include <windows.h>
#include <stdio.h>
#include <math.h>
/* Prints what the process sees, then does a little integer, float and thread work. */
static volatile LONG counter;
static DWORD WINAPI worker(void *arg) { for (int i = 0; i < 1000000; i++) InterlockedIncrement(&counter); return 0; }
int main(void)
{
    SYSTEM_INFO si; USHORT process = 0, native = 0; HANDLE th[4]; double s = 0; LARGE_INTEGER f, a, b;
    GetNativeSystemInfo(&si);
    typedef BOOL (WINAPI *fn_t)(HANDLE, USHORT *, USHORT *);
    fn_t fn = (fn_t)GetProcAddress(GetModuleHandleA("kernel32"), "IsWow64Process2");
    if (fn) fn(GetCurrentProcess(), &process, &native);
#if defined(__x86_64__)
    const char *built = "x86_64";
#elif defined(__i386__)
    const char *built = "i386";
#elif defined(__aarch64__)
    const char *built = "arm64";
#else
    const char *built = "other";
#endif
    printf("hello: built=%s native_arch=%u process_machine=0x%04x native_machine=0x%04x page=%lu cpus=%lu\n",
           built, si.wProcessorArchitecture, process, native, si.dwPageSize, si.dwNumberOfProcessors);
    printf("main at %p, kernel32 at %p, stack at %p\n", (void *)main, (void *)GetModuleHandleA("kernel32"), (void *)&si);
    QueryPerformanceFrequency(&f); QueryPerformanceCounter(&a);
    for (int i = 0; i < 4; i++) th[i] = CreateThread(NULL, 0, worker, NULL, 0, NULL);
    WaitForMultipleObjects(4, th, TRUE, INFINITE);
    for (int i = 1; i < 20000000; i++) s += sin(i * 0.001) / i;
    QueryPerformanceCounter(&b);
    printf("threads counter=%ld (want 4000000) sum=%.9f time_ms=%.1f\n", counter, s, (b.QuadPart - a.QuadPart) * 1000.0 / f.QuadPart);
    return counter == 4000000 ? 0 : 1;
}
