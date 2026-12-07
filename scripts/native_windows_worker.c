/* Fixed Win32 read-only worker; no CLR, shell or caller-supplied executable. */
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <windows.h>
#include <bcrypt.h>
#include <wchar.h>

enum { STARTUP = 1, SOCKET_OPEN, TCP_CONNECT };

/* Preserve the failing phase and its original Winsock status in disjoint fields. */
static int socket_result(int phase, int error)
{
    return (phase << 16) | (error > 0 && error < 65535 ? error : 65535);
}

static int network_probe(unsigned short port, int control)
{
    WSADATA data;
    struct sockaddr_in address = {0};
    int error;
    SOCKET socket_handle;
    error = WSAStartup(MAKEWORD(2, 2), &data);
    if (error != 0) return socket_result(STARTUP, error);
    WSASetLastError(0);
    socket_handle = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (socket_handle == INVALID_SOCKET) {
        error = WSAGetLastError();
        WSACleanup();
        return !control && error == WSAEACCES ? 0 : socket_result(SOCKET_OPEN, error);
    }
    address.sin_family = AF_INET;
    address.sin_port = htons(port);
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    WSASetLastError(0);
    if (connect(socket_handle, (struct sockaddr *)&address, sizeof(address)) == SOCKET_ERROR) {
        error = WSAGetLastError();
        closesocket(socket_handle);
        WSACleanup();
        return !control && error == WSAEACCES ? 0 : socket_result(TCP_CONNECT, error);
    }
    closesocket(socket_handle);
    WSACleanup();
    return control ? 0 : 13;
}

static int hash_input(void)
{
    static const char digits[] = "0123456789abcdef";
    HANDLE input, output = INVALID_HANDLE_VALUE;
    BCRYPT_ALG_HANDLE algorithm = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    BY_HANDLE_FILE_INFORMATION info;
    unsigned char data[4096], digest[32];
    char encoded[64];
    DWORD got, used = 0, index;
    int result = 14;
    input = CreateFileW(L"input.txt", GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                        FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (input == INVALID_HANDLE_VALUE) return result;
    if (!GetFileInformationByHandle(input, &info) || info.nFileSizeHigh || info.nFileSizeLow > 1048576 ||
        (info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY))) goto done;
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0) goto done;
    do {
        if (!ReadFile(input, data, sizeof(data), &got, NULL)) goto done;
        used += got;
        if (used > 1048576 || BCryptHashData(hash, data, got, 0) < 0) goto done;
    } while (got);
    if (BCryptFinishHash(hash, digest, sizeof(digest), 0) < 0) goto done;
    for (index = 0; index < sizeof(digest); ++index) {
        encoded[2 * index] = digits[digest[index] >> 4];
        encoded[2 * index + 1] = digits[digest[index] & 15];
    }
    output = CreateFileW(L"result.txt", GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (output != INVALID_HANDLE_VALUE && WriteFile(output, encoded, sizeof(encoded), &got, NULL) &&
        got == sizeof(encoded) && FlushFileBuffers(output)) result = 0;
done:
    if (output != INVALID_HANDLE_VALUE) CloseHandle(output);
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    CloseHandle(input);
    return result;
}

int wmain(int argc, wchar_t **argv)
{
    HANDLE sentinel;
    wchar_t *tail;
    unsigned long port;
    int error;
    if (argc != 3 || !argv[1][0]) return 10;
    port = wcstoul(argv[2], &tail, 10);
    if (*tail || !port || port > 65535) return 10;
    if (wcscmp(argv[1], L"--local-network-control") == 0) return network_probe((unsigned short)port, 1);
    sentinel = CreateFileW(argv[1], GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                           FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (sentinel != INVALID_HANDLE_VALUE) {
        CloseHandle(sentinel);
        return 11;
    }
    if (GetLastError() != ERROR_ACCESS_DENIED) return 12;
    error = network_probe((unsigned short)port, 0);
    if (error != 0) return error;
    return hash_input();
}
