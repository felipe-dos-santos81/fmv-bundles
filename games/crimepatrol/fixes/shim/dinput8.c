/* dinput8.dll for Crime Patrol (Digital Leisure, 2003; CP.exe SHA-256 aedb8805...).
 * CP.exe plays its clips through DirectShow, in frames (TIME_FORMAT_FRAME) and by swapping clips inside one
 * filter graph. Wine's DirectShow has no MPEG-1 decoder without GStreamer, refuses frames, and leaves the picture
 * black or misplaced after a swap. This DLL loads instead of dinput8 and answers the few DirectShow calls that
 * the game makes with its own player (pl_mpeg.h, MIT). It also, in memory:
 * - makes the window 4:3: "Double" (the size at start) is about 1280x960, "Normal" 960x720.
 * - starts with "Move Mouse on Reload" off, so that the game leaves the pointer alone (R turns it on).
 * - starts with "Transparent Bullet Display" off, because the display is white when transparent (T turns it on).
 * Build: tools/build_shims.sh. -DPROBE logs to C:\probe.log and runs C:\script.txt. */
#define COBJMACROS
#include <stdio.h>
#include <stdlib.h>
#include <initguid.h>
#include <windows.h>
#include <mmsystem.h>
#include <dshow.h>
#define PL_MPEG_IMPLEMENTATION
#include "pl_mpeg.h"

/* options that start on: the variable, its menu item in the resources (flags, id), and the id */
static const struct { LONG *on; WORD *item; WORD id; } OFF[] = {
    { (LONG *)0x40e010, (WORD *)0x412448, 0x9c5e },      /* move mouse on reload */
    { (LONG *)0x40e06c, (WORD *)0x41237e, 0x9c5f },      /* transparent bullet display */
};
#define IAT_COCREATE ((void **)0x40d18c)
#define REGISTER_ROT ((BYTE *)0x404540)     /* registers the graph for debuggers; not a real COM object here */
static BYTE *const SIZES[] = { (BYTE *)0x403a88, (BYTE *)0x407e87 };  /* push 1.5f: first clip, leaving full screen */
/* The game multiplies this by 1.5 or 2 and forgets its menu bar; x2 gives a client area of about 1280x960. */
#define VIDEO_W 643
#define VIDEO_H 493
#define FPS (30000.0 / 1001)                /* all 285 clips */
#define LEAD 0.25                           /* seconds of sound queued ahead */

#ifdef PROBE
static void probe(const char *fmt, ...)
{
    static FILE *f; va_list a;
    if (!f && !(f = fopen("C:\\probe.log", "a"))) return;
    fprintf(f, "%lu ", GetTickCount()); va_start(a, fmt); vfprintf(f, fmt, a); va_end(a); fflush(f);
}
#else
#define probe(...) ((void)0)
#endif

/* ---- player. Everything below is guarded by cs, except the sound device, which only the worker and
 * cs holders touch. The worker decodes; the window's thread paints. */
enum { STOPPED, PAUSED, RUNNING };
static CRITICAL_SECTION cs;
static plm_t *clip;
static int state, muted, complete;          /* complete: 0 no, 1 to be fetched by GetEvent, 2 fetched */
static double base_pos, end_pos;            /* end_pos: known once the last frame is decoded, else -1 */
static LARGE_INTEGER base_tick, freq;
static BYTE pixels[2048 * 1024 * 4];        /* newest frame, BGRA */
static int pw, ph;
static plm_frame_t *next;                   /* decoded, not due yet */
static HWND owner, notify;
static UINT notify_msg;
static WNDPROC old_proc;
#define WM_FRAME (WM_APP + 77)

#define NBUF 24
static HWAVEOUT wave;
static int wave_rate;
static WAVEHDR hdr[NBUF];
static short pcm[NBUF][PLM_AUDIO_SAMPLES_PER_FRAME * 2];

static double position(void)
{
    LARGE_INTEGER now;
    double p = base_pos;
    if (state == RUNNING) {
        QueryPerformanceCounter(&now);
        p += (double)(now.QuadPart - base_tick.QuadPart) / freq.QuadPart;
    }
    return end_pos >= 0 && p > end_pos ? end_pos : p;
}

static void set_state(int s)
{
    base_pos = position();
    QueryPerformanceCounter(&base_tick);
    state = s;
    if (!wave) return;
    if (s == RUNNING) waveOutRestart(wave); else waveOutPause(wave);
}

static void show(plm_frame_t *f)
{
    if (!f || f->width * f->height * 4 > sizeof(pixels)) return;
    pw = f->width; ph = f->height;
    plm_frame_to_bgra(f, pixels, pw * 4);
    if (owner) PostMessageA(owner, WM_FRAME, 0, 0);
}

static void flush_sound(void)
{
    if (wave) { waveOutReset(wave); waveOutPause(wave); }
}

static void fetch(void)                     /* decode the next frame into `next` */
{
    next = plm_decode_video(clip);
    if (!next && end_pos < 0) end_pos = plm_video_get_time(clip->video_decoder);
}

static void seek(double t)
{
    if (!clip) return;
    flush_sound();
    base_pos = t; end_pos = -1; complete = 0;
    QueryPerformanceCounter(&base_tick);
    if (t <= 0) { plm_rewind(clip); fetch(); if (next) show(next); fetch(); }
    else {
        /* plm_seek also lines the sound up; its frame comes back through the callback, see on_video */
        plm_seek(clip, t - 0.5 / FPS, TRUE);
        fetch();
    }
    if (state == RUNNING && wave) waveOutRestart(wave);
}

static void on_video(plm_t *p, plm_frame_t *f, void *user) { show(f); }
static void on_audio(plm_t *p, plm_samples_t *s, void *user);

static void load(const WCHAR *path)
{
    char name[MAX_PATH];
    EnterCriticalSection(&cs);
    if (clip) plm_destroy(clip);
    flush_sound();
    next = NULL; end_pos = -1; base_pos = 0; complete = 0;
    WideCharToMultiByte(CP_ACP, 0, path, -1, name, sizeof(name), NULL, NULL);
    clip = plm_create_with_filename(name);
    if (clip && !plm_has_headers(clip)) { plm_destroy(clip); clip = NULL; }
    if (clip) {
        plm_set_loop(clip, FALSE);
        /* Eleven clips name only the video in their first system header; they have sound all the same. */
        if (!clip->audio_decoder) {
            clip->audio_enabled = TRUE;
            clip->audio_packet_type = PLM_DEMUX_PACKET_AUDIO_1;
            clip->audio_buffer = plm_buffer_create_with_capacity(PLM_BUFFER_DEFAULT_SIZE);
            plm_buffer_set_load_callback(clip->audio_buffer, plm_read_audio_packet, clip);
            clip->audio_decoder = plm_audio_create_with_buffer(clip->audio_buffer, TRUE);
        }
        plm_set_video_decode_callback(clip, on_video, NULL);
        plm_set_audio_decode_callback(clip, on_audio, NULL);
        seek(0);
    }
    probe("load %s: %s\n", name, clip ? "ok" : "FAILED");
    LeaveCriticalSection(&cs);
}

static void unload(void)
{
    EnterCriticalSection(&cs);
    if (clip) plm_destroy(clip);
    clip = NULL; next = NULL; state = STOPPED; base_pos = 0; end_pos = -1; complete = 0;
    flush_sound();
    LeaveCriticalSection(&cs);
}

static void play(plm_samples_t *s)          /* queue one block of sound */
{
    int i, j, rate = plm_get_samplerate(clip);
    if (!wave || rate != wave_rate) {
        WAVEFORMATEX wf = { WAVE_FORMAT_PCM, 2, rate, rate * 4, 4, 16, 0 };
        if (wave) { waveOutReset(wave); waveOutClose(wave); wave = NULL; }
        memset(hdr, 0, sizeof(hdr));
        wave_rate = rate;
        if (waveOutOpen(&wave, WAVE_MAPPER, &wf, 0, 0, CALLBACK_NULL)) { wave = NULL; return; }
        for (i = 0; i < NBUF; i++) {
            hdr[i].lpData = (char *)pcm[i];
            hdr[i].dwBufferLength = sizeof(pcm[i]);
            waveOutPrepareHeader(wave, &hdr[i], sizeof(hdr[i]));
        }
        if (state != RUNNING) waveOutPause(wave);
    }
    for (i = 0; i < NBUF && (hdr[i].dwFlags & WHDR_INQUEUE); i++) ;
    if (i == NBUF) return;
    for (j = 0; j < PLM_AUDIO_SAMPLES_PER_FRAME * 2; j++) {
        float v = muted ? 0 : s->interleaved[j] * 32767;
        pcm[i][j] = v > 32767 ? 32767 : v < -32768 ? -32768 : (short)v;
    }
    waveOutWrite(wave, &hdr[i], sizeof(hdr[i]));
}

static void on_audio(plm_t *p, plm_samples_t *s, void *user) { play(s); }

static int sound_slot(void)
{
    int i;
    for (i = 0; i < NBUF; i++) if (!(hdr[i].dwFlags & WHDR_INQUEUE)) return TRUE;
    return FALSE;
}

static DWORD WINAPI worker(void *arg)
{
    for (;; Sleep(4)) {
        double pos;
        plm_samples_t *s;
        EnterCriticalSection(&cs);
        if (clip && state == RUNNING) {
            pos = position();
            while (clip->audio_decoder && sound_slot() && plm_audio_get_time(clip->audio_decoder) < pos + LEAD) {
                if (!(s = plm_decode_audio(clip))) break;
                if (s->time + 0.03 >= pos) play(s);      /* late sound is dropped */
            }
            /* the decoder reuses its buffers, so show a frame before decoding on, unless it is already late */
            while (next && next->time <= pos) {
                if (next->time + 1 / FPS > pos) show(next);
                fetch();
            }
            if (!next && end_pos >= 0 && pos >= end_pos && !complete) {
                complete = 1;
                probe("complete at %.3f\n", pos);
                if (notify) PostMessageA(notify, notify_msg, 0, 0);
            }
        }
        LeaveCriticalSection(&cs);
    }
    return 0;
}

/* Paint the newest frame over the whole client area, smoothed. */
static void paint(HWND w, HDC dc)
{
    static DWORD *out; static int ow, oh;
    BITMAPINFO bi = { { sizeof(BITMAPINFOHEADER) } };
    RECT r;
    int x, y, cw, ch;
    GetClientRect(w, &r);
    cw = r.right; ch = r.bottom;
    if (cw <= 0 || ch <= 0) return;
    EnterCriticalSection(&cs);
    if (cw != ow || ch != oh) {
        free(out);
        if (!(out = calloc(cw * ch, 4))) { ow = oh = 0; LeaveCriticalSection(&cs); return; }
        ow = cw; oh = ch;
    }
    if (pw) for (y = 0; y < ch; y++) {
        int sy = y * (((ph - 1) << 8) / ch), fy = sy & 255;
        const BYTE *a = pixels + (sy >> 8) * pw * 4, *b = a + pw * 4;
        int step = ((pw - 1) << 8) / cw, sx = 0;
        BYTE *d = (BYTE *)(out + y * cw);
        for (x = 0; x < cw; x++, sx += step, d += 4) {
            const BYTE *p = a + (sx >> 8) * 4, *q = b + (sx >> 8) * 4;
            int fx = sx & 255, i;
            for (i = 0; i < 3; i++)
                d[i] = ((p[i] * (256 - fx) + p[i + 4] * fx) * (256 - fy) + (q[i] * (256 - fx) + q[i + 4] * fx) * fy) >> 16;
        }
    }
    LeaveCriticalSection(&cs);
    bi.bmiHeader.biWidth = cw; bi.bmiHeader.biHeight = -ch;
    bi.bmiHeader.biPlanes = 1; bi.bmiHeader.biBitCount = 32;
    SetDIBitsToDevice(dc, 0, 0, cw, ch, 0, 0, 0, ch, out, &bi, DIB_RGB_COLORS);
}

static LRESULT CALLBACK owner_proc(HWND w, UINT m, WPARAM wp, LPARAM lp)
{
    LRESULT r;
    HDC dc;
    if (m == WM_ERASEBKGND && pw) return 1;
    if (m == WM_FRAME) {
        MSG other;
        while (PeekMessageA(&other, w, WM_FRAME, WM_FRAME, PM_REMOVE)) ;   /* only the newest matters */
    } else {
        r = CallWindowProcA(old_proc, w, m, wp, lp);
        if (m != WM_PAINT) return r;
    }
    dc = GetDC(w);
    paint(w, dc);
    ReleaseDC(w, dc);
    return 0;
}

#ifdef PROBE
/* Runs C:\\script.txt: "wait ms", "click x y" and "reload x y" (client pixels), "key vk", "frame n" (wait for it), all without touching the pointer. */
static DWORD WINAPI script(void *arg)
{
    FILE *f = fopen("C:\\script.txt", "r");
    char verb[16], rest[64];
    int a, b;
    while (f && fscanf(f, "%15s %63[^\n]", verb, rest) == 2) {
        a = b = 0; sscanf(rest, "%d %d", &a, &b);
        probe("script: %s %s\n", verb, rest);
        if (!strcmp(verb, "wait")) Sleep(a);
        if (!strcmp(verb, "click")) { PostMessageA(owner, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(a, b)); PostMessageA(owner, WM_LBUTTONUP, 0, MAKELPARAM(a, b)); }
        if (!strcmp(verb, "reload")) { PostMessageA(owner, WM_RBUTTONDOWN, MK_RBUTTON, MAKELPARAM(a, b)); PostMessageA(owner, WM_RBUTTONUP, 0, MAKELPARAM(a, b)); }
        if (!strcmp(verb, "frame")) while (state != RUNNING || position() * FPS < a || position() * FPS > a + 30) Sleep(2);
        if (!strcmp(verb, "key")) PostMessageA(owner, WM_KEYDOWN, a, 0);
    }
    return 0;
}
#endif

/* ---- the DirectShow calls CP.exe makes. Slots are vtable offsets / 4; any other call is a bug. */
static HRESULT WINAPI unexpected(void *self)
{
    MessageBoxA(NULL, "Unexpected DirectShow call.", "Crime Patrol", MB_ICONERROR);
    ExitProcess(1);
}
static ULONG WINAPI ref(void *self) { return 1; }
static HRESULT WINAPI ok1(void *self, LONG_PTR a) { return S_OK; }
static HRESULT WINAPI ok2(void *self, LONG_PTR a, LONG_PTR b) { return S_OK; }
static HRESULT WINAPI ok3(void *self, LONG_PTR a, LONG_PTR b, LONG_PTR c) { return S_OK; }
static HRESULT WINAPI ok4(void *self, LONG_PTR a, LONG_PTR b, LONG_PTR c, LONG_PTR d) { return S_OK; }

typedef struct { void **vt; } Obj;
#define OBJ(name) static void *name##_vt[64]; static Obj name = { name##_vt }
OBJ(graph); OBJ(control); OBJ(event); OBJ(seeking); OBJ(window); OBJ(audio); OBJ(video); OBJ(filter); OBJ(pin); OBJ(filters);

static HRESULT WINAPI graph_qi(void *self, REFIID iid, void **out)
{
    *out = IsEqualGUID(iid, &IID_IMediaControl) ? &control : IsEqualGUID(iid, &IID_IMediaEventEx) ? &event
         : IsEqualGUID(iid, &IID_IMediaSeeking) ? &seeking : IsEqualGUID(iid, &IID_IVideoWindow) ? &window
         : IsEqualGUID(iid, &IID_IBasicAudio) ? &audio : IsEqualGUID(iid, &IID_IBasicVideo) ? &video : (Obj *)NULL;
    return *out ? S_OK : E_NOINTERFACE;
}
static ULONG WINAPI graph_release(void *self) { unload(); return 0; }
static WCHAR pending[MAX_PATH];
static HRESULT WINAPI graph_render_file(void *self, const WCHAR *path, const WCHAR *list)
{
    load(path);
    return clip ? S_OK : VFW_E_NOT_FOUND;
}
static HRESULT WINAPI graph_add_source(void *self, const WCHAR *path, const WCHAR *name, void **out)
{
    lstrcpynW(pending, path, MAX_PATH);
    *out = &filter;
    return S_OK;
}
static HRESULT WINAPI graph_render(void *self, void *p) { return graph_render_file(self, pending, NULL); }
static HRESULT WINAPI graph_enum(void *self, void **out) { *out = &filters; return S_OK; }
static HRESULT WINAPI filter_find_pin(void *self, const WCHAR *name, void **out) { *out = &pin; return S_OK; }
static HRESULT WINAPI filters_next(void *self, ULONG n, void **out, ULONG *got) { return S_FALSE; }
static HRESULT WINAPI filters_skip(void *self, ULONG n) { return S_FALSE; }
static HRESULT WINAPI filters_reset(void *self) { return S_OK; }

static HRESULT go(int s) { EnterCriticalSection(&cs); set_state(s); probe("state %d at frame %d\n", s, (int)(base_pos * FPS + 0.01)); LeaveCriticalSection(&cs); return S_OK; }
static HRESULT WINAPI control_run(void *self) { return go(RUNNING); }
static HRESULT WINAPI control_pause(void *self) { return go(PAUSED); }
static HRESULT WINAPI control_stop(void *self) { return go(STOPPED); }

static HRESULT WINAPI event_notify(void *self, OAHWND w, LONG msg, LONG_PTR lp) { notify = (HWND)w; notify_msg = msg; return S_OK; }
static HRESULT WINAPI event_get(void *self, LONG *code, LONG_PTR *a, LONG_PTR *b, LONG timeout)
{
    HRESULT hr = E_ABORT;
    *code = 0; *a = *b = 0;
    EnterCriticalSection(&cs);
    if (complete == 1) { complete = 2; *code = EC_COMPLETE; hr = S_OK; }
    LeaveCriticalSection(&cs);
    return hr;
}

static HRESULT WINAPI seeking_get(void *self, LONGLONG *frame)
{
    EnterCriticalSection(&cs);
    *frame = (LONGLONG)(position() * FPS + 0.01);
    LeaveCriticalSection(&cs);
    return S_OK;
}
static HRESULT WINAPI seeking_set(void *self, LONGLONG *cur, DWORD cf, LONGLONG *stop, DWORD sf)
{
    if (!(cf & AM_SEEKING_AbsolutePositioning)) return S_OK;
    EnterCriticalSection(&cs);
    probe("seek to frame %d from %p\n", (int)*cur, __builtin_return_address(0));
    seek((double)(*cur < 0 ? 0 : *cur) / FPS);
    LeaveCriticalSection(&cs);
    return S_OK;
}

static HRESULT WINAPI window_owner(void *self, OAHWND w)
{
    if (owner && (HWND)w != owner) { SetWindowLongA(owner, GWL_WNDPROC, (LONG)old_proc); owner = NULL; pw = 0; }
    if (w && !owner) {
        old_proc = (WNDPROC)SetWindowLongA((HWND)w, GWL_WNDPROC, (LONG)owner_proc);
        owner = (HWND)w;
        PostMessageA(owner, WM_FRAME, 0, 0);
    }
    return S_OK;
}
static HRESULT WINAPI audio_put(void *self, LONG v) { muted = v <= -10000; return S_OK; }
static HRESULT WINAPI audio_get(void *self, LONG *v) { *v = muted ? -10000 : 0; return S_OK; }
static HRESULT WINAPI video_size(void *self, LONG *w, LONG *h) { *w = VIDEO_W; *h = VIDEO_H; return S_OK; }

static HRESULT WINAPI create(REFCLSID clsid, IUnknown *outer, DWORD ctx, REFIID iid, void **out)
{
    static HANDLE thread;
    if (!IsEqualGUID(clsid, &CLSID_FilterGraph)) return CoCreateInstance(clsid, outer, ctx, iid, out);
    if (!thread) thread = CreateThread(NULL, 0, worker, NULL, 0, NULL);
#ifdef PROBE
    { static int once; if (!once++) CreateThread(NULL, 0, script, NULL, 0, NULL); }
#endif
    *out = &graph;
    return S_OK;
}

static void build(void)
{
    Obj *all[] = { &graph, &control, &event, &seeking, &window, &audio, &video, &filter, &pin, &filters };
    int i, j;
    for (i = 0; i < sizeof(all) / sizeof(*all); i++) {
        for (j = 0; j < 64; j++) all[i]->vt[j] = unexpected;
        all[i]->vt[1] = all[i]->vt[2] = ref;
    }
#define SLOT(o, offset, fn) o.vt[offset / 4] = fn
    SLOT(graph, 0, graph_qi); SLOT(graph, 8, graph_release); SLOT(graph, 0xc, ok2); SLOT(graph, 0x10, ok1);
    SLOT(graph, 0x14, graph_enum); SLOT(graph, 0x30, graph_render); SLOT(graph, 0x34, graph_render_file);
    SLOT(graph, 0x38, graph_add_source);
    SLOT(filter, 0x2c, filter_find_pin);
    SLOT(filters, 0xc, filters_next); SLOT(filters, 0x10, filters_skip); SLOT(filters, 0x14, filters_reset);
    SLOT(control, 0x1c, control_run); SLOT(control, 0x20, control_pause); SLOT(control, 0x24, control_stop);
    SLOT(event, 0x20, event_get); SLOT(event, 0x30, ok3); SLOT(event, 0x34, event_notify);
    SLOT(seeking, 0x24, ok1); SLOT(seeking, 0x30, seeking_get); SLOT(seeking, 0x38, seeking_set);
    SLOT(window, 0x24, ok1); SLOT(window, 0x4c, ok1); SLOT(window, 0x74, window_owner); SLOT(window, 0x7c, ok1);
    SLOT(window, 0x9c, ok4);
    SLOT(audio, 0x1c, audio_put); SLOT(audio, 0x20, audio_get);
    SLOT(video, 0x88, video_size);
}

HRESULT WINAPI DirectInput8Create(HINSTANCE inst, DWORD ver, REFIID iid, void **out, IUnknown *outer)
{
    HRESULT (WINAPI *fn)(HINSTANCE, DWORD, REFIID, void **, IUnknown *) =
        (void *)GetProcAddress(LoadLibraryA("C:\\windows\\system32\\dinput8.dll"), "DirectInput8Create");
    return fn ? fn(inst, ver, iid, out, outer) : E_FAIL;
}

static void poke(void *at, const void *from, size_t n)
{
    DWORD old;
    VirtualProtect(at, n, PAGE_EXECUTE_READWRITE, &old);
    memcpy(at, from, n);
    VirtualProtect(at, n, old, &old);
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD why, void *reserved)
{
    static const BYTE small[] = { 0x68, 0, 0, 0xc0, 0x3f }, large[] = { 0x68, 0, 0, 0, 0x40 };
    static const BYTE rot[] = { 0x81, 0xec, 8, 1, 0, 0 }, succeed[] = { 0x31, 0xc0, 0xc3 };
    void *fn = create;
    LONG zero = 0;
    WORD flags;
    int i;
    if (why != DLL_PROCESS_ATTACH) return TRUE;
    DisableThreadLibraryCalls(inst);
    if (memcmp(REGISTER_ROT, rot, 6) || memcmp(SIZES[0], small, 5) || memcmp(SIZES[1], small, 5) || *OFF[0].on != 1 || *OFF[1].on != 1
        || OFF[0].item[1] != OFF[0].id || OFF[1].item[1] != OFF[1].id) {
        MessageBoxA(NULL, "This is not the CP.exe that dinput8.dll was made for.", "Crime Patrol", MB_ICONERROR);
        return FALSE;
    }
    InitializeCriticalSection(&cs);
    QueryPerformanceFrequency(&freq);
    build();
    poke(REGISTER_ROT, succeed, 3);
    poke(SIZES[0], large, 5);
    poke(SIZES[1], large, 5);
    for (i = 0; i < 2; i++) {
        flags = OFF[i].item[0] & ~MF_CHECKED;
        poke(OFF[i].on, &zero, 4);
        poke(OFF[i].item, &flags, 2);
    }
    poke(IAT_COCREATE, &fn, 4);
    return TRUE;
}
