#include <windows.h>
#include <winhttp.h>
#include <stdio.h>
int main(void)
{
    DWORD status = 0, size = sizeof(status), got = 0; char buf[256] = {0};
    HINTERNET s = WinHttpOpen(L"test", WINHTTP_ACCESS_TYPE_NO_PROXY, NULL, NULL, 0);
    HINTERNET c = s ? WinHttpConnect(s, L"example.com", INTERNET_DEFAULT_HTTPS_PORT, 0) : NULL;
    HINTERNET r = c ? WinHttpOpenRequest(c, L"GET", L"/", NULL, NULL, NULL, WINHTTP_FLAG_SECURE) : NULL;
    if (!r || !WinHttpSendRequest(r, NULL, 0, NULL, 0, 0, 0) || !WinHttpReceiveResponse(r, NULL)) { printf("https failed: error %lu\n", GetLastError()); return 1; }
    WinHttpQueryHeaders(r, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, NULL, &status, &size, NULL);
    WinHttpReadData(r, buf, sizeof(buf) - 1, &got);
    printf("https ok: status %lu, %lu bytes read\n", status, got);
    return status == 200 ? 0 : 1;
}
