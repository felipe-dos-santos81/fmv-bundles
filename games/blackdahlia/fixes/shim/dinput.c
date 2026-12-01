/* dinput.dll for Black Dahlia (BD_WIN.EXE 1.10, English).
 * The game normally reads the mouse through DirectInput on its own thread. In Wine on a Mac that
 * thread dies at about half the launches, and relative movement drifts from an unlocked pointer.
 * The game also has a WH_MOUSE path (its /W switch) that follows the pointer. This DLL loads instead
 * of dinput, selects that path in memory, and gives it coordinates scaled by cnc-ddraw. */
#include <windows.h>

#define MOVE_CB    0x440ea8   /* timer callback: move the game cursor */
#define ANIMATE_CB 0x471cd0   /* timer callback: animate it */
#define POLL       0x44ece4   /* the game thread's input poll */
#define SET_BUTTONS 0x4431f0  /* eax = buttons now held */
/* The mouse hook's results (window thread) and the state they are applied to (game thread). */
#define SEEN     (*(volatile BYTE *)0x4a50e0)    /* 0: the hook has news for MOVE_CB */
#define DELTA_Y  (*(volatile LONG *)0x4a50ec)
#define DELTA_X  (*(volatile LONG *)0x4a50f0)
#define PRESSED  ((volatile LONG *)0x4a50f4)     /* buttons pressed, collected */
#define APPLIED  (*(volatile DWORD *)0x499c30)   /* buttons held, as the game last saw them */
#define GAME_Y   (*(volatile LONG *)0x49a0dc)
#define GAME_X   (*(volatile LONG *)0x49a0e0)
#define STR2(x) #x
#define STR(x) STR2(x)

static volatile LONG last_x, last_y;
static volatile BOOL fresh, known;    /* a new last_x, last_y; any at all */
/* cnc-ddraw hooks these two calls, so the result is in the game's 640x480 coordinates. */
static BOOL WINAPI game_pos(HWND w, POINT *p)
{
    BOOL ok = GetCursorPos(p) && ScreenToClient(w, p);
    if (ok) { last_x = p->x; last_y = p->y; fresh = known = TRUE; }
    return ok;
}

/* Two timer callbacks move and animate the game cursor on their own thread, guarded by plain counters
 * that only work on one CPU; on several they leave ghost cursors behind. Run them instead from the
 * game thread's input poll. If it has not polled for 100 ms, the timer thread runs them as before.
 * shortcut: that fallback can still race with the game thread's own drawing (a ghost cursor, seen at
 * worst while the game is not polling); a real lock around its drawing is the upgrade. */
static volatile LONG busy;
static volatile BOOL move, animate;
static volatile DWORD polled;

/* The hook and the game hand over without a lock, 20 times a second, so a last move could be lost, and
 * so could a tap that ends between two updates. Aim at the last pointer seen, and deliver such a tap as
 * a press now; MOVE_CB releases it at the next update. */
static void move_cursor(void)
{
    DWORD tap, pressed = InterlockedExchange(PRESSED, 0);
    if (known && (fresh || !SEEN)) {
        fresh = FALSE;
        DELTA_X = last_x - GAME_X; DELTA_Y = last_y - GAME_Y;
        SEEN = 0;
    }
    __asm__ volatile ("pushal; call *%0; popal" :: "r"(MOVE_CB) : "memory", "cc");
    tap = pressed & ~APPLIED;
    if (!tap) return;
    APPLIED |= tap;
    __asm__ volatile ("pushal; call *%%ecx; popal" :: "a"(APPLIED), "c"(SET_BUTTONS) : "memory", "cc");
}

static void run(void)
{
    if (InterlockedExchange(&busy, 1)) return;
    if (move) { move = FALSE; move_cursor(); }
    if (animate) { animate = FALSE; __asm__ volatile ("pushal; call *%0; popal" :: "r"(ANIMATE_CB) : "memory", "cc"); }
    InterlockedExchange(&busy, 0);
}
/* Read polled before the clock: the other way round, a poll in between wraps the difference. */
static void late(void) { DWORD p = polled; if (GetTickCount() - p > 100) run(); }
void __cdecl t_move(void) { move = TRUE; late(); }
void __cdecl t_animate(void) { animate = TRUE; late(); }
void __cdecl t_poll(void) { polled = GetTickCount(); run(); }
/* The game (Watcom) expects every register kept. n_poll replays the 5 bytes its jump replaced. */
void n_move(void); void n_animate(void); void n_poll(void);
__asm__ (".globl _n_move\n_n_move: pushal; pushfl; call _t_move; popfl; popal; ret\n"
         ".globl _n_animate\n_n_animate: pushal; pushfl; call _t_animate; popfl; popal; ret\n"
         ".globl _n_poll\n_n_poll: pushal; pushfl; call _t_poll; popfl; popal\n"
         "push %ebx; push %ecx; push %edx; push %esi; push %edi; push $" STR(POLL) " + 5; ret\n");

/* The sound code sometimes reads past the end of the game's 9 MB block and crashes: leave
 * spare room after every block.
 * shortcut: 1 MB covers the one overread seen (28 KB); it hides the read, it does not fix the cause. */
static void *WINAPI roomy(void *at, SIZE_T n, DWORD type, DWORD prot) { return VirtualAlloc(at, at ? n : n + 0x100000, type, prot); }

/* Replaces n bytes of the game, only if they are the expected ones. */
static BOOL patch(BYTE *at, const void *from, const void *to, int n)
{
    DWORD old;
    if (memcmp(at, from, n) || !VirtualProtect(at, n, PAGE_EXECUTE_READWRITE, &old)) return FALSE;
    memcpy(at, to, n);
    return VirtualProtect(at, n, old, &old);
}

HRESULT WINAPI DirectInputCreateA(HINSTANCE i, DWORD v, void **o, void *u) { return E_FAIL; }

BOOL WINAPI DllMain(HINSTANCE self, DWORD why, void *x)
{
    void *const real = VirtualAlloc, *const mine = roomy;
    const DWORD move_cb = MOVE_CB, animate_cb = ANIMATE_CB;
    void *const my_move = n_move, *const my_animate = n_animate;
    BYTE jump[5] = { 0xe9 }, call[7] = { 0xe8, 0, 0, 0, 0, 0x90, 0x90 };
    if (why != DLL_PROCESS_ATTACH) return TRUE;
    DisableThreadLibraryCalls(self);
    *(DWORD *)(call + 1) = (DWORD)game_pos - 0x440fe6;
    *(DWORD *)(jump + 1) = (DWORD)n_poll - (POLL + 5);
    if (patch((BYTE *)0x440fe1, "\x2e\xff\x15\x4c\x84\x4b", call, 7) &&                  /* ScreenToClient */
        patch((BYTE *)0x40357e, "\x74\x0c", "\x90\x90", 2) &&                              /* always /W mouse */
        patch((BYTE *)POLL, "\x53\x51\x52\x56\x57", jump, 5) &&
        patch((BYTE *)0x441168, &move_cb, &my_move, 4) &&
        patch((BYTE *)0x471d2c, &animate_cb, &my_animate, 4) &&
        patch((BYTE *)0x4b87f0, &real, &mine, 4)) return TRUE;                             /* VirtualAlloc */
    MessageBoxA(0, "dinput.dll expects the English BD_WIN.EXE 1.10.", "Black Dahlia", MB_ICONERROR);
    return FALSE;
}
