/* Opens and seeks a clip. Include it after the implementation of pl_mpeg.h.
 * A clip is a program stream or a bare MPEG-1 video stream: Mad Dog McCree's disc has one, MENUS/difficulty.mpg.
 * For a bare one, the demuxer only holds the data; the video decoder gets all of it at once, again at every seek. */

/* The decoder wants more than it was given: there is no more. */
static void clip_end(plm_buffer_t *buffer, void *user) { plm_buffer_signal_end(buffer); }

/* Frees data, which comes from malloc, with the clip. */
static plm_t *clip_open(unsigned char *data, size_t size)
{
    static const unsigned char sequence[] = { 0, 0, 1, 0xb3 };      /* a bare stream starts with this header */
    plm_t *p = plm_create_with_memory(data, size, TRUE);
    if (p->has_decoders || size < sizeof(sequence) || memcmp(data, sequence, sizeof(sequence))) return p;
    p->video_buffer = plm_buffer_create_with_capacity(size);
    plm_buffer_set_load_callback(p->video_buffer, clip_end, NULL);
    plm_buffer_write(p->video_buffer, data, size);
    p->video_decoder = plm_video_create_with_buffer(p->video_buffer, TRUE);
    p->video_packet_type = PLM_DEMUX_PACKET_VIDEO_1;
    p->has_decoders = TRUE;
    return p;
}

static int clip_is_bare(plm_t *p) { return p->video_buffer && p->video_buffer->load_callback == clip_end; }

static void clip_rewind(plm_t *p)
{
    plm_rewind(p);
    if (clip_is_bare(p)) plm_buffer_write(p->video_buffer, p->demux->buffer->bytes, p->demux->buffer->length);
}

/* The first frame at or after the time, or the last one. Null if there is none. */
static plm_frame_t *clip_seek_frame(plm_t *p, double time)
{
    plm_frame_t *f = NULL, *next;
    if (!clip_is_bare(p)) return plm_seek_frame(p, time, TRUE);
    /* shortcut: decodes from the start, as there are no time stamps to jump by; a long bare stream would need an index */
    clip_rewind(p);
    while ((next = plm_decode_video(p))) {
        f = next;
        if (f->time >= time) break;
    }
    return f;
}
