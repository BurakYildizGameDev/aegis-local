#define _CRT_SECURE_NO_WARNINGS
#define WIN32_LEAN_AND_MEAN

#include <windows.h>
#include <string.h>
#include <wchar.h>

/* Denetim kimlikleri (UI Automation ve pencere komutları için). */
#define IDC_INPUT_EDIT 101
#define IDC_BTN_STACK  102
#define IDC_BTN_BUFFER 103
#define IDC_BTN_CLOSE  104

/* /O2 optimizasyonunun taşma ve özyinelemeyi silmesini engellemek için volatile alıcılar. */
static volatile unsigned int g_stack_sink = 0;
static volatile int g_overflow_sink = 0;

/* Komut satırı çalışma kipleri. */
typedef enum {
    CMD_NORMAL = 0,
    CMD_SELF_CHECK,
    CMD_CRASH_STACK,
    CMD_CRASH_BUFFER
} CmdMode;

/*
 * Komut satırı dizesinden bir sonraki belirteci okur; tırnakları ayıklar.
 * Belirteç okunduysa 1, dize bittiyse 0 döner.
 */
static int next_token(const wchar_t **cursor, wchar_t *out, size_t out_cap) {
    const wchar_t *p = *cursor;
    size_t len = 0;

    if (p == NULL || out == NULL || out_cap == 0) {
        return 0;
    }

    while (*p == L' ' || *p == L'\t') {
        p++;
    }
    if (*p == L'\0') {
        *cursor = p;
        return 0;
    }

    if (*p == L'"') {
        p++;
        while (*p != L'\0' && *p != L'"') {
            if (len + 1 < out_cap) {
                out[len++] = *p;
            }
            p++;
        }
        if (*p == L'"') {
            p++;
        }
    } else {
        while (*p != L'\0' && *p != L' ' && *p != L'\t') {
            if (len + 1 < out_cap) {
                out[len++] = *p;
            }
            p++;
        }
    }

    out[len] = L'\0';
    *cursor = p;
    return 1;
}

/*
 * Komut satırında --self-check veya --crash <stack|buffer> bağımsız değişkenlerini çözümler.
 * Yalnızca C çalışma zamanı kullanılır; ek kütüphane gerektirmez.
 */
static CmdMode parse_cmd_mode(const wchar_t *cmd) {
    const wchar_t *p = cmd;
    wchar_t tok[64];

    if (p == NULL) {
        return CMD_NORMAL;
    }

    while (next_token(&p, tok, sizeof(tok) / sizeof(tok[0]))) {
        if (wcscmp(tok, L"--self-check") == 0) {
            return CMD_SELF_CHECK;
        }
        if (wcscmp(tok, L"--crash") == 0) {
            wchar_t target[64];
            if (!next_token(&p, target, sizeof(target) / sizeof(target[0]))) {
                return CMD_NORMAL;
            }
            if (wcscmp(target, L"stack") == 0) {
                return CMD_CRASH_STACK;
            }
            if (wcscmp(target, L"buffer") == 0) {
                return CMD_CRASH_BUFFER;
            }
        }
    }

    return CMD_NORMAL;
}

/*
 * WN01a: Her çağrıda 4 KB yerel dizi ayıran sonsuz özyineleme.
 * 0xC00000FD (STATUS_STACK_OVERFLOW) ile çöker.
 * Üst sınır (1000000) yalnızca MSVC /W4 C4717 uyarısını önlemek içindir;
 * varsayılan 1 MB yığında çok daha önce taşma oluşur.
 * Çağrı sonrası toplama işlemi tail-call optimizasyonunu engeller.
 */
static __declspec(noinline) unsigned int trigger_stack_overflow(unsigned int depth) {
    volatile unsigned char buf[4096];
    if (depth > 1000000u) {
        return 0u;
    }
    buf[0] = (unsigned char)(depth & 0xFFu);
    buf[4095] = (unsigned char)((depth >> 8) & 0xFFu);
    return (unsigned int)buf[0] + (unsigned int)buf[4095] + trigger_stack_overflow(depth + 1u);
}

/*
 * WN01b: 16 baytlık yerel char dizisine sınırsız strcpy kopyası.
 * Metin 64 karakterden uzunsa güvenli derlemede (/GS) çerez bozulur -> __fastfail -> 0xC0000409.
 * Kısa metinde hiçbir şey olmaz; güvensiz derlemede (/GS-) davranış tanımsızdır.
 */
static __declspec(noinline) void copy_to_small_buffer(const char *src) {
    char small_buf[16];
    volatile const char *p = small_buf;
    int acc = 0;
    size_t i;

    strcpy(small_buf, src);
    for (i = 0; i < sizeof(small_buf); i++) {
        acc += (unsigned char)p[i];
    }
    g_overflow_sink = acc;
}

/* EDIT kutusundaki metni okuyup bilerek taşan kopyaya iletir. */
static void trigger_buffer_overflow(HWND hwnd_edit) {
    wchar_t wtext[2048];
    char text[8192];
    int wlen;
    int mlen;

    if (hwnd_edit == NULL) {
        return;
    }

    wlen = GetWindowTextW(hwnd_edit, wtext, (int)(sizeof(wtext) / sizeof(wtext[0])));
    if (wlen <= 0) {
        text[0] = '\0';
    } else {
        mlen = WideCharToMultiByte(CP_UTF8, 0, wtext, -1, text, (int)sizeof(text), NULL, NULL);
        if (mlen <= 0) {
            text[0] = '\0';
        }
    }
    copy_to_small_buffer(text);
}

/* WN01b'yi pencere açmadan 100 karakterlik sabit metinle tetikler. */
static void trigger_buffer_crash(void) {
    char text[101];
    size_t i;

    for (i = 0; i < 100; i++) {
        text[i] = 'A';
    }
    text[100] = '\0';
    copy_to_small_buffer(text);
}

/* Ana pencere ileti işleyicisi. */
static LRESULT CALLBACK WndProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    switch (msg) {
    case WM_CREATE: {
        LPCREATESTRUCTW cs = (LPCREATESTRUCTW)lParam;
        HINSTANCE hInst = cs->hInstance;

        /* Girdi kutusu (kimlik 101) */
        CreateWindowExW(
            WS_EX_CLIENTEDGE,
            L"EDIT",
            L"",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL,
            20, 20, 360, 28,
            hwnd,
            (HMENU)(INT_PTR)IDC_INPUT_EDIT,
            hInst,
            NULL
        );

        /* "Yığın taşması" düğmesi (kimlik 102) */
        CreateWindowExW(
            0,
            L"BUTTON",
            L"Y\x0131\x011f\x0131n ta\x015fmas\x0131",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
            20, 62, 360, 34,
            hwnd,
            (HMENU)(INT_PTR)IDC_BTN_STACK,
            hInst,
            NULL
        );

        /* "Tampon taşması" düğmesi (kimlik 103) */
        CreateWindowExW(
            0,
            L"BUTTON",
            L"Tampon ta\x015fmas\x0131",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
            20, 106, 360, 34,
            hwnd,
            (HMENU)(INT_PTR)IDC_BTN_BUFFER,
            hInst,
            NULL
        );

        /* "Kapat" düğmesi (kimlik 104) */
        CreateWindowExW(
            0,
            L"BUTTON",
            L"Kapat",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
            20, 150, 360, 34,
            hwnd,
            (HMENU)(INT_PTR)IDC_BTN_CLOSE,
            hInst,
            NULL
        );
        return 0;
    }

    case WM_COMMAND:
        if (HIWORD(wParam) == BN_CLICKED) {
            switch (LOWORD(wParam)) {
            case IDC_BTN_STACK:
                g_stack_sink = trigger_stack_overflow(1u);
                return 0;
            case IDC_BTN_BUFFER:
                trigger_buffer_overflow(GetDlgItem(hwnd, IDC_INPUT_EDIT));
                return 0;
            case IDC_BTN_CLOSE:
                DestroyWindow(hwnd);
                return 0;
            default:
                break;
            }
        }
        break;

    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;

    default:
        break;
    }

    return DefWindowProcW(hwnd, msg, wParam, lParam);
}

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE hPrevInstance, LPWSTR lpCmdLine, int nCmdShow) {
    const wchar_t *class_name = L"AegisTargetNativeClass";
    WNDCLASSEXW wc;
    RECT rc;
    HWND hwnd;
    MSG msg;

    (void)hPrevInstance;

    /* Yığın taşınca istisna dağıtımına yer kalmazsa Windows süreci 0xC00000FD yerine 0xC0000005 ile bitiriyor
     * (windows-2022'de her taşmada). Ayrılan pay WN01a'nın çökme kodunu kararlı yapar. */
    {
        ULONG guarantee = 64 * 1024;
        SetThreadStackGuarantee(&guarantee);
    }

    switch (parse_cmd_mode(lpCmdLine)) {
    case CMD_SELF_CHECK:
        return 0;
    case CMD_CRASH_STACK:
        g_stack_sink = trigger_stack_overflow(1u);
        return 0;
    case CMD_CRASH_BUFFER:
        trigger_buffer_crash();
        return 0;
    case CMD_NORMAL:
    default:
        break;
    }

    ZeroMemory(&wc, sizeof(wc));
    wc.cbSize = sizeof(WNDCLASSEXW);
    wc.lpfnWndProc = WndProc;
    wc.hInstance = hInstance;
    wc.hCursor = LoadCursorW(NULL, IDC_ARROW);
    wc.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    wc.lpszClassName = class_name;

    if (RegisterClassExW(&wc) == 0) {
        return 1;
    }

    rc.left = 0;
    rc.top = 0;
    rc.right = 400;
    rc.bottom = 206;
    AdjustWindowRectEx(&rc, WS_OVERLAPPEDWINDOW, FALSE, 0);

    hwnd = CreateWindowExW(
        0,
        class_name,
        L"AegisTargetNative",
        WS_OVERLAPPEDWINDOW,
        CW_USEDEFAULT,
        CW_USEDEFAULT,
        rc.right - rc.left,
        rc.bottom - rc.top,
        NULL,
        NULL,
        hInstance,
        NULL
    );

    if (hwnd == NULL) {
        return 1;
    }

    ShowWindow(hwnd, nCmdShow);
    UpdateWindow(hwnd);

    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        if (!IsDialogMessageW(hwnd, &msg)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }

    return (int)msg.wParam;
}
