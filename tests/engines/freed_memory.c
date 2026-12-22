/* Stands in for Wine's ntdll.so under the engine's own loader (tests/engines/freed_memory.py):
 * allocates blocks of one size from several threads with the Mac's allocator, frees every one,
 * and prints how much of it is still charged to the process.
 *
 *   wine <block size> <threads> <total MiB> [m]     m: sizes from half to one and a half of it
 */
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <mach/mach.h>

static size_t block, per_thread;
static int mixed;

static double footprint(void)
{
    task_vm_info_data_t info;
    mach_msg_type_number_t count = TASK_VM_INFO_COUNT;

    if (task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&info, &count)) return -1;
    return info.phys_footprint / 1048576.0;
}

static void *work(void *arg)
{
    size_t i, n = per_thread / block;
    unsigned int x = (unsigned int)(size_t)arg * 2654435761u + 1;
    void **p = malloc(sizeof(void *) * n);

    for (i = 0; i < n; i++)
    {
        size_t size = block;
        if (mixed)
        {
            x = x * 1103515245u + 12345u;
            size = block / 2 + (x >> 8) % block;
        }
        p[i] = malloc(size);
        memset(p[i], 1, size);
    }
    for (i = 0; i < n; i++) free(p[i]);
    free(p);
    return NULL;
}

__attribute__((visibility("default"))) void __wine_main(int argc, char **argv)
{
    pthread_t threads[64];
    int i, count;
    size_t total;
    double before;

    if (argc < 4) _exit(2);
    block = strtoul(argv[1], NULL, 0);
    count = atoi(argv[2]);
    total = (size_t)atoi(argv[3]) << 20;
    mixed = argc > 4;
    if (!block || count < 1 || count > 64) _exit(2);
    per_thread = total / count;
    before = footprint();
    for (i = 0; i < count; i++) pthread_create(&threads[i], NULL, work, (void *)(size_t)i);
    for (i = 0; i < count; i++) pthread_join(threads[i], NULL);
    usleep(300000);
    printf("page %d left %.0f of %zu\n", getpagesize(), footprint() - before, total >> 20);
    fflush(stdout);
    _exit(0);
}
