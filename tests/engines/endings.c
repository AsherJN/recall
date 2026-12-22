/* endings.exe quit|code N|crash|terminate N|wait SECONDS: ends in one known way, for the exit record check (REC-155);
 * wait stays alive first, to stand in for a running game. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
int main(int argc, char **argv) {
    const char *how = argc > 1 ? argv[1] : "quit";
    if (!strcmp(how, "crash")) { volatile int *nowhere = (volatile int *)0x10; *nowhere = 1; }
    if (!strcmp(how, "terminate")) TerminateProcess(GetCurrentProcess(), argc > 2 ? atoi(argv[2]) : 7);
    if (!strcmp(how, "code")) return argc > 2 ? atoi(argv[2]) : 3;
    if (!strcmp(how, "wait")) Sleep(1000 * (argc > 2 ? atoi(argv[2]) : 30));
    return 0;
}
