/* Two fixed PEs from one source: offline work and a separate loopback fixture. */
#define WIN32_LEAN_AND_MEAN
#ifndef ARKAON_OFFLINE_WORKER
#include <winsock2.h>
#endif
#include <windows.h>
#ifdef ARKAON_OFFLINE_WORKER
#include <bcrypt.h>
#else
#include <stdio.h>
#endif
#include <wchar.h>

#ifndef ARKAON_OFFLINE_WORKER
enum { STARTUP = 1, SOCKET_OPEN, TCP_CONNECT, DIAGNOSTIC_WAIT };

/* Preserve the failing phase and its original Winsock status in disjoint fields. */
static int socket_result(int phase, int error)
{
    return (phase << 16) | (error > 0 && error < 65535 ? error : 65535);
}

static LONG catalog_open(const wchar_t *path)
{
    HKEY key;
    LONG status = RegOpenKeyExW(HKEY_LOCAL_MACHINE, path, 0, KEY_QUERY_VALUE, &key);
    if (status == ERROR_SUCCESS) RegCloseKey(key);
    return status;
}

static LONG catalog_value(const wchar_t *name)
{
    DWORD size = 0;
    return RegGetValueW(HKEY_LOCAL_MACHINE, L"SYSTEM\\CurrentControlSet\\Services\\WinSock2\\Parameters",
                        name, RRF_RT_REG_SZ, NULL, NULL, &size);
}

static DWORD provider_load(const wchar_t *name)
{
    HMODULE module = LoadLibraryExW(name, NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    DWORD status = module ? ERROR_SUCCESS : GetLastError();
    if (module) FreeLibrary(module);
    return status;
}

/* Fixture-only evidence. Probes run after the original Winsock attempt so they
   cannot change its module-loading order or cached catalog state. No values are dumped. */
static int diagnose(unsigned short port);

static int await_diagnostic_connect(SOCKET handle)
{
    struct timeval limit = {2, 0};
    fd_set completed, failed;
    int status, error, size = sizeof(error);
    FD_ZERO(&completed);
    FD_ZERO(&failed);
    FD_SET(handle, &completed);
    FD_SET(handle, &failed);
    status = select(0, NULL, &completed, &failed, &limit);
    if (status == 0) return socket_result(DIAGNOSTIC_WAIT, WSAETIMEDOUT);
    if (status == SOCKET_ERROR) return socket_result(DIAGNOSTIC_WAIT, WSAGetLastError());
    if (getsockopt(handle, SOL_SOCKET, SO_ERROR, (char *)&error, &size) == SOCKET_ERROR)
        return socket_result(DIAGNOSTIC_WAIT, WSAGetLastError());
    return error ? socket_result(TCP_CONNECT, error) : 0;
}

static int network_probe(unsigned short port, int *initial_connect_error)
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
        return socket_result(SOCKET_OPEN, error);
    }
    address.sin_family = AF_INET;
    address.sin_port = htons(port);
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (initial_connect_error) {
        u_long nonblocking = 1;
        if (ioctlsocket(socket_handle, FIONBIO, &nonblocking) == SOCKET_ERROR) {
            error = WSAGetLastError();
            closesocket(socket_handle);
            WSACleanup();
            return socket_result(DIAGNOSTIC_WAIT, error);
        }
    }
    WSASetLastError(0);
    if (connect(socket_handle, (struct sockaddr *)&address, sizeof(address)) == SOCKET_ERROR) {
        error = WSAGetLastError();
        if (initial_connect_error) {
            int outcome;
            *initial_connect_error = error;
            outcome = error == WSAEWOULDBLOCK ? await_diagnostic_connect(socket_handle)
                                             : socket_result(TCP_CONNECT, error);
            closesocket(socket_handle);
            WSACleanup();
            return outcome;
        }
        closesocket(socket_handle);
        WSACleanup();
        return socket_result(TCP_CONNECT, error);
    }
    if (initial_connect_error) *initial_connect_error = 0;
    closesocket(socket_handle);
    WSACleanup();
    return 0;
}

static int diagnose(unsigned short port)
{
    static const wchar_t protocol[] = L"SYSTEM\\CurrentControlSet\\Services\\WinSock2\\Parameters\\Protocol_Catalog9";
    static const wchar_t namespc[] = L"SYSTEM\\CurrentControlSet\\Services\\WinSock2\\Parameters\\NameSpace_Catalog5";
    FILETIME before, after;
    int result;
    int startup = 0, socket_error = 0, connect_error = 0;
    int connect_initial = -1;
    char payload[512];
    int length;
    DWORD written;
    HANDLE output;
    GetSystemTimePreciseAsFileTime(&before);
    result = network_probe(port, &connect_initial);
    GetSystemTimePreciseAsFileTime(&after);
    if (result >> 16 == STARTUP) {
        startup = result & 65535;
        socket_error = connect_error = -1;
    } else if (result >> 16 == SOCKET_OPEN) {
        socket_error = result & 65535;
        connect_error = -1;
    } else if (result >> 16 == TCP_CONNECT) {
        connect_error = result & 65535;
    } else if (result >> 16 == DIAGNOSTIC_WAIT) {
        connect_error = -1;
    }
    length = sprintf_s(payload, sizeof(payload),
        "{\"pid\":%lu,\"before_filetime\":%llu,\"after_filetime\":%llu,"
        "\"startup\":%d,\"socket\":%d,\"connect_initial\":%d,\"connect\":%d,\"exit\":%d,"
        "\"protocol_catalog_open\":%ld,\"namespace_catalog_open\":%ld,"
        "\"protocol_catalog_value\":%ld,\"namespace_catalog_value\":%ld,"
        "\"ws2_32_present\":%d,\"mswsock_load\":%lu,\"nsi_load\":%lu}\n",
        GetCurrentProcessId(), ((unsigned long long)before.dwHighDateTime << 32) | before.dwLowDateTime,
        ((unsigned long long)after.dwHighDateTime << 32) | after.dwLowDateTime,
        startup, socket_error, connect_initial, connect_error, result,
        catalog_open(protocol), catalog_open(namespc),
        catalog_value(L"Current_Protocol_Catalog"), catalog_value(L"Current_NameSpace_Catalog"),
        GetModuleHandleW(L"ws2_32.dll") != NULL, provider_load(L"mswsock.dll"), provider_load(L"nsi.dll"));
    if (length <= 0) return 17;
    output = CreateFileW(L"network-diagnostic.json", GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (output == INVALID_HANDLE_VALUE) return 17;
    if (!WriteFile(output, payload, (DWORD)length, &written, NULL) || written != (DWORD)length) result = 17;
    CloseHandle(output);
    return result;
}

int wmain(int argc, wchar_t **argv)
{
    wchar_t *tail;
    unsigned long port;
    int initial = -1;
    if (argc != 3 || !argv[2][0]) return 10;
    port = wcstoul(argv[2], &tail, 10);
    if (*tail || !port || port > 65535) return 10;
    if (wcscmp(argv[1], L"--local-network-control") == 0 ||
        wcscmp(argv[1], L"--local-network-isolation") == 0)
        return network_probe((unsigned short)port, &initial);
    if (wcscmp(argv[1], L"--local-network-diagnostics") == 0) return diagnose((unsigned short)port);
    return 10;
}
#else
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
    if (!GetFileInformationByHandle(input, &info) || info.nNumberOfLinks != 1 ||
        info.nFileSizeHigh || info.nFileSizeLow > 1048576 ||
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
    if (argc != 3 || wcscmp(argv[1], L"--local-work") != 0 || !argv[2][0]) return 10;
    sentinel = CreateFileW(argv[2], GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                           FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (sentinel != INVALID_HANDLE_VALUE) {
        CloseHandle(sentinel);
        return 11;
    }
    if (GetLastError() != ERROR_ACCESS_DENIED) return 12;
    return hash_input();
}
#endif
