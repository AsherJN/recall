/* Opens the default output as a game does (WASAPI, shared, the device's mix format) and plays
 * silence for a few seconds (argument: seconds, default 4); prints the mix format. Built with the pinned
 * LLVM-MinGW (-lole32) and run with a runtime's wine and WINE_HEADPHONE_SURROUND=1 while SvallAudio is
 * the Mac's output: with WINEDEBUG=trace+coreaudio, "bypassing SvallAudio" shows the bypass engaged
 * (patches/wine-coreaudio-svallaudio-bypass.patch), and SvallAudio/games/bypass/<pid> exists while it plays. */
#define COBJMACROS
#include <windows.h>
#include <initguid.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <stdio.h>

int main(int argc, char **argv)
{
    IMMDeviceEnumerator *enumerator;
    IMMDevice *device;
    IAudioClient *client;
    IAudioRenderClient *render;
    WAVEFORMATEX *format;
    UINT32 frames, padding;
    DWORD seconds = argc > 1 ? atoi(argv[1]) : 4, start;
    HRESULT hr;

    setvbuf(stdout, NULL, _IONBF, 0);
    CoInitializeEx(NULL, COINIT_MULTITHREADED);
    if (FAILED(hr = CoCreateInstance(&CLSID_MMDeviceEnumerator, NULL, CLSCTX_ALL, &IID_IMMDeviceEnumerator, (void **)&enumerator)) ||
        FAILED(hr = IMMDeviceEnumerator_GetDefaultAudioEndpoint(enumerator, eRender, eConsole, &device)) ||
        FAILED(hr = IMMDevice_Activate(device, &IID_IAudioClient, CLSCTX_ALL, NULL, (void **)&client)) ||
        FAILED(hr = IAudioClient_GetMixFormat(client, &format)))
    {
        printf("error %#lx\n", hr);
        return 1;
    }
    printf("mix %u channels %lu Hz\n", format->nChannels, format->nSamplesPerSec);
    if (FAILED(hr = IAudioClient_Initialize(client, AUDCLNT_SHAREMODE_SHARED, 0, 500000, 0, format, NULL)) ||
        FAILED(hr = IAudioClient_GetBufferSize(client, &frames)) ||
        FAILED(hr = IAudioClient_GetService(client, &IID_IAudioRenderClient, (void **)&render)) ||
        FAILED(hr = IAudioClient_Start(client)))
    {
        printf("error %#lx\n", hr);
        return 1;
    }
    printf("playing\n");
    for (start = GetTickCount(); GetTickCount() - start < seconds * 1000; Sleep(10))
    {
        BYTE *data;
        if (FAILED(IAudioClient_GetCurrentPadding(client, &padding))) break;
        if (frames - padding && SUCCEEDED(IAudioRenderClient_GetBuffer(render, frames - padding, &data)))
            IAudioRenderClient_ReleaseBuffer(render, frames - padding, AUDCLNT_BUFFERFLAGS_SILENT);
    }
    IAudioClient_Stop(client);
    printf("done\n");
    return 0;
}
