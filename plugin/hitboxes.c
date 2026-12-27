/* Hitbox view for Demon's Souls (BLUS30443) in Soulbrandt: a native plugin (Soulbrandt's docs/143, section 8).
 *
 * The retail game still has the code its developers used to draw attack and character hitboxes, and the layer it draws
 * to. Two things were cut: the calls to that code, and the step that puts the layer on the screen. This plugin does
 * both once a frame, with the game's own functions, just before the game hands the layer to its renderer. The layer is
 * drawn over the finished picture, from the game's camera.
 *
 * The developers saw wireframes, made of lines, and Soulbrandt can't draw those. So each line is turned into a thin
 * strip of triangles, always facing the camera and as wide on the screen near as far.
 *
 * What to show is chosen in Demon's Tools Classic: the app and this plugin share a small piece of memory (SHARED_NAME).
 * Nothing shows until the app asks for it. */
#include "des_plugin.h"

#define HITBOX_VERSION "9"

#include <math.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

/* Game functions (US disc). */
#define FN_CAMERAS      0x00219BF0u   /* (cameras): their update, once a frame while the world is shown */
#define FN_SUBMIT       0x000950B8u   /* (layer): hands what was drawn to the renderer; the frame's end */
#define FN_SEND_CAMERA  0x0012EE08u   /* (camera): its view and projection, to its handle in the renderer */
#define FN_CMD_BEGIN    0x00CEF0A0u   /* (render commands, command, target) */
#define FN_CMD_END      0x00CEF0C0u   /* (render commands) */
#define FN_DRAW_ATTACK  0x003281B8u   /* (attack): its sphere or capsule, coloured by its state */
#define FN_DRAW_BODY    0x001FDC18u   /* (character body): its capsule, when BODY_SHOW is on */

/* The renderer's side of the shapes: it runs later, on the renderer's own thread. */
#define FN_SPHERE       0x000A0130u   /* (drawer, matrix) */
#define FN_CAPSULE      0x000A1850u   /* the same: two caps and a cylinder */
#define FN_OUTLINE      0x000AB230u   /* (mesh, view): the mesh's lines */
#define FN_DRAW_USER    0x00CF8CB8u   /* (view, kind, first vertex, last, indices, their address, 0, vertices, stride) */

#define DRAWER_VIEW     0x08u
#define DRAWER_STATE    0x10u         /* +0x2C: the colour's alpha */
#define DRAWER_MESHES   0x14u         /* +4: the first mesh */
#define DRAWER_SHADER   0x20u         /* -> +0x1C: its values, with the shape's matrix at +0xE0 (3 rows of 4) */
#define SHADER_VALUES   0x1Cu
#define VALUES_MATRIX   0xE0u
#define VIEW_CAMERA     0x84u         /* +0x40: where it is; +0xA4: its zoom */
#define MESH_HEAP       0x08u
#define MESH_COUNT      0x0Cu         /* vertices, and where they are */
#define MESH_VERTICES   0x10u
#define MESH_FILL_COUNT 0x18u         /* indices: 3 for each triangle */
#define MESH_FILL       0x1Cu
#define MESH_LINE_COUNT 0x24u         /* indices: line strips, each ended by 0xFFFF */
#define MESH_LINES      0x28u
#define VERTEX_SIZE     0x20u         /* position and normal (3 floats each), then 2 more floats */
#define HEAP_ALLOC      0x2Cu         /* in the heap's table: (heap, size, alignment) */
#define TRIANGLES       3u

#define STRIP_POINTS    32u           /* the longest strip has 14 */
#define WIRE_VERTICES   1024u
#define WIRE_INDICES    3072u
#define WIRE_SIZE       (WIRE_VERTICES * VERTEX_SIZE + WIRE_INDICES * 2)

/* Pointers to the game's managers, and what is in them. */
#define PP_DAMAGE_MAN   0x01B40808u
#define DM_ARRAY        0x00u         /* attacks: an array of pointers... */
#define DM_COUNT        0x04u
#define DM_LIST         0x14u         /* ...and a ring of nodes {next, previous, attack} for the ones past it */
#define ATK_SHAPE       0x04u         /* 0: this slot is not in use */
#define ATK_OWNER       0x18u         /* -1: nor is this one */
#define ATK_SIZE        0x1B0u

#define PP_CHR_MAN      0x01B3D6E0u
#define CM_ARRAY        0x0Cu
#define CM_COUNT        0x14u
#define CM_PLAYER       0x1BCu
#define CHR_PHYSICS     0x20u
#define PHYSICS_BODY    0x10u
#define BODY_POSITION   0x10u         /* 16 bytes: the feet */
#define BODY_HEIGHT     0x1C4u
#define BODY_RADIUS     0x1C8u
#define BODY_SHOW       0x1F1u        /* a leftover developer switch, off in the retail game */
#define BODY_SHOWN_AT   0x200u        /* 16 bytes: where the capsule is drawn */
#define BODY_SHOW_STEP  0x224u        /* another such switch: also draws the body's next step */
#define BODY_SIZE       0x230u

#define PP_GFX          0x01AD6298u   /* graphics manager */
#define GFX_DEVICE      0x04u         /* -> -> +0x28: the render commands (+0: the next free byte) */
#define DEVICE_CMDS     0x28u
#define DEVICE_COLOR    0x3Cu         /* the screen, as a render target */
#define DEVICE_DEPTH    0x4Cu
#define GFX_FRAME_LIST  0x14u         /* what the renderer runs each frame */
#define GFX_LAYER       0x48u         /* the 3D debug layer */
#define LAYER_DRAWABLE  0x04u
#define LAYER_CAMERA    0x08u         /* its own camera's handle: never moved in the retail game */
#define LAYER_STATE     0x28u         /* the shapes' look as last recorded: +4 the fields changed since */
#define LAYER_BUFFER    0x24u         /* its command buffer: +8 the next free byte, +0xC the start, +0x10 the size */

#define CAMS_DRAWN      0x04u         /* cameras: the one the frame is drawn from */
#define CAM_HANDLE      0x04u
#define CAM_SIZE        0x80u

/* What a list is made of: CMD_LIST, then one of these and its values. The game builds the layer's own list from the
 * same ones (0x00096348), but for the clear: with a fresh depth, nothing in the scene hides the shapes. */
#define CMD_LIST        0x16u
#define LIST_BEGIN      0x00010001u
#define LIST_END        0x00020001u
#define LIST_TARGETS    0x00010002u   /* colour, depth */
#define LIST_TARGETS_END 0x00020002u
#define LIST_CAMERA     0x00010004u   /* camera */
#define LIST_CAMERA_END 0x00020004u
#define LIST_DRAW       0x00010005u   /* drawable */
#define LIST_DRAW_END   0x00020005u
#define LIST_CULL       0x0003000Bu   /* camera */
#define LIST_PASSES     0x0003000Fu   /* which passes to draw */
#define LIST_VIEWPORT   0x00030014u   /* target whose size to take */
#define LIST_SCISSOR    0x00030017u   /* the same */
#define LIST_CLEAR      0x00000009u   /* what (2: depth), colour, depth (a float), stencil */
#define LAYER_PASSES    0x11000100u
/* A recorded change of the shapes' state. */
#define CMD_STATE       0x0191FBA8u
#define STATE_MODE      0x02u
#define STATE_BLEND     0x04u
#define STATE_OUTLINE   0x08u
#define STATE_COLORS    0x30u
/* Two of the game's ways to mix a shape into the picture, both by the colour's alpha. */
#define BLEND_HIDDEN    1u            /* hidden by what is in front of it */
#define BLEND_THROUGH   5u            /* over everything */

#define ONE             0x3F800000u   /* 1.0f: the far end of the depth */

/* The game doesn't check for a full buffer, so stop while there is still this much room. */
#define ROOM_ATTACK     0x1000u
#define ROOM_BODY       0x1000u
#define MAX_ATTACKS     512u
#define MAX_CHRS        512u


static const des_plugin_api* s_api;
static des_game_fn s_cameras, s_submit;   /* the hooked functions' own code */
static des_game_fn s_draw_attack, s_draw_body, s_send_camera, s_cmd_begin, s_cmd_end;
static uint32_t s_cams;                   /* this frame's cameras; 0 outside the world (menus, loading) */
static int s_show_characters, s_show_attacks, s_show_filled, s_see_through;
static int s_logged_layer, s_logged_full;
static unsigned s_attacks, s_bodies;      /* drawn in this frame */
static uint32_t s_player;                 /* the player's body */
static unsigned s_most_attacks, s_most_bodies, s_filled, s_missed;

/* Wireframes. The renderer's thread finds the game's heap, the game's thread takes a block from it for the strips. */
static des_game_fn s_sphere, s_capsule, s_outline, s_draw_user;   /* s_draw_user: 0 when wireframes can't be drawn */
static volatile uint32_t s_heap, s_wire;
static uint32_t s_drawer;                 /* the shape being drawn; 0 outside one of ours */
static volatile unsigned s_wired, s_unwired;
static volatile double s_wire_ms;

/* The pages of the game's memory found readable in this frame. One read per page: asking Windows about an address
 * (VirtualQuery) walks the whole block of memory around it, far too slow for hundreds of objects a frame. */
#define PAGE_BITS 12
static uint8_t s_pages[(1u << (32 - PAGE_BITS)) / 8];
static uint32_t s_seen[1024];
static unsigned s_seen_count;

static void forget_pages(void)
{
    while (s_seen_count) s_pages[s_seen[--s_seen_count] >> 3] = 0;
}

static int page_ok(uint32_t page)
{
#ifdef _WIN32
    char c;
    SIZE_T got = 0;
    return ReadProcessMemory(GetCurrentProcess(), s_api->guest(page << PAGE_BITS), &c, 1, &got) && got == 1;
#else
    return page != 0;
#endif
}

static int page_readable(uint32_t page)
{
    if (s_pages[page >> 3] & (1u << (page & 7))) return 1;
    if (!page_ok(page)) return 0;
    if (s_seen_count < sizeof s_seen / sizeof s_seen[0]) {
        s_seen[s_seen_count++] = page;
        s_pages[page >> 3] |= (uint8_t)(1u << (page & 7));
    }
    return 1;
}

/* Whether the game's memory from a to a + size can be read: a bad pointer must skip a shape, not crash the game. */
static int readable(uint32_t a, uint32_t size)
{
    if (a < 0x10000u || (a & 3u) || a + size < a) return 0;
    for (uint32_t page = a >> PAGE_BITS; page <= (a + size - 1) >> PAGE_BITS; page++)
        if (!page_readable(page)) return 0;
    return 1;
}

/* The PS3's numbers are the other way round. */
static uint32_t get32(const uint8_t* p)
{
    uint32_t v;
    memcpy(&v, p, sizeof v);
    return __builtin_bswap32(v);
}

static float getf(const uint8_t* p)
{
    const uint32_t v = get32(p);
    float f;
    memcpy(&f, &v, sizeof f);
    return f;
}

static void putf(uint8_t* p, float f)
{
    uint32_t v;
    memcpy(&v, &f, sizeof v);
    v = __builtin_bswap32(v);
    memcpy(p, &v, sizeof v);
}

static uint32_t rd(uint32_t a)
{
    return get32((const uint8_t*)s_api->guest(a));
}

static void wr(uint32_t a, uint32_t v)
{
    v = __builtin_bswap32(v);
    memcpy(s_api->guest(a), &v, sizeof v);
}

static float rdf(uint32_t a)
{
    return getf((const uint8_t*)s_api->guest(a));
}

static void wrf(uint32_t a, float f)
{
    putf((uint8_t*)s_api->guest(a), f);
}

/* Calls a game function (r3 to r7: its arguments) on the game thread's own registers, and puts them back. Returns what
 * it returned. */
static uint32_t call_game(des_plugin_ctx* ctx, des_game_fn fn, uint32_t r3, uint32_t r4, uint32_t r5)
{
    uint64_t* const r = s_api->gpr(ctx);
    double* const f = s_api->fpr(ctx);
    uint64_t r_was[32];
    double f_was[32];
    memcpy(r_was, r, sizeof r_was);
    memcpy(f_was, f, sizeof f_was);
    r[1] -= 0x1000;   /* clear of the stack that the interrupted function uses */
    r[3] = r3, r[4] = r4, r[5] = r5, r[6] = 0, r[7] = 0;
    fn(ctx);
    const uint32_t result = (uint32_t)r[3];
    memcpy(r, r_was, sizeof r_was);
    memcpy(f, f_was, sizeof f_was);
    return result;
}

static int room(uint32_t buffer, uint32_t need)
{
    const uint32_t next = rd(buffer + 8), start = rd(buffer + 0xC), size = rd(buffer + 0x10);
    if (!start || next < start || next - start > size) return 0;
    if (size - (next - start) >= need) return 1;
    if (!s_logged_full++) s_api->log("hitboxes", "too many shapes for one frame: some are left out");
    return 0;
}

static int draw_attack(des_plugin_ctx* ctx, uint32_t buffer, uint32_t attack)
{
    if (!readable(attack, ATK_SIZE) || !readable(rd(attack + ATK_SHAPE), 0x40)) return 1;
    if (rd(attack + ATK_OWNER) == 0xFFFFFFFFu) return 1;
    if (!room(buffer, ROOM_ATTACK)) return 0;
    s_attacks++;
    call_game(ctx, s_draw_attack, attack, 0, 0);
    return 1;
}

static void draw_attacks(des_plugin_ctx* ctx, uint32_t buffer)
{
    if (!readable(PP_DAMAGE_MAN, 4)) return;
    const uint32_t man = rd(PP_DAMAGE_MAN);
    if (!readable(man, 0x24)) return;

    const uint32_t array = rd(man + DM_ARRAY), count = rd(man + DM_COUNT);
    if (count && count <= MAX_ATTACKS && readable(array, count * 4))
        for (uint32_t i = 0; i < count; i++)
            if (!draw_attack(ctx, buffer, rd(array + i * 4))) return;

    const uint32_t head = rd(man + DM_LIST);
    if (!readable(head, 0xC)) return;
    uint32_t node = rd(head);
    for (uint32_t i = 0; i < MAX_ATTACKS && node != head && readable(node, 0xC); i++, node = rd(node))
        if (!draw_attack(ctx, buffer, rd(node + 8))) return;
}

static int sane(float v) { return v > 0.0f && v < 100.0f; }

static int draw_body(des_plugin_ctx* ctx, uint32_t buffer, uint32_t body)
{
    if (!readable(body, BODY_SIZE) || !sane(rdf(body + BODY_RADIUS)) || !sane(rdf(body + BODY_HEIGHT))) return 1;
    if (!room(buffer, ROOM_BODY)) return 0;
    s_bodies++;

    /* The game's own switches and place for this, set only while we draw. */
    uint8_t* const b = (uint8_t*)s_api->guest(body);
    const uint8_t show = b[BODY_SHOW], step = b[BODY_SHOW_STEP];
    uint8_t at[16];
    memcpy(at, b + BODY_SHOWN_AT, sizeof at);
    b[BODY_SHOW] = 1;
    b[BODY_SHOW_STEP] = 0;
    memcpy(b + BODY_SHOWN_AT, b + BODY_POSITION, sizeof at);
    call_game(ctx, s_draw_body, body, 0, 0);
    b[BODY_SHOW] = show;
    b[BODY_SHOW_STEP] = step;
    memcpy(b + BODY_SHOWN_AT, at, sizeof at);
    return 1;
}

static uint32_t body_of(uint32_t chr)
{
    if (!readable(chr, CHR_PHYSICS + 4)) return 0;
    const uint32_t physics = rd(chr + CHR_PHYSICS);
    return readable(physics, PHYSICS_BODY + 4) ? rd(physics + PHYSICS_BODY) : 0;
}

/* The player's character is not in the area's list. */
static void draw_characters(des_plugin_ctx* ctx, uint32_t buffer)
{
    if (!readable(PP_CHR_MAN, 4)) return;
    const uint32_t man = rd(PP_CHR_MAN);
    if (!readable(man, CM_PLAYER + 4)) return;

    const uint32_t player = rd(man + CM_PLAYER);
    s_player = body_of(player);
    if (s_player && !draw_body(ctx, buffer, s_player)) return;

    const uint32_t array = rd(man + CM_ARRAY), count = rd(man + CM_COUNT);
    if (!count || count > MAX_CHRS || !readable(array, count * 4)) return;
    for (uint32_t i = 0; i < count; i++) {
        const uint32_t chr = rd(array + i * 4);
        const uint32_t body = chr == player ? 0 : body_of(chr);
        if (body && !draw_body(ctx, buffer, body)) return;
    }
}

/* One command for the frame's list: `op` and its values. */
static void list_add(des_plugin_ctx* ctx, uint32_t cmds, uint32_t list, uint32_t op, const uint32_t* values, unsigned n)
{
    call_game(ctx, s_cmd_begin, cmds, CMD_LIST, list);
    const uint32_t at = (rd(cmds) + 3) & ~3u;
    if (readable(at, 4 + n * 4)) {
        wr(at, op);
        for (unsigned i = 0; i < n; i++) wr(at + 4 + i * 4, values[i]);
        wr(cmds, at + 4 + n * 4);
    }
    call_game(ctx, s_cmd_end, cmds, 0, 0);
}

#define ADD(op, ...) \
    do { \
        const uint32_t v_[] = {0, ##__VA_ARGS__}; \
        list_add(ctx, cmds, frame, op, v_ + 1, sizeof v_ / sizeof v_[0] - 1); \
    } while (0)

/* Puts the layer on the screen: the drawn camera's view and projection go to the layer's camera, then the frame draws
 * the layer over the screen. The screen's depth is still the scene's: what is in front of a shape hides it, unless the
 * depth is cleared first. */
static void show_layer(des_plugin_ctx* ctx, uint32_t gfx, uint32_t layer, uint32_t camera)
{
    const uint32_t pdevice = rd(gfx + GFX_DEVICE);
    const uint32_t device = readable(pdevice, 4) ? rd(pdevice) : 0;
    if (!readable(device, DEVICE_DEPTH + 4)) return;
    const uint32_t cmds = rd(device + DEVICE_CMDS), frame = rd(gfx + GFX_FRAME_LIST);
    const uint32_t color = rd(device + DEVICE_COLOR), depth = rd(device + DEVICE_DEPTH);
    const uint32_t drawable = rd(layer + LAYER_DRAWABLE), handle = rd(layer + LAYER_CAMERA);
    if (!s_logged_layer++)
        s_api->log("hitboxes", "layer: commands %08X, list %08X, colour %08X, depth %08X, drawable %08X, camera %08X",
                   cmds, frame, color, depth, drawable, handle);
    if (!readable(cmds, 0x14) || !frame || !color || !drawable || !handle) return;

    const uint32_t own = rd(camera + CAM_HANDLE);
    wr(camera + CAM_HANDLE, handle);
    call_game(ctx, s_send_camera, camera, 0, 0);
    wr(camera + CAM_HANDLE, own);

    ADD(LIST_BEGIN);
    ADD(LIST_TARGETS, color, depth);
    ADD(LIST_VIEWPORT, color);
    ADD(LIST_SCISSOR, color);
    ADD(LIST_PASSES, LAYER_PASSES);
    if (depth && s_see_through) ADD(LIST_CLEAR, 2, 0, ONE, 0);
    ADD(LIST_CAMERA, handle);
    ADD(LIST_CULL, handle);
    ADD(LIST_DRAW, drawable);
    ADD(LIST_DRAW_END);
    ADD(LIST_CAMERA_END);
    ADD(LIST_TARGETS_END);
    ADD(LIST_END);
}

/* Has the next shape record its whole look, even if the last one's was the same: set_look changes it there. */
static void ask_state(uint32_t layer)
{
    const uint32_t state = rd(layer + LAYER_STATE);
    if (readable(state, 0x90)) wr(state + 4, rd(state + 4) | STATE_BLEND | STATE_OUTLINE | STATE_COLORS);
}

/* Every change of the shapes' state recorded from `from` on asks for this look: outline or filled, see-through, in the
 * game's colours or in `rgb`. The game asks for outlines, which Soulbrandt 0.2.2 leaves out ("draw_indexed: skipping
 * prim=4 (not wired)" in its log): `outline` below turns them into strips. */
static void set_look(uint32_t buffer, uint32_t from, int wire, float alpha, const float* rgb)
{
    const uint32_t end = rd(buffer + 8), start = rd(buffer + 0xC), size = rd(buffer + 0x10);
    if (from < start || end < from || end - start > size || !readable(from, end - from + 4)) return;
    for (uint32_t at = (from + 3) & ~3u; at + 0x38 <= end; at += 4) {
        if (rd(at) != CMD_STATE) continue;
        const uint32_t state = (at + 8 + 15) & ~15u;   /* which fields, then their values; colours on 16 bytes */
        const uint32_t fields = rd(state);
        if ((fields & STATE_COLORS) != STATE_COLORS) continue;
        /* All three small fields, each with its value: they fill the 16 bytes in front of the colours either way. A
         * frame's first state has every field, the others only what changed. */
        const uint32_t mode = fields & STATE_MODE ? rd(state + 4) : 0;
        const uint32_t color = state + 0x10;
        if (color + 0x20 > end) continue;
        uint32_t value = state + 4;
        if (fields & STATE_MODE) wr(value, mode), value += 4;
        wr(value, s_see_through ? BLEND_THROUGH : BLEND_HIDDEN);
        wr(value + 4, wire != 0);
        wr(state, fields | STATE_BLEND | STATE_OUTLINE);
        for (uint32_t c = color; c < color + 0x20; c += 0x10) {
            for (uint32_t i = 0; rgb && i < 3; i++) wrf(c + i * 4, rgb[i]);
            /* The game's yellow attacks would look like the characters. */
            if (wire && !rgb && rdf(c) > 0.5f && rdf(c + 4) > 0.5f && rdf(c + 8) < 0.5f) wrf(c + 4, rdf(c + 4) * 0.35f);
            wrf(c + 0xC, alpha);
        }
        s_filled++;
        at = color + 0x1C;
    }
}

/* Takes the block for the strips from the heap the game's own shapes are in: once, on the game's thread. */
static void get_wire(des_plugin_ctx* ctx)
{
    static int tried;
    const uint32_t heap = s_heap;
    if (tried || !heap || !s_draw_user) return;
    tried = 1;
    const uint32_t table = readable(heap, 4) ? rd(heap) : 0;
    const uint32_t entry = readable(table, HEAP_ALLOC + 4) ? rd(table + HEAP_ALLOC) : 0;
    const des_game_fn alloc = readable(entry, 8) ? s_api->find(rd(entry)) : 0;
    uint32_t block = 0;
    if (alloc) {
        uint64_t* const r = s_api->gpr(ctx);
        const uint64_t toc = r[2];
        r[2] = rd(entry + 4);
        block = call_game(ctx, alloc, heap, WIRE_SIZE, 0x10);
        r[2] = toc;
    }
    if (block && readable(block, WIRE_SIZE)) s_wire = block;
    s_api->log("hitboxes", "wireframe: %s (%08X)", s_wire ? "ready" : "no memory for it, filled shapes instead", block);
}

static double now_ms(void)
{
#ifdef _WIN32
    LARGE_INTEGER t, per_s;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&per_s);
    return (double)t.QuadPart * 1000.0 / (double)per_s.QuadPart;
#else
    return 0.0;
#endif
}

typedef struct { float x, y, z; } vec;

static vec sub(vec a, vec b) { return (vec){a.x - b.x, a.y - b.y, a.z - b.z}; }
static float dot(vec a, vec b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static vec cross(vec a, vec b) { return (vec){a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x}; }
static vec rdv(uint32_t a) { return (vec){rdf(a), rdf(a + 4), rdf(a + 8)}; }

static void put16(uint8_t* p, uint32_t v) { p[0] = (uint8_t)(v >> 8), p[1] = (uint8_t)v; }
static uint32_t get16(const uint8_t* p) { return (uint32_t)p[0] << 8 | p[1]; }

static uint32_t rd16(uint32_t a) { return get16((const uint8_t*)s_api->guest(a)); }

/* +1 or -1: which way round the mesh's triangles go, seen from outside. The other way round isn't drawn. */
static float winding(uint32_t mesh)
{
    const uint32_t vertices = rd(mesh + MESH_VERTICES), fill = rd(mesh + MESH_FILL), n = rd(mesh + MESH_FILL_COUNT);
    for (uint32_t i = 0; i + 3 <= n; i += 3) {
        const uint32_t a = vertices + rd16(fill + i * 2) * VERTEX_SIZE;
        const vec p = rdv(a);
        const vec out = cross(sub(rdv(vertices + rd16(fill + i * 2 + 2) * VERTEX_SIZE), p),
                              sub(rdv(vertices + rd16(fill + i * 2 + 4) * VERTEX_SIZE), p));
        const float d = dot(out, rdv(a + 0xC));
        if (d > 1e-4f || d < -1e-4f) return d > 0.0f ? 1.0f : -1.0f;
    }
    return 1.0f;
}

/* The mesh's lines as strips facing the camera, in s_wire: the vertices, then the indices. Returns how many indices. */
static uint32_t make_wire(uint32_t mesh, uint32_t view, uint32_t* vertices_made)
{
    const uint32_t values = rd(rd(s_drawer + DRAWER_SHADER) + SHADER_VALUES), camera = rd(view + VIEW_CAMERA);
    const uint32_t vertices = rd(mesh + MESH_VERTICES), lines = rd(mesh + MESH_LINES);
    const uint32_t vertex_count = rd(mesh + MESH_COUNT), count = rd(mesh + MESH_LINE_COUNT);
    if (!values || !camera || !vertices || !lines) return 0;
    const uint8_t* const old = (const uint8_t*)s_api->guest(vertices);
    const uint8_t* const line = (const uint8_t*)s_api->guest(lines);
    uint8_t* const made = (uint8_t*)s_api->guest(s_wire);
    uint8_t* const quads = made + WIRE_VERTICES * VERTEX_SIZE;

    /* The shape's matrix, by columns, and what takes a step in the world back to the mesh's own space. */
    const uint32_t m = values + VALUES_MATRIX;
    const vec x = {rdf(m), rdf(m + 0x10), rdf(m + 0x20)}, y = {rdf(m + 4), rdf(m + 0x14), rdf(m + 0x24)};
    const vec z = {rdf(m + 8), rdf(m + 0x18), rdf(m + 0x28)}, at = {rdf(m + 0xC), rdf(m + 0x1C), rdf(m + 0x2C)};
    const float det = dot(x, cross(y, z));
    const vec yz = cross(y, z), zx = cross(z, x), xy = cross(x, y);
    const vec eye = rdv(camera + 0x40);
    const float zoom = rdf(camera + 0xA4);
    if (!(fabsf(det) > 1e-12f) || !(zoom > 0.01f)) return 0;
    const int flip = winding(mesh) * det < 0.0f;

    /* Half a line's width at a distance of 1: the picture is 2 / zoom high there. Attacks, the ones with a full alpha,
     * have wider lines. Small shapes on the screen have fewer lines, not to become a blot. */
    const float width = rdf(rd(s_drawer + DRAWER_STATE) + 0x2C) > 0.95f ? 2.6f : 1.5f;
    const float half = width / 1080.0f / zoom;
    const float size = sqrtf(dot(x, x)) * zoom * 540.0f / sqrtf(dot(sub(at, eye), sub(at, eye)) + 0.01f);
    const uint32_t every = size > 45.0f ? 1 : size > 18.0f ? 2 : 3;

    uint32_t v = 0, n = 0, strip = 0;
    for (uint32_t i = 0; i < count; strip++) {
        const uint8_t* from[STRIP_POINTS];
        vec p[STRIP_POINTS], own[STRIP_POINTS];
        uint32_t points = 0;
        for (; i < count && get16(line + i * 2) != 0xFFFFu; i++) {
            const uint32_t index = get16(line + i * 2);
            if (index >= vertex_count || points == STRIP_POINTS) return 0;
            const uint8_t* const a = old + index * VERTEX_SIZE;
            const vec o = {getf(a), getf(a + 4), getf(a + 8)};
            const vec w = {x.x * o.x + y.x * o.y + z.x * o.z + at.x, x.y * o.x + y.y * o.y + z.y * o.z + at.y,
                           x.z * o.x + y.z * o.y + z.z * o.z + at.z};
            if (points) {   /* the rings at the poles are a single point */
                const vec step = sub(w, p[points - 1]);
                if (dot(step, step) < 1e-10f) continue;
            }
            from[points] = a;
            own[points] = o;
            p[points++] = w;
        }
        i++;
        if (points < 2 || strip % every) continue;
        if (v + points * 2 > WIRE_VERTICES || n + (points - 1) * 6 > WIRE_INDICES) break;

        const vec ends = sub(p[0], p[points - 1]);
        const int closed = points > 2 && dot(ends, ends) < 1e-8f;
        for (uint32_t k = 0; k < points; k++) {
            const vec before = k ? p[k - 1] : closed ? p[points - 2] : p[0];
            const vec after = k + 1 < points ? p[k + 1] : closed ? p[1] : p[k];
            const vec to_eye = sub(eye, p[k]);
            vec side = cross(sub(after, before), to_eye);
            const float length = sqrtf(dot(side, side));
            const float by = length > 1e-9f ? half * sqrtf(dot(to_eye, to_eye)) / length : 0.0f;
            side = (vec){side.x * by, side.y * by, side.z * by};
            const float step[3] = {dot(yz, side) / det, dot(zx, side) / det, dot(xy, side) / det};
            for (int s = -1; s <= 1; s += 2, v++) {
                uint8_t* const to = made + v * VERTEX_SIZE;
                memcpy(to, from[k], VERTEX_SIZE);
                putf(to, own[k].x + (float)s * step[0]);
                putf(to + 4, own[k].y + (float)s * step[1]);
                putf(to + 8, own[k].z + (float)s * step[2]);
            }
            if (!k) continue;
            const uint32_t a = v - 4;   /* two triangles between the last pair of vertices and this one */
            const uint32_t quad[6] = {a, a + 1, a + 2, a + 2, a + 1, a + 3};
            for (uint32_t q = 0; q < 6; q += 3) {
                put16(quads + n++ * 2, quad[q]);
                put16(quads + n++ * 2, quad[q + (flip ? 2 : 1)]);
                put16(quads + n++ * 2, quad[q + (flip ? 1 : 2)]);
            }
        }
    }
    *vertices_made = v;
    return n;
}

/* The lines of a mesh: for one of our shapes, draws the strips instead. The game copies them before it returns. */
static void outline(des_plugin_ctx* ctx)
{
    uint64_t* const r = s_api->gpr(ctx);
    const uint32_t mesh = (uint32_t)r[3], view = (uint32_t)r[4];
    uint32_t vertices = 0;
    const double from = now_ms();
    const uint32_t indices = s_drawer && s_wire ? make_wire(mesh, view, &vertices) : 0;
    if (!indices) {
        if (s_drawer) s_unwired++;
        s_outline(ctx);
        return;
    }
    const uint64_t sp = r[1];
    r[1] = sp - 0x100;
    wr((uint32_t)r[1], (uint32_t)(sp >> 32)), wr((uint32_t)r[1] + 4, (uint32_t)sp);
    wr((uint32_t)r[1] + 0x70, 0), wr((uint32_t)r[1] + 0x74, VERTEX_SIZE);   /* the ninth value */
    r[3] = view, r[4] = TRIANGLES, r[5] = 0, r[6] = vertices - 1, r[7] = indices;
    r[8] = s_wire + WIRE_VERTICES * VERTEX_SIZE, r[9] = 0, r[10] = s_wire;
    s_draw_user(ctx);
    r[1] = sp;
    s_wired++;
    s_wire_ms += now_ms() - from;
}

static void draw_shape(des_plugin_ctx* ctx, des_game_fn fn)
{
    s_drawer = (uint32_t)s_api->gpr(ctx)[3];
    if (!s_heap) {
        const uint32_t meshes = rd(s_drawer + DRAWER_MESHES), mesh = meshes ? rd(meshes + 4) : 0;
        if (mesh) s_heap = rd(mesh + MESH_HEAP);
    }
    fn(ctx);
    s_drawer = 0;
}

static void sphere(des_plugin_ctx* ctx) { draw_shape(ctx, s_sphere); }
static void capsule(des_plugin_ctx* ctx) { draw_shape(ctx, s_capsule); }

/* What a frame draws and costs, in the log: ten times, every 600 frames. */
static void report(double ms)
{
    static double total;
    static unsigned frames, reports;
    if (reports >= 10) return;
    total += ms;
    if (s_attacks > s_most_attacks) s_most_attacks = s_attacks;
    if (s_bodies > s_most_bodies) s_most_bodies = s_bodies;
    if (++frames < 600) return;
    s_api->log("hitboxes", "most: %u attacks, %u characters; %.2f ms a frame; %u looks set, %u missed; "
               "%u wireframes, %u without, %.2f ms a frame",
               s_most_attacks, s_most_bodies, total / frames, s_filled, s_missed, s_wired, s_unwired,
               s_wire_ms / frames);
    if (readable(s_player, BODY_SIZE))
        s_api->log("hitboxes", "the player: at %g %g %g, height %g, radius %g", rdf(s_player + BODY_POSITION),
                   rdf(s_player + BODY_POSITION + 4), rdf(s_player + BODY_POSITION + 8), rdf(s_player + BODY_HEIGHT),
                   rdf(s_player + BODY_RADIUS));
    else
        s_api->log("hitboxes", "the player: not found");
    s_most_attacks = s_most_bodies = s_filled = s_missed = 0;
    s_wired = s_unwired = 0;
    s_wire_ms = 0.0;
    total = 0.0;
    frames = 0;
    reports++;
}

static void cameras(des_plugin_ctx* ctx)
{
    s_cams = (uint32_t)s_api->gpr(ctx)[3];
    s_cameras(ctx);
}

/* The game submits each of its debug layers at the end of a frame. Draw to the 3D one first. */
static void submit(des_plugin_ctx* ctx)
{
    const uint32_t layer = (uint32_t)s_api->gpr(ctx)[3];
    const uint32_t gfx = readable(PP_GFX, 4) ? rd(PP_GFX) : 0;
    if (readable(gfx, 0x50) && layer == rd(gfx + GFX_LAYER)) {
        const uint32_t cams = s_cams;
        s_cams = 0;
        const uint32_t camera = readable(cams, 8) ? rd(cams + CAMS_DRAWN) : 0;
        const uint32_t buffer = readable(layer, 0x2C) ? rd(layer + LAYER_BUFFER) : 0;
        if ((s_show_characters || s_show_attacks) && readable(camera, CAM_SIZE) && readable(buffer, 0x20)) {
            const double from = now_ms();
            s_attacks = s_bodies = 0;
            static const float blue[3] = {0.1f, 0.45f, 1.0f}, yellow[3] = {1.0f, 0.85f, 0.15f};
            get_wire(ctx);
            if (s_wire && !s_wired && s_unwired > 200) {   /* it doesn't work here: better filled than nothing */
                s_wire = 0;
                s_api->log("hitboxes", "the wireframes could not be made: filled shapes instead");
            }
            const int wire = s_wire && !s_show_filled;
            uint32_t next = rd(buffer + 8);
            ask_state(layer);
            if (s_show_attacks) draw_attacks(ctx, buffer);
            set_look(buffer, next, wire, wire ? 1.0f : 0.5f, 0);   /* in the game's colours: they tell an attack's state */
            next = rd(buffer + 8);
            ask_state(layer);
            if (s_show_characters) draw_characters(ctx, buffer);
            const unsigned filled = s_filled;
            set_look(buffer, next, wire, wire ? 0.9f : 0.3f, wire ? yellow : blue);
            if (s_bodies && s_filled == filled) s_missed++;
            show_layer(ctx, gfx, layer, camera);
            report(now_ms() - from);
        }
        forget_pages();
    }
    s_submit(ctx);
}

/* The memory shared with the app, zeros at first. The app writes the first word, the plugin the second. */
#define SHARED_NAME     "Local\\DemonsToolsClassicHitboxes"
#define SHARED_SIZE     4096
#define SHOW_CHARACTERS 1u
#define SHOW_ATTACKS    2u
#define SHOW_FILLED     4u
#define SEE_THROUGH     8u

typedef struct {
    uint32_t wanted;                      /* the four above */
    uint32_t alive;                       /* Windows' clock (GetTickCount), once a frame: the plugin runs */
} shared_t;

static volatile shared_t* s_shared;

static int open_shared(void)
{
#ifdef _WIN32
    /* Kept until the game closes. */
    const HANDLE map = CreateFileMappingA(INVALID_HANDLE_VALUE, 0, PAGE_READWRITE, 0, SHARED_SIZE, SHARED_NAME);
    s_shared = map ? (volatile shared_t*)MapViewOfFile(map, FILE_MAP_ALL_ACCESS, 0, 0, SHARED_SIZE) : 0;
#endif
    return s_shared != 0;
}

static void every_frame(void* user)
{
    static uint32_t was;
    (void)user;
    if (!s_shared) return;
#ifdef _WIN32
    s_shared->alive = GetTickCount();
#endif
    const uint32_t wanted = s_shared->wanted;
    if (wanted == was) return;
    was = wanted;
    s_show_characters = (wanted & SHOW_CHARACTERS) != 0;
    s_show_attacks = (wanted & SHOW_ATTACKS) != 0;
    s_show_filled = (wanted & SHOW_FILLED) != 0;
    s_see_through = (wanted & SEE_THROUGH) != 0;
    s_api->log("hitboxes", "characters %s, attacks %s, %s, %s", s_show_characters ? "shown" : "hidden",
               s_show_attacks ? "shown" : "hidden", s_show_filled ? "filled" : "wireframe",
               s_see_through ? "seen through walls" : "hidden by walls");
}

EXPORT int des_plugin_init(const des_plugin_api* api)
{
    if (api->version < 1 || api->size < sizeof(des_plugin_api)) return 1;
    s_api = api;
    if (strcmp(api->disc, "BLUS30443") != 0) {
        api->log("hitboxes", "only for the US disc (BLUS30443), not %s", api->disc);
        return 1;
    }
    const des_game_fn cams = api->find(FN_CAMERAS), out = api->find(FN_SUBMIT);
    s_draw_attack = api->find(FN_DRAW_ATTACK);
    s_draw_body = api->find(FN_DRAW_BODY);
    s_send_camera = api->find(FN_SEND_CAMERA);
    s_cmd_begin = api->find(FN_CMD_BEGIN);
    s_cmd_end = api->find(FN_CMD_END);
    if (!cams || !out || !s_draw_attack || !s_draw_body || !s_send_camera || !s_cmd_begin || !s_cmd_end) {
        api->log("hitboxes", "the game's drawing code was not found: not used");
        return 1;
    }
    if (api->hook(cams, cameras, &s_cameras) != 0 || api->hook(out, submit, &s_submit) != 0) {
        api->log("hitboxes", "the hooks failed: not used");
        return 1;
    }
    /* Without these, the shapes are filled. */
    const des_game_fn sph = api->find(FN_SPHERE), cap = api->find(FN_CAPSULE), lines = api->find(FN_OUTLINE);
    const des_game_fn user = api->find(FN_DRAW_USER);
    if (sph && cap && lines && user && api->hook(sph, sphere, &s_sphere) == 0 &&
        api->hook(cap, capsule, &s_capsule) == 0 && api->hook(lines, outline, &s_outline) == 0)
        s_draw_user = user;
    else
        api->log("hitboxes", "no wireframe: the shapes will be filled");
    api->on_frame(every_frame, 0);
    api->log("hitboxes", open_shared() ? "version " HITBOX_VERSION " ready: Demon's Tools Classic chooses what it shows"
                                       : "version " HITBOX_VERSION ": the app can't reach it, so nothing will show");
    return 0;
}
