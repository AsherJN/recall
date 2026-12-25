/* Offline only. Speaks as Overwatch does (its calls were logged on December 22): the voices are listed
 * from the registry, one is chosen by its place in the list, and SAPI is asked to speak without waiting.
 * The sound goes to memory and is measured here, so nothing is heard; "device" plays silence (volume 0)
 * to the Mac's own output instead, for the way the game's sound goes.
 *
 *   speech list
 *   speech say <place> <speed> <volume> <samples a second> <text in UTF-8>
 *   speech device <lines> <place> <speed> <text>
 *   speech stop <lines> <place> <text>        stops the voice while it speaks, as a purge does
 *   speech smooth <lines> <place> <text>      how long a busy thread, as a game's is, was ever held up:
 *                                             without speech, during the first line and during the others
 *   speech ask <place> <text>                 how long the first use of a sound output takes, then two silent
 *                                             lines: the status asked for without a pause, as Overwatch does
 *                                             while more lines wait, and with a pause, as it does otherwise
 *
 * As in the game, every line has a voice object and a thread of its own, and the process stays: the first
 * line of "device" and "stop" also pays for loading Windows' sound system, which the game has long done.
 */
#define COBJMACROS
#define INITGUID
#include <windows.h>
#include <mmsystem.h>
#include <sapi.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

DEFINE_GUID(FORMAT_WAVE, 0xc31adbae, 0x527f, 0x4ff5, 0xa2, 0x30, 0xf6, 0x2b, 0xb6, 0x1f, 0xf7, 0x0c);

static double now(void)
{
    LARGE_INTEGER t, f;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&f);
    return 1000.0 * t.QuadPart / f.QuadPart;
}

static void text_out(const WCHAR *text)
{
    char utf8[512];
    WideCharToMultiByte(CP_UTF8, 0, text, -1, utf8, sizeof(utf8), NULL, NULL);
    fputs(utf8, stdout);
}

static HRESULT voices(IEnumSpObjectTokens **list)
{
    ISpObjectTokenCategory *category;
    HRESULT hr = CoCreateInstance(&CLSID_SpObjectTokenCategory, NULL, CLSCTX_ALL, &IID_ISpObjectTokenCategory, (void **)&category);
    if (FAILED(hr)) return hr;
    if (SUCCEEDED(hr = ISpObjectTokenCategory_SetId(category, L"HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech\\Voices", FALSE)))
        hr = ISpObjectTokenCategory_EnumTokens(category, NULL, NULL, list);
    ISpObjectTokenCategory_Release(category);
    return hr;
}

static int list_voices(void)
{
    IEnumSpObjectTokens *list;
    ISpObjectToken *token;
    ULONG place = 0;
    HRESULT hr = voices(&list);
    if (FAILED(hr)) return printf("voices failed: %#lx\n", hr), 1;
    while (IEnumSpObjectTokens_Next(list, 1, &token, NULL) == S_OK)
    {
        WCHAR *name = NULL;
        /* The name in Windows' language if the voice has one, or its plain name, as the game reads it. */
        if (FAILED(ISpObjectToken_GetStringValue(token, L"409", &name))) ISpObjectToken_GetStringValue(token, NULL, &name);
        printf("%lu ", place++);
        text_out(name ? name : L"(no name)");
        putchar('\n');
        ISpObjectToken_Release(token);
    }
    return 0;
}

struct sound { double seconds, peak, loudness; };

static struct sound measure(IStream *stream, ULONG rate)
{
    struct sound s = {0};
    LARGE_INTEGER zero = {{0}};
    INT16 samples[4096];
    ULONG got, i;
    double sum = 0, count = 0, peak = 0;
    IStream_Seek(stream, zero, STREAM_SEEK_SET, NULL);
    while (SUCCEEDED(IStream_Read(stream, samples, sizeof(samples), &got)) && got)
        for (i = 0; i < got / 2; i++, count++)
        {
            double v = samples[i] / 32768.0;
            sum += v * v;
            if (fabs(v) > peak) peak = fabs(v);
        }
    s.seconds = count / rate;
    s.peak = peak;
    s.loudness = sum > 0 ? 10 * log10(sum / count) : -99;
    return s;
}

struct line
{
    const char *what;
    ULONG place, rate;
    LONG speed;
    USHORT volume;
    WCHAR text[4096];
    int failed;
};

/* One line, from a new voice object to the end of its sound. */
static int speak(struct line *line)
{
    BOOL say = !strcmp(line->what, "say"), stop = !strcmp(line->what, "stop");
    IEnumSpObjectTokens *list = NULL;
    ISpObjectToken *token = NULL;
    ISpVoice *voice = NULL;
    ISpStream *output = NULL;
    IStream *memory = NULL;
    SPVOICESTATUS status = {0};
    HRESULT hr, priority;
    double begin = now(), ready, spoken;
    ULONG i;

    if (FAILED(hr = CoCreateInstance(&CLSID_SpVoice, NULL, CLSCTX_ALL, &IID_ISpVoice, (void **)&voice))) return printf("no SAPI: %#lx\n", hr), 1;
    if (FAILED(hr = voices(&list))) return printf("voices failed: %#lx\n", hr), 1;
    for (i = 0; i <= line->place; i++)
    {
        if (token) ISpObjectToken_Release(token);
        token = NULL;
        if (IEnumSpObjectTokens_Next(list, 1, &token, NULL) != S_OK) return puts("no voice there"), 1;
    }
    if (FAILED(hr = ISpVoice_SetVoice(voice, token))) return printf("SetVoice failed: %#lx\n", hr), 1;
    if (!say) hr = ISpVoice_SetOutput(voice, NULL, FALSE);
    else
    {
        WAVEFORMATEX format = {WAVE_FORMAT_PCM, 1, line->rate, line->rate * 2, 2, 16, 0};
        CreateStreamOnHGlobal(NULL, TRUE, &memory);
        CoCreateInstance(&CLSID_SpStream, NULL, CLSCTX_ALL, &IID_ISpStream, (void **)&output);
        if (SUCCEEDED(hr = ISpStream_SetBaseStream(output, memory, &FORMAT_WAVE, &format)))
            hr = ISpVoice_SetOutput(voice, (IUnknown *)output, FALSE);
    }
    if (FAILED(hr)) return printf("SetOutput failed: %#lx\n", hr), 1;
    /* Overwatch gives the voice up when this fails (Wine before 12). */
    priority = ISpVoice_SetPriority(voice, SPVPRI_NORMAL);
    ISpVoice_SetRate(voice, line->speed);
    ISpVoice_SetVolume(voice, line->volume);
    ready = now() - begin;
    begin = now();
    if (FAILED(hr = ISpVoice_Speak(voice, line->text, SPF_ASYNC, NULL))) return printf("Speak failed: %#lx\n", hr), 1;
    if (stop)
    {
        Sleep(700);
        spoken = now();
        hr = ISpVoice_Speak(voice, NULL, SPF_PURGEBEFORESPEAK, NULL);
        printf("stopped in %.0f ms: %#lx, then ", now() - spoken, hr);
        begin = now();
        if (FAILED(ISpVoice_Speak(voice, L"again", SPF_ASYNC, NULL))) return puts("no speech after the stop"), 1;
    }
    /* The game asks until it hears that the voice is done. */
    do
    {
        Sleep(5);
        if (FAILED(hr = ISpVoice_GetStatus(voice, &status, NULL))) return printf("GetStatus failed: %#lx\n", hr), 1;
        if (now() - begin > 60000) return puts("still speaking after a minute"), 1;
    } while (status.dwRunningState != SPRS_DONE);
    spoken = now() - begin;
    printf("priority %#lx, result %#lx, ready in %.0f ms, done in %.0f ms", priority, status.hrLastResult, ready, spoken);
    if (memory)
    {
        struct sound s = measure(memory, line->rate);
        printf(", sound %.2f s, peak %.2f, loudness %.1f dB", s.seconds, s.peak, s.loudness);
        ISpStream_Release(output);
        IStream_Release(memory);
    }
    begin = now();
    ISpObjectToken_Release(token);
    IEnumSpObjectTokens_Release(list);
    ISpVoice_Release(voice);
    printf(", gone in %.0f ms\n", now() - begin);
    fflush(stdout);
    return FAILED(priority) || FAILED(status.hrLastResult);
}

/* PAUSE is what the program does between two questions: 0 nothing, or that many milliseconds of sleep. */
static int ask(struct line *line, DWORD pause)
{
    IEnumSpObjectTokens *list;
    ISpObjectToken *token = NULL;
    ISpVoice *voice;
    SPVOICESTATUS status = {0};
    double begin, asked, answer, longest = 0, all = 0;
    ULONG count = 0, i;

    if (FAILED(CoCreateInstance(&CLSID_SpVoice, NULL, CLSCTX_ALL, &IID_ISpVoice, (void **)&voice)) || FAILED(voices(&list))) return puts("no SAPI"), 1;
    for (i = 0; i <= line->place; i++) if (IEnumSpObjectTokens_Next(list, 1, &token, NULL) != S_OK) return puts("no voice there"), 1;
    if (FAILED(ISpVoice_SetVoice(voice, token)) || FAILED(ISpVoice_SetOutput(voice, NULL, FALSE)) || FAILED(ISpVoice_SetVolume(voice, 0)) ||
        FAILED(ISpVoice_Speak(voice, line->text, SPF_ASYNC, NULL))) return puts("no speech"), 1;
    begin = now();
    do
    {
        if (pause) Sleep(pause);
        ISpVoice_SetVolume(voice, 0);
        asked = now();
        if (FAILED(ISpVoice_GetStatus(voice, &status, NULL))) return puts("GetStatus failed"), 1;
        answer = now() - asked;
        if (answer > longest) longest = answer;
        all += answer;
        count++;
    } while (status.dwRunningState != SPRS_DONE && now() - begin < 60000);
    printf("pause %lu ms: asked %lu times in %.0f ms, %.0f a second, an answer took %.3f ms, the longest %.1f ms\n",
           pause, count, now() - begin, 1000 * count / (now() - begin), all / count, longest);
    fflush(stdout);
    ISpVoice_Release(voice);
    return status.dwRunningState != SPRS_DONE || FAILED(status.hrLastResult);
}

static DWORD WINAPI speak_thread(void *arg)
{
    struct line *line = arg;
    CoInitializeEx(NULL, COINIT_MULTITHREADED);
    line->failed |= speak(line);
    CoUninitialize();
    return 0;
}

/* A thread that never rests, as a game's under load, and notes each time its next small step came late. */
static struct { volatile LONG on, late; double longest; } work = {.on = 1};

static DWORD WINAPI work_thread(void *arg)
{
    double last = now(), t;
    while (work.on)
    {
        volatile char *piece = HeapAlloc(GetProcessHeap(), 0, 4096);
        for (int i = 0; piece && i < 4096; i += 64) piece[i] = (char)i;
        HeapFree(GetProcessHeap(), 0, (void *)piece);
        t = now();
        if (t - last > 1) work.late++;
        if (t - last > work.longest) work.longest = t - last;
        last = t;
    }
    return 0;
}

static void begin_phase(double *began) { work.late = 0; work.longest = 0; *began = now(); }
static void end_phase(const char *name, double began)
{
    double seconds = (now() - began) / 1000;
    printf("%s: %.1f s, longest hold-up %.2f ms, %.1f a second over 1 ms\n", name, seconds, work.longest, work.late / seconds);
    fflush(stdout);
}

static void speak_line(struct line *line)
{
    HANDLE thread = CreateThread(NULL, 0, speak_thread, line, 0, NULL);
    WaitForSingleObject(thread, INFINITE);
    CloseHandle(thread);
}

int main(int argc, char **argv)
{
    static struct line line = {.rate = 22050, .speed = 1};
    const char *text = "";
    ULONG lines = 1;

    CoInitializeEx(NULL, COINIT_MULTITHREADED);
    line.what = argc > 1 ? argv[1] : "";
    if (!strcmp(line.what, "list")) return list_voices();
    if (!strcmp(line.what, "say") && argc == 7)
    {
        line.place = strtoul(argv[2], NULL, 10);
        line.speed = atoi(argv[3]);
        line.volume = (USHORT)atoi(argv[4]);
        line.rate = strtoul(argv[5], NULL, 10);
        text = argv[6];
    }
    else if (!strcmp(line.what, "device") && argc == 6)
    {
        lines = strtoul(argv[2], NULL, 10);
        line.place = strtoul(argv[3], NULL, 10);
        line.speed = atoi(argv[4]);
        text = argv[5];
    }
    else if ((!strcmp(line.what, "stop") || !strcmp(line.what, "smooth")) && argc == 5)
    {
        lines = strtoul(argv[2], NULL, 10);
        line.place = strtoul(argv[3], NULL, 10);
        text = argv[4];
    }
    else if (!strcmp(line.what, "ask") && argc == 4)
    {
        line.place = strtoul(argv[2], NULL, 10);
        text = argv[3];
    }
    else return fputs("see speech.c\n", stderr), 2;
    MultiByteToWideChar(CP_UTF8, 0, text, -1, line.text, ARRAYSIZE(line.text));
    if (!strcmp(line.what, "ask"))
    {
        double began = now();
        UINT outputs = waveOutGetNumDevs();
        printf("%u sound outputs, listed in %.0f ms\n", outputs, now() - began);
        ask(&line, 5);  /* the first line loads the voice */
        line.failed = ask(&line, 0) | ask(&line, 50);
        return line.failed;
    }
    if (!strcmp(line.what, "smooth"))
    {
        double began;
        HANDLE thread = CreateThread(NULL, 0, work_thread, NULL, 0, NULL);
        Sleep(1000);
        begin_phase(&began);
        Sleep(8000);
        end_phase("without speech", began);
        begin_phase(&began);
        speak_line(&line);
        end_phase("the first line", began);
        begin_phase(&began);
        while (lines--) speak_line(&line);
        end_phase("the other lines", began);
        work.on = 0;
        WaitForSingleObject(thread, INFINITE);
        return line.failed;
    }
    while (lines--) speak_line(&line);
    return line.failed;
}
