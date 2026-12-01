/* wsjrplay.dll for three Digital Leisure games: Who Shot Johnny Rock? (WSJR.exe, 2003; -DGAME_WSJR), Mad Dog McCree
 * (MDM.exe, 2002; -DGAME_MDM) and Mad Dog II: The Lost Gold (MD2.exe, 2003; -DGAME_MD2).
 * They make the same DirectShow calls. The Mad Dogs also need strip_proc.
 * The game plays its MPEG-1 clips through DirectShow. Wine needs GStreamer for that, loses the picture
 * or hangs when the game swaps clips, and cannot seek by frame number, which is how the game times
 * every shot. This DLL is registered as CLSID_FilterGraph in the bottle and implements only the methods
 * that the game calls, with pl_mpeg as the decoder. The unused vtable slots are null on purpose.
 *
 * There is one graph, as the game has one at a time. Positions are frame numbers. */
#if defined(GAME_WSJR) + defined(GAME_MDM) + defined(GAME_MD2) != 1
#error Define exactly one of GAME_WSJR, GAME_MDM and GAME_MD2.
#endif
#define COBJMACROS
#define CINTERFACE
#include <windows.h>
#include <mmsystem.h>
#include <dshow.h>
#include <math.h>
#include <stdio.h>
#define PL_MPEG_IMPLEMENTATION
#include "pl_mpeg.h"

#ifdef PROBE
static void log_(const char *f, ...) { va_list a; FILE *o = fopen("C:\\wsjrplay.log", "a"); if (!o) return;
    fprintf(o, "%lu [%lx] ", GetTickCount(), GetCurrentThreadId()); va_start(a, f); vfprintf(o, f, a); va_end(a); fputc('\n', o); fclose(o); }
#else
#define log_(...) ((void)0)
#endif

#define W 352
#define H 240
#define FPS (30000.0 / 1001)
/* The game's 1.5x and 2x windows should be 960x720 and 1280x960 (the picture is 4:3 on a TV). Wine's Mac
 * window borders differ from the metrics that the game adds, so its window comes out 7 pixels narrower
 * and 26 shorter than asked: ask for that much more at 1.5x. */
#define REPORT_W (640 + 5)
#define REPORT_H (480 + 17)

static CRITICAL_SECTION cs;             /* guards everything below */
static enum { STOPPED, PAUSED, RUNNING } state;
static plm_t *clip, *next_clip;         /* playing; added by AddSourceFilter, used from Render */
static plm_frame_t *pending;            /* decoded but not due yet; valid until the next video decode */
static double base;                     /* clip time when the clock was last started, in seconds */
static LARGE_INTEGER started, freq;     /* when that was */
static double shown_at;                 /* time of the picture on screen */
static BOOL video_over, audio_over, completed, event_ready;
static DWORD pixels[W * H];
static HWND owner, screen, notify;
static UINT notify_msg;
static LONG notify_param, volume;

/* ---- sound ---- */
#define BUFS 8                          /* 24 to 26 ms each */
static HWAVEOUT wave;
static int wave_rate;
static WAVEHDR hdr[BUFS];
static short pcm[BUFS][PLM_AUDIO_SAMPLES_PER_FRAME * 2];
static int buf;                         /* next buffer to fill */

static void sound_reset(void)
{
    int i, rate = clip ? plm_get_samplerate(clip) : 0;
    if (wave) waveOutReset(wave);
    if (rate && rate != wave_rate) {
        WAVEFORMATEX f = { WAVE_FORMAT_PCM, 2, rate, rate * 4, 4, 16, 0 };
        if (wave) {
            for (i = 0; i < BUFS; i++) waveOutUnprepareHeader(wave, &hdr[i], sizeof(hdr[i]));
            waveOutClose(wave);
        }
        wave = 0; wave_rate = 0;
        if (waveOutOpen(&wave, WAVE_MAPPER, &f, 0, 0, CALLBACK_NULL)) { wave = 0; log_("no sound"); }
        else {
            wave_rate = rate;
            for (i = 0; i < BUFS; i++) {
                hdr[i].lpData = (char *)pcm[i]; hdr[i].dwBufferLength = sizeof(pcm[i]); hdr[i].dwFlags = 0;
                waveOutPrepareHeader(wave, &hdr[i], sizeof(hdr[i]));
                hdr[i].dwFlags |= WHDR_DONE;
            }
        }
    }
    if (wave) waveOutPause(wave);
    buf = 0;
}

static void sound_feed(void)
{
    float gain = volume <= -10000 ? 0 : (float)pow(10, volume / 2000.0);
    while (wave && !audio_over && (hdr[buf].dwFlags & WHDR_DONE)) {
        plm_samples_t *s = plm_decode_audio(clip);
        int i;
        if (!s) { audio_over = TRUE; break; }
        for (i = 0; i < PLM_AUDIO_SAMPLES_PER_FRAME * 2; i++) {
            float v = s->interleaved[i] * gain * 32767;
            pcm[buf][i] = v > 32767 ? 32767 : v < -32768 ? -32768 : (short)v;
        }
        hdr[buf].dwFlags &= ~WHDR_DONE;
        if (waveOutWrite(wave, &hdr[buf], sizeof(hdr[buf]))) { hdr[buf].dwFlags |= WHDR_DONE; break; }
        buf = (buf + 1) % BUFS;
    }
}

/* ---- picture and clock ---- */
static double now(void)
{
    LARGE_INTEGER t;
    if (state != RUNNING || completed) return base;
    QueryPerformanceCounter(&t);
    return base + (double)(t.QuadPart - started.QuadPart) / freq.QuadPart;
}

static void show(plm_frame_t *f)
{
    shown_at = f->time;
    plm_frame_to_bgra(f, (BYTE *)pixels, W * 4);
    if (screen) InvalidateRect(screen, NULL, FALSE);
}

static void start_clock(void) { QueryPerformanceCounter(&started); }

static void seek(double t)
{
    plm_frame_t *f;
    log_("seek %.2f (frame %d)", t, (int)(t * FPS + .5));
    event_ready = completed = video_over = audio_over = FALSE;
    pending = NULL;
    base = max(0, t);
    start_clock();
    if (!clip) return;
    /* half a frame early: it stops at the first picture at or after the time */
    if ((f = plm_seek_frame(clip, max(0, t - .5 / FPS), TRUE))) show(f); else video_over = TRUE;
    /* plm_seek_frame leaves the sound out. Do what plm_seek does: go on from the first packet after the picture. */
    if (clip->audio_decoder) plm_audio_rewind(clip->audio_decoder); else audio_over = TRUE;
    if (clip->audio_decoder) for (plm_packet_t *p; (p = plm_demux_decode(clip->demux));) {
        double at = p->pts - plm_demux_get_start_time(clip->demux, clip->video_packet_type);
        if (p->type == clip->video_packet_type) plm_buffer_write(clip->video_buffer, p->data, p->length);
        else if (p->type == clip->audio_packet_type && p->pts != PLM_PACKET_INVALID_TS && at > shown_at) {
            plm_audio_set_time(clip->audio_decoder, at);
            plm_buffer_write(clip->audio_buffer, p->data, p->length);
            break;
        }
    }
    sound_reset();
    if (state == RUNNING) { sound_feed(); if (wave) waveOutRestart(wave); }
}

static void set_state(int s)
{
    log_("state %d -> %d at %.2f", state, s, now());
    if (state == s) return;
    base = now();
    if (wave) waveOutPause(wave);
    state = s;
    if (s == RUNNING && clip) {
        sound_feed();
        if (wave) waveOutRestart(wave);
        start_clock();
    }
}

static DWORD WINAPI worker(void *x)
{
    for (;;) {
        HWND post = 0;
        EnterCriticalSection(&cs);
        if (state == RUNNING && clip) {
            double t = now();
            sound_feed();
            while (!video_over) {
                if (!pending && !(pending = plm_decode_video(clip))) { video_over = TRUE; break; }
                if (pending->time > t) break;
                show(pending);
                pending = NULL;
            }
            if (video_over && !completed && t >= shown_at + 1 / FPS) {
                base = t;
                completed = event_ready = TRUE;     /* the clock stands still from here */
                post = notify;
                log_("complete at %.2f", t);
            }
        }
        LeaveCriticalSection(&cs);
        if (post) PostMessageA(post, notify_msg, 0, notify_param);
        Sleep(4);
    }
    return 0;
}

/* The picture: a disabled child window, so that the mouse goes to the game's window under it. */
static LRESULT CALLBACK screen_proc(HWND w, UINT m, WPARAM a, LPARAM b)
{
    static DWORD copy[W * H];
    if (m == WM_ERASEBKGND) return 1;
    if (m == WM_PAINT) {
        BITMAPINFO i = { { sizeof(BITMAPINFOHEADER), W, -H, 1, 32, BI_RGB } };
        PAINTSTRUCT p; RECT r;
        HDC dc = BeginPaint(w, &p);
        GetClientRect(w, &r);
        EnterCriticalSection(&cs); memcpy(copy, pixels, sizeof(copy)); LeaveCriticalSection(&cs);
        SetStretchBltMode(dc, HALFTONE);
        SetBrushOrgEx(dc, 0, 0, NULL);
        StretchDIBits(dc, 0, 0, r.right, r.bottom, 0, 0, W, H, copy, &i, DIB_RGB_COLORS, SRCCOPY);
        EndPaint(w, &p);
        return 0;
    }
    return DefWindowProcA(w, m, a, b);
}

/* ---- the interfaces ---- */
static HRESULT query(REFIID iid, void **out);
static ULONG STDMETHODCALLTYPE one(void *self) { return 1; }
#define UNKNOWN(T) (HRESULT (STDMETHODCALLTYPE *)(T *, REFIID, void **))q_graph, \
                   (ULONG (STDMETHODCALLTYPE *)(T *))one, (ULONG (STDMETHODCALLTYPE *)(T *))one
static HRESULT STDMETHODCALLTYPE q_graph(void *self, REFIID iid, void **out) { return query(iid, out); }
#define LOCKED(x) do { EnterCriticalSection(&cs); x; LeaveCriticalSection(&cs); } while (0)

/* IPin and IBaseFilter: what AddSourceFilter hands back, to be given to Render. */
static HRESULT STDMETHODCALLTYPE q_self(void *self, REFIID iid, void **out)
{
    if (IsEqualIID(iid, &IID_IUnknown) || IsEqualIID(iid, &IID_IBaseFilter) || IsEqualIID(iid, &IID_IPin)) { *out = self; return S_OK; }
    *out = NULL; return E_NOINTERFACE;
}
static IPinVtbl pin_v = { (void *)q_self, (void *)one, (void *)one };
static IPin pin = { &pin_v };
static HRESULT STDMETHODCALLTYPE src_FindPin(IBaseFilter *f, LPCWSTR id, IPin **p) { *p = &pin; return S_OK; }
static IBaseFilterVtbl src_v = { (void *)q_self, (void *)one, (void *)one, .FindPin = src_FindPin };
static IBaseFilter src = { &src_v };

/* An empty list: the game takes every filter out before a new clip, and there are none to take. */
static HRESULT STDMETHODCALLTYPE en_Next(IEnumFilters *e, ULONG n, IBaseFilter **f, ULONG *got) { if (got) *got = 0; return S_FALSE; }
static HRESULT STDMETHODCALLTYPE en_Skip(IEnumFilters *e, ULONG n) { return S_FALSE; }
static HRESULT STDMETHODCALLTYPE en_Reset(IEnumFilters *e) { return S_OK; }
static IEnumFiltersVtbl en_v = { (void *)q_self, (void *)one, (void *)one, en_Next, en_Skip, en_Reset };
static IEnumFilters en = { &en_v };

/* IGraphBuilder */
static plm_t *open_clip(LPCWSTR name)
{
    HANDLE f = CreateFileW(name, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    DWORD size, got = 0; BYTE *data; plm_t *p = NULL;
    if (f == INVALID_HANDLE_VALUE) { log_("no file %ls", name); return NULL; }
    size = GetFileSize(f, NULL);
    if ((data = malloc(size))) {
        if (ReadFile(f, data, size, &got, NULL) && got == size && (p = plm_create_with_memory(data, size, TRUE))) data = NULL;
        free(data);
    }
    CloseHandle(f);
    if (p && (plm_get_width(p) != W || plm_get_height(p) != H)) { plm_destroy(p); p = NULL; }
    /* Some clips (the menus, casino) do not list their sound in the header: look at the packets. */
    if (p) { plm_probe(p, 1 << 20); plm_get_duration(p); }
    log_("open %ls: %s", name, p ? "ok" : "failed");
    return p;
}
static void use(plm_t *p)
{
    if (clip) { pending = NULL; plm_destroy(clip); }
    clip = p;
    seek(0);
}
static HRESULT STDMETHODCALLTYPE g_AddFilter(IGraphBuilder *g, IBaseFilter *f, LPCWSTR n) { return S_OK; }
static HRESULT STDMETHODCALLTYPE g_RemoveFilter(IGraphBuilder *g, IBaseFilter *f) { return S_OK; }
static HRESULT STDMETHODCALLTYPE g_EnumFilters(IGraphBuilder *g, IEnumFilters **e) { *e = &en; return S_OK; }
static HRESULT STDMETHODCALLTYPE g_RenderFile(IGraphBuilder *g, LPCWSTR name, LPCWSTR list)
{
    plm_t *p = open_clip(name);
    if (!p) return VFW_E_NOT_FOUND;
    LOCKED(use(p));
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE g_AddSourceFilter(IGraphBuilder *g, LPCWSTR name, LPCWSTR as, IBaseFilter **out)
{
    plm_t *p = open_clip(name);
    *out = NULL;
    if (!p) return VFW_E_NOT_FOUND;
    LOCKED(if (next_clip) plm_destroy(next_clip); next_clip = p);
    *out = &src;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE g_Render(IGraphBuilder *g, IPin *p)
{
    LOCKED(if (next_clip) use(next_clip); next_clip = NULL);
    return S_OK;
}
static IGraphBuilderVtbl graph_v = { UNKNOWN(IGraphBuilder), .AddFilter = g_AddFilter, .RemoveFilter = g_RemoveFilter,
    .EnumFilters = g_EnumFilters, .Render = g_Render, .RenderFile = g_RenderFile, .AddSourceFilter = g_AddSourceFilter };
static IGraphBuilder graph = { &graph_v };

/* IMediaControl */
static HRESULT STDMETHODCALLTYPE c_Run(IMediaControl *c) { LOCKED(set_state(RUNNING)); return S_OK; }
static HRESULT STDMETHODCALLTYPE c_Pause(IMediaControl *c) { LOCKED(set_state(PAUSED)); return S_OK; }
static HRESULT STDMETHODCALLTYPE c_Stop(IMediaControl *c) { LOCKED(set_state(STOPPED); event_ready = FALSE); return S_OK; }
static IMediaControlVtbl control_v = { UNKNOWN(IMediaControl), .Run = c_Run, .Pause = c_Pause, .Stop = c_Stop };
static IMediaControl control = { &control_v };

/* IMediaEventEx */
static HRESULT STDMETHODCALLTYPE e_GetEvent(IMediaEventEx *e, long *code, LONG_PTR *a, LONG_PTR *b, long wait)
{
    BOOL got;
    LOCKED(got = event_ready; event_ready = FALSE);
    *code = got ? EC_COMPLETE : 0; *a = *b = 0;
    return got ? S_OK : E_ABORT;
}
static HRESULT STDMETHODCALLTYPE e_Free(IMediaEventEx *e, long code, LONG_PTR a, LONG_PTR b) { return S_OK; }
static HRESULT STDMETHODCALLTYPE e_SetNotify(IMediaEventEx *e, OAHWND w, long msg, LONG_PTR param)
{
    LOCKED(notify = (HWND)w; notify_msg = msg; notify_param = param);
    return S_OK;
}
static IMediaEventExVtbl event_v = { UNKNOWN(IMediaEventEx), .GetEvent = e_GetEvent, .FreeEventParams = e_Free, .SetNotifyWindow = e_SetNotify };
static IMediaEventEx event = { &event_v };

/* IVideoWindow */
/* The game's bullet and score windows do not paint their background, to let old Windows show the picture
 * behind them. Give them one that is keyed out. */
#ifndef GAME_WSJR
/* The game draws the bullets when its main window gets the focus, and then invalidates the strip. That erased
 * them again, now that the strip has a background: draw them at every repaint, with the game's own routine. */
#ifdef GAME_MDM
#define DRAW_BULLETS ((BYTE *)0x402e40)
static const BYTE draw_bullets[] = { 0xa1, 0xbc, 0xff, 0x40, 0, 0x83, 0xec, 0x40, 0x85, 0xc0 };
#else
#define DRAW_BULLETS ((BYTE *)0x403a10)
static const BYTE draw_bullets[] = { 0xa1, 0xf8, 0xf6, 0x40, 0, 0x83, 0xec, 0x40, 0x85, 0xc0 };
#endif
static WNDPROC strip_old;
static LRESULT CALLBACK strip_proc(HWND w, UINT m, WPARAM a, LPARAM b)
{
    if (m == WM_PAINT) ((void (*)(void))DRAW_BULLETS)();
    return CallWindowProcA(strip_old, w, m, a, b);      /* validates the window if the game had nothing to draw */
}
#endif
static void see_through(const char *name)
{
    HWND w = FindWindowA(name, NULL);
    if (!w) return;
    SetClassLongA(w, GCL_HBRBACKGROUND, (LONG)CreateSolidBrush(RGB(255, 0, 255)));
    SetWindowLongA(w, GWL_EXSTYLE, GetWindowLongA(w, GWL_EXSTYLE) | WS_EX_LAYERED);
    SetLayeredWindowAttributes(w, RGB(255, 0, 255), 0, LWA_COLORKEY);
#ifndef GAME_WSJR
    if (!strip_old && !memcmp(DRAW_BULLETS, draw_bullets, sizeof(draw_bullets)))
        strip_old = (WNDPROC)SetWindowLongA(w, GWL_WNDPROC, (LONG)strip_proc);
#endif
}
static HRESULT STDMETHODCALLTYPE w_Style(IVideoWindow *v, long s) { return S_OK; }
static HRESULT STDMETHODCALLTYPE w_Visible(IVideoWindow *v, long s) { if (screen) ShowWindow(screen, s ? SW_SHOWNA : SW_HIDE); return S_OK; }
static HRESULT STDMETHODCALLTYPE w_Owner(IVideoWindow *v, OAHWND w)
{
    HWND old = screen, made = NULL;
    owner = (HWND)w;
    if (owner) made = CreateWindowExA(0, "WSJRScreen", "", WS_CHILD | WS_DISABLED | WS_VISIBLE, 0, 0, W, H, owner, NULL, GetModuleHandleA(NULL), NULL);
#ifdef GAME_WSJR
    if (made) see_through("BulletWindow");
#endif
    if (made) see_through("ScoreWindow");
    LOCKED(screen = made);
    if (old) DestroyWindow(old);
    return !owner || made ? S_OK : E_FAIL;
}
static HRESULT STDMETHODCALLTYPE w_Drain(IVideoWindow *v, OAHWND w) { return S_OK; }
static HRESULT STDMETHODCALLTYPE w_Pos(IVideoWindow *v, long x, long y, long w, long h)
{
    if (screen) SetWindowPos(screen, NULL, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE);
    return S_OK;
}
static IVideoWindowVtbl window_v = { UNKNOWN(IVideoWindow), .put_WindowStyle = w_Style, .put_Visible = w_Visible,
    .put_Owner = w_Owner, .put_MessageDrain = w_Drain, .SetWindowPosition = w_Pos };
static IVideoWindow window = { &window_v };

/* IBasicVideo, IBasicAudio */
static HRESULT STDMETHODCALLTYPE v_Size(IBasicVideo *v, long *w, long *h) { *w = REPORT_W; *h = REPORT_H; return S_OK; }
static IBasicVideoVtbl video_v = { UNKNOWN(IBasicVideo), .GetVideoSize = v_Size };
static IBasicVideo video = { &video_v };
static HRESULT STDMETHODCALLTYPE a_put(IBasicAudio *a, long v) { LOCKED(volume = v); return S_OK; }
static HRESULT STDMETHODCALLTYPE a_get(IBasicAudio *a, long *v) { LOCKED(*v = volume); return S_OK; }
static IBasicAudioVtbl audio_v = { UNKNOWN(IBasicAudio), .put_Volume = a_put, .get_Volume = a_get };
static IBasicAudio audio = { &audio_v };

/* IMediaSeeking: the game always picks TIME_FORMAT_FRAME, so that is the only unit here. */
static HRESULT STDMETHODCALLTYPE s_Format(IMediaSeeking *s, const GUID *f) { return IsEqualGUID(f, &TIME_FORMAT_FRAME) ? S_OK : E_INVALIDARG; }
static HRESULT STDMETHODCALLTYPE s_Get(IMediaSeeking *s, LONGLONG *p) { LOCKED(*p = (LONGLONG)(now() * FPS + 1e-6)); return S_OK; }
static HRESULT STDMETHODCALLTYPE s_Set(IMediaSeeking *s, LONGLONG *p, DWORD f, LONGLONG *stop, DWORD sf)
{
    if ((f & AM_SEEKING_PositioningBitsMask) == AM_SEEKING_AbsolutePositioning) LOCKED(seek(*p / FPS));
    return S_OK;
}
static IMediaSeekingVtbl seeking_v = { UNKNOWN(IMediaSeeking), .SetTimeFormat = s_Format, .GetCurrentPosition = s_Get, .SetPositions = s_Set };
static IMediaSeeking seeking = { &seeking_v };

static HRESULT query(REFIID iid, void **out)
{
    *out = IsEqualIID(iid, &IID_IUnknown) || IsEqualIID(iid, &IID_IFilterGraph) || IsEqualIID(iid, &IID_IGraphBuilder) ? (void *)&graph
         : IsEqualIID(iid, &IID_IMediaControl) ? (void *)&control
         : IsEqualIID(iid, &IID_IMediaEvent) || IsEqualIID(iid, &IID_IMediaEventEx) ? (void *)&event
         : IsEqualIID(iid, &IID_IVideoWindow) ? (void *)&window
         : IsEqualIID(iid, &IID_IBasicVideo) ? (void *)&video
         : IsEqualIID(iid, &IID_IBasicAudio) ? (void *)&audio
         : IsEqualIID(iid, &IID_IMediaSeeking) ? (void *)&seeking : NULL;
    return *out ? S_OK : E_NOINTERFACE;
}

/* ---- class factory ---- */
static HRESULT STDMETHODCALLTYPE f_query(void *self, REFIID iid, void **out)
{
    *out = IsEqualIID(iid, &IID_IUnknown) || IsEqualIID(iid, &IID_IClassFactory) ? self : NULL;
    return *out ? S_OK : E_NOINTERFACE;
}
static HRESULT STDMETHODCALLTYPE f_create(IClassFactory *f, IUnknown *outer, REFIID iid, void **out)
{
    static BOOL ready;
    if (outer) { *out = NULL; return CLASS_E_NOAGGREGATION; }
    if (!ready) {
        WNDCLASSA c = { .lpfnWndProc = screen_proc, .hInstance = GetModuleHandleA(NULL), .lpszClassName = "WSJRScreen" };
        ready = TRUE;
        QueryPerformanceFrequency(&freq);
        RegisterClassA(&c);
        timeBeginPeriod(1);
        CloseHandle(CreateThread(NULL, 0, worker, NULL, 0, NULL));
    }
    return query(iid, out);
}
static HRESULT STDMETHODCALLTYPE f_lock(IClassFactory *f, BOOL l) { return S_OK; }
static IClassFactoryVtbl factory_v = { (void *)f_query, (void *)one, (void *)one, f_create, f_lock };
static IClassFactory factory = { &factory_v };

HRESULT WINAPI DllGetClassObject(REFCLSID clsid, REFIID iid, void **out)
{
    *out = NULL;
    return IsEqualCLSID(clsid, &CLSID_FilterGraph) ? f_query(&factory, iid, out) : CLASS_E_CLASSNOTAVAILABLE;
}
HRESULT WINAPI DllCanUnloadNow(void) { return S_FALSE; }
BOOL WINAPI DllMain(HINSTANCE self, DWORD why, void *x)
{
    if (why == DLL_PROCESS_ATTACH) { DisableThreadLibraryCalls(self); InitializeCriticalSection(&cs); }
    return TRUE;
}
