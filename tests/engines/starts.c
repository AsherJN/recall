/* Many programs that start at the same moment, again and again (tests/engines/run.py).
 *
 *   starts <rounds> <at once>    each round: that many threads, let go together, each start one program (this one, as
 *                                "starts child") and wait for it. Prints "round N" after each, then "all N rounds".
 *
 * On a Mac each new program sends Wine's server two Mach ports, all to one port of the server's. Wine 12.0-rc1's server
 * threw away those of a program that had been overtaken by another, and later waited for them for good: every Windows
 * program stood still, Battle.net and Overwatch with them. This one then stands still too and prints no more rounds, so
 * whoever runs it needs a time limit. */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>

#define MOST 32
#define CHILD_ENDS_WITH 7

static HANDLE go;
static WCHAR program[MAX_PATH + 16];

static DWORD WINAPI start_one(void *failed)
{
    STARTUPINFOW startup = {sizeof(startup)};
    PROCESS_INFORMATION child;
    WCHAR command[ARRAYSIZE(program)];
    DWORD code = 0;

    lstrcpyW(command, program);
    WaitForSingleObject(go, INFINITE);
    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &child))
    {
        printf("CreateProcess failed: %lu\n", GetLastError());
        InterlockedIncrement(failed);
        return 0;
    }
    WaitForSingleObject(child.hProcess, INFINITE);
    if (!GetExitCodeProcess(child.hProcess, &code) || code != CHILD_ENDS_WITH)
    {
        printf("a program ended with %#lx\n", code);
        InterlockedIncrement(failed);
    }
    CloseHandle(child.hThread);
    CloseHandle(child.hProcess);
    return 0;
}

int main(int argc, char **argv)
{
    int rounds, at_once, round, i;
    HANDLE threads[MOST];
    WCHAR path[MAX_PATH];
    LONG failed = 0;

    if (argc == 2 && !strcmp(argv[1], "child")) return CHILD_ENDS_WITH;
    if (argc != 3 || (rounds = atoi(argv[1])) < 1 || (at_once = atoi(argv[2])) < 1 || at_once > MOST) return 2;
    setvbuf(stdout, NULL, _IONBF, 0);
    GetModuleFileNameW(NULL, path, ARRAYSIZE(path));
    wsprintfW(program, L"\"%s\" child", path);
    go = CreateEventW(NULL, TRUE, FALSE, NULL);
    for (round = 1; round <= rounds; round++)
    {
        ResetEvent(go);
        for (i = 0; i < at_once; i++) threads[i] = CreateThread(NULL, 0, start_one, &failed, 0, NULL);
        SetEvent(go);
        WaitForMultipleObjects(at_once, threads, TRUE, INFINITE);
        for (i = 0; i < at_once; i++) CloseHandle(threads[i]);
        printf("round %d\n", round);
    }
    printf("all %d rounds, %ld failed\n", rounds, failed);
    return failed != 0;
}
