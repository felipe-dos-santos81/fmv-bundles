/* Decodes and seeks through every clip (*.mpg) in a game folder. Prints a line for each one that fails, then the counts.
 * Ends with 0 if there are clips and all pass. Two kinds are listed too, and pass if the rest is right:
 * a bare video stream (clip.h), which has no sound, and SHORT_SOUND, whose sound ends at that time on the disc of Mad Dog II.
 * cc -O2 -w -o test_clips test_clips.c -lm, then: test_clips <game folder> */
#define _XOPEN_SOURCE 600
#include <ftw.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#define PL_MPEG_IMPLEMENTATION
#include "pl_mpeg.h"
#include "clip.h"

#define SHORT_SOUND "/Town2/death13.mpg"
#define SHORT_SOUND_END 1.488

static int clips, failed;

static plm_t *open_clip(const char *path)
{
    FILE *f = fopen(path, "rb");
    unsigned char *data = NULL;
    long size;
    if (!f) return NULL;
    if (!fseek(f, 0, SEEK_END) && (size = ftell(f)) > 0 && !fseek(f, 0, SEEK_SET) && (data = malloc(size))
        && fread(data, size, 1, f) != 1) { free(data); data = NULL; }
    fclose(f);
    return data ? clip_open(data, size) : NULL;
}

static int check(const char *path)
{
    plm_t *p = open_clip(path);
    plm_frame_t *f;
    plm_samples_t *s;
    int frames = 0, seekbad = 0, bad;
    double last = 0, audio_end = 0;
    if (!p) { printf("FAIL %s\n", path); return 1; }
    int bare = clip_is_bare(p);
    int ok = bare ? plm_video_has_header(p->video_decoder) : plm_probe(p, 1 << 20) && plm_has_headers(p);
    int audio = plm_get_num_audio_streams(p), rate = plm_get_samplerate(p);
    double length = bare ? 0 : plm_get_duration(p), frame = 1 / plm_get_framerate(p);
    size_t end = strlen(path), tail = strlen(SHORT_SOUND);
    int short_sound = end >= tail && !strcasecmp(path + end - tail, SHORT_SOUND);
    /* every frame of a bare stream, as Mad Dog McCree seeks to single frames of it */
    double step = bare ? frame : 1, allowed = bare ? .001 : .051;
    if (bare) while ((f = plm_decode_video(p))) length = f->time;
    f = clip_seek_frame(p, 0);
    double first = f ? f->time : -1;
    for (double t = 0; t < length + (bare ? .001 : -.1); t += step) {
        f = clip_seek_frame(p, t > 0 ? t - frame / 2 : 0);
        if ((!f || fabs(f->time - t) > allowed) && ++seekbad < 3) printf("   %s seek %.3f got %.3f\n", path, t, f ? f->time : -1);
    }
    clip_rewind(p);
    while ((f = plm_decode_video(p))) { frames++; last = f->time; }
    plm_rewind(p);
    while ((s = plm_decode_audio(p))) audio_end = s->time;
    bad = fabs(last - length) > .2 || seekbad || first != 0 || !ok || !frames
        || (bare ? audio : !audio || !rate || fabs(audio_end - (short_sound ? SHORT_SOUND_END : last)) > (short_sound ? .01 : .5));
    if (bad || bare || short_sound) printf("%s hdr %d dur %.3f audio %d rate %d fps %.3f frames %d last %.3f first %.3f seekbad %d audio_end %.3f\n",
                    path, ok, length, audio, rate, plm_get_framerate(p), frames, last, first, seekbad, audio_end);
    plm_destroy(p);
    return bad;
}

static int visit(const char *path, const struct stat *st, int type, struct FTW *at)
{
    const char *dot = strrchr(path, '.');
    if ((type == FTW_F || type == FTW_SL) && dot && !strcasecmp(dot, ".mpg")) { clips++; failed += check(path); }
    return 0;
}

int main(int c, char **v)
{
    if (c != 2) { fprintf(stderr, "usage: test_clips <game folder>\n"); return 2; }
    if (nftw(v[1], visit, 16, FTW_PHYS)) { perror(v[1]); return 2; }
    printf("%d clips, %d failed\n", clips, failed);
    return failed || !clips;
}
