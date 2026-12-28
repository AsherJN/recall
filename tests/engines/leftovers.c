/* Sends more than a connection can take at once, as Overwatch does when a Workshop code is imported (#105).
 *
 * Windows accepts all of a non-blocking send; Wine keeps the bytes that didn't fit and sends them later, often
 * while the thread is in the middle of something else. Wine put its record of that send right behind the bytes,
 * and with 3 of every 16 leftover sizes an ARM processor refuses to write to it there: the thread ended and the
 * game's picture froze for good. So this tries 32 sizes in a row, on this Mac only (127.0.0.1), and checks that
 * every byte arrives. A second thread ends the program when the first stands still, and says at which size. */
#include <winsock2.h>
#include <ws2tcpip.h>
#include <stdio.h>
#include <string.h>

#define SIZES 32
#define BASE 400000   /* far more than the two 32 KB buffers below hold */

static SOCKET receiver;
static volatile LONG reading, received, wrong, step;

static unsigned char byte_at(unsigned int position)
{
    return (unsigned char)(position * 7 + (position >> 8));
}

static DWORD WINAPI read_all(void *unused)
{
    static unsigned char data[65536];
    unsigned int position = 0;
    int got, i;

    for (;;)
    {
        while (!reading) Sleep(1);
        if ((got = recv(receiver, (char *)data, sizeof(data), 0)) <= 0) return 0;
        for (i = 0; i < got; i++) if (data[i] != byte_at(position++)) InterlockedIncrement(&wrong);
        InterlockedExchangeAdd(&received, got);
    }
}

static DWORD WINAPI watch(void *unused)
{
    LONG seen = -1;
    int still = 0;

    while (still < 20)
    {
        Sleep(500);
        still = step == seen ? still + 1 : 0;
        seen = step;
    }
    printf("froze at size %d+%ld\n", BASE, seen);
    fflush(stdout);
    TerminateProcess(GetCurrentProcess(), 5);
    return 0;
}

int main(void)
{
    static char data[BASE + SIZES];
    struct sockaddr_in address = {0};
    int length = sizeof(address), room = 32768, on = 1, size, i;
    unsigned int position = 0;
    volatile double busy = 1;
    u_long nonblocking = 1;
    SOCKET listener, sender;
    WSADATA wsa;

    setvbuf(stdout, NULL, _IONBF, 0);
    WSAStartup(MAKEWORD(2, 2), &wsa);
    listener = socket(AF_INET, SOCK_STREAM, 0);
    sender = socket(AF_INET, SOCK_STREAM, 0);
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(listener, (struct sockaddr *)&address, sizeof(address)) || getsockname(listener, (struct sockaddr *)&address, &length) ||
        listen(listener, 1) || connect(sender, (struct sockaddr *)&address, sizeof(address)) ||
        (receiver = accept(listener, NULL, NULL)) == INVALID_SOCKET)
    {
        printf("no connection, error %d\n", WSAGetLastError());
        return 2;
    }
    /* Fixed buffers: the Mac would otherwise grow them until everything fits, and nothing would be left over. */
    setsockopt(sender, SOL_SOCKET, SO_SNDBUF, (char *)&room, sizeof(room));
    setsockopt(receiver, SOL_SOCKET, SO_RCVBUF, (char *)&room, sizeof(room));
    setsockopt(sender, IPPROTO_TCP, TCP_NODELAY, (char *)&on, sizeof(on));
    ioctlsocket(sender, FIONBIO, &nonblocking);
    CreateThread(NULL, 0, read_all, NULL, 0, NULL);
    CreateThread(NULL, 0, watch, NULL, 0, NULL);

    for (step = 0; step < SIZES; InterlockedIncrement(&step))
    {
        size = BASE + step;
        for (i = 0; i < size; i++) data[i] = byte_at(position + i);
        reading = 0;   /* nobody reads, so the connection fills and the rest is left over */
        Sleep(20);
        if ((i = send(sender, data, size, 0)) != size)
        {
            printf("size %d: send returned %d, error %d\n", size, i, WSAGetLastError());
            return 3;
        }
        memset(data, 0, sizeof(data));   /* the program may reuse its buffer at once */
        position += size;
        reading = 1;
        /* Busy in its own code while the rest goes out, as a game's main thread is. */
        while (received != (LONG)position) busy = busy * 1.0000001 + 1;
    }
    printf("sizes %d wrong bytes %ld\n", SIZES, wrong);
    return wrong != 0;
}
