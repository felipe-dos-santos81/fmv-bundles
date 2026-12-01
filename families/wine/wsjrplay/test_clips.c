/* Decodes and seeks through every clip in a game folder; prints a line for each one that misbehaves, then the counts.
 * cc -O2 -w -o test_clips test_clips.c -lm, then: test_clips <game folder> */
#define _XOPEN_SOURCE 600
#include <ftw.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <strings.h>
#define PL_MPEG_IMPLEMENTATION
#include "pl_mpeg.h"

static int clips, failed;

static int check(const char *path)
{
    plm_t *p = plm_create_with_filename(path);
    plm_frame_t *f;
    plm_samples_t *s;
    int frames = 0, seekbad = 0, bad;
    double last = 0, audio_end = 0;
    if (!p) { printf("FAIL %s\n", path); return 1; }
    int ok = plm_probe(p, 1 << 20) && plm_has_headers(p), audio = plm_get_num_audio_streams(p), rate = plm_get_samplerate(p);
    double length = plm_get_duration(p);
    f = plm_seek_frame(p, 0, 1);
    double first = f ? f->time : -1;
    for (double t = 0; t < length - .1; t += 1.0) {
        f = plm_seek_frame(p, t > 0 ? t - .5 / 29.97 : 0, 1);
        if ((!f || fabs(f->time - t) > .051) && ++seekbad < 3) printf("   %s seek %.3f got %.3f\n", path, t, f ? f->time : -1);
    }
    plm_rewind(p);
    while ((f = plm_decode_video(p))) { frames++; last = f->time; }
    plm_rewind(p);
    while ((s = plm_decode_audio(p))) audio_end = s->time;
    bad = !audio || !rate || fabs(last - length) > .2 || seekbad || first != 0 || !ok || fabs(audio_end - last) > .5;
    if (bad) printf("%s hdr %d dur %.3f audio %d rate %d fps %.3f frames %d last %.3f first %.3f seekbad %d audio_end %.3f\n",
                    path, ok, length, audio, rate, plm_get_framerate(p), frames, last, first, seekbad, audio_end);
    plm_destroy(p);
    return bad;
}

static int visit(const char *path, const struct stat *st, int type, struct FTW *at)
{
    const char *dot = strrchr(path, '.');
    if (type == FTW_F && dot && !strcasecmp(dot, ".mpg")) { clips++; failed += check(path); }
    return 0;
}

int main(int c, char **v)
{
    if (c != 2) { fprintf(stderr, "usage: test_clips <game folder>\n"); return 2; }
    if (nftw(v[1], visit, 16, FTW_PHYS)) { perror(v[1]); return 2; }
    printf("%d clips, %d failed\n", clips, failed);
    return failed || !clips;
}
