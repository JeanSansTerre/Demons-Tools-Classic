/* Hitboxes and other hidden views for Demon's Souls (BLUS30443) in Soulbrandt: a native plugin (Soulbrandt's docs/143, section 8).
 *
 * The retail game still has the code its developers used to draw attack and character hitboxes, and the layer it draws
 * to. Two things were cut: the calls to that code, and the step that puts the layer on the screen. This plugin does
 * both once a frame, with the game's own functions, just before the game hands the layer to its renderer. The layer is
 * drawn over the finished picture, from the game's camera. The navmesh, event areas, enemy paths, sight and sounds are
 * read from the game's memory and drawn on the same layer, and the map and others can be hidden by the game's switches.
 *
 * The developers saw wireframes, made of lines, and Soulbrandt can't draw those. So each line is turned into a thin
 * strip of triangles, always facing the camera and as wide on the screen near as far.
 *
 * The map's collision is in collision.h.
 *
 * It also makes an enemy repeat an attack, or do the one the player picked: attacks.h.
 *
 * What to show is chosen in Demon's Tools Classic: the app and this plugin share a small piece of memory (SHARED_NAME).
 * Nothing shows until the app asks for it. */
#include "des_plugin.h"

#define HITBOX_VERSION "23"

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
#define FN_SET_STATE    0x000B80A0u   /* (STATE_..., value): for the draws after it, until it is set again */
/* (world, ray, result): the nearest thing in the ray's way. The game goes there by a jump at 0x12280, which `find` can't
 * give in a form to call: the jump is only carried out by the code that called it. So this is where it leads, and RAY_TOC
 * is what the jump adds to r2. */
#define FN_RAY          0x011BB590u
#define RAY_TOC         0x1EB6Cu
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
#define RAY_SIZE        0x90u         /* after them: a ray (0x30 bytes) and its result, for the game's thread */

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


/* What the app can ask for: the first word of the shared memory. */
#define SHOW_CHARACTERS 0x001u
#define SHOW_ATTACKS    0x002u
#define SHOW_FILLED     0x004u
#define SEE_THROUGH     0x008u
#define SHOW_NAVMESH    0x010u
#define SHOW_PATHS      0x020u
#define SHOW_SIGHT      0x040u
#define SHOW_SOUND      0x080u
#define HIDE_MAP        0x100u        /* then the objects, characters and effects */
#define SHOW_AREAS      0x1000u
#define SHOW_HURTBOXES  0x2000u
#define BODIES_HIDE     0x4000u       /* with SEE_THROUGH: lines show through walls, but not through characters */
#define IN_3D           0x8000u       /* enemy sight and sounds: not only flat on the ground */
#define SHOW_SOLID      0x10000u      /* the map's collision */
#define ANY_VIEW        (SHOW_SOLID | SHOW_HURTBOXES | SHOW_NAVMESH | SHOW_PATHS | SHOW_SIGHT | SHOW_SOUND | SHOW_AREAS)

static const des_plugin_api* s_api;
static uint32_t s_wanted;
static unsigned s_most_lines[16];          /* of each view, for the log */
static des_game_fn s_cameras, s_submit;   /* the hooked functions' own code */
static des_game_fn s_draw_attack, s_draw_body, s_send_camera, s_cmd_begin, s_cmd_end;
static uint32_t s_cams;                   /* this frame's cameras; 0 outside the world (menus, loading) */
static int s_show_characters, s_show_attacks, s_show_filled, s_see_through;
static volatile int s_bodies_hide;        /* see-through, but not where a character is seen */
static int s_logged_layer, s_logged_full;
static unsigned s_attacks, s_bodies;      /* drawn in this frame */
static uint32_t s_player;                 /* the player's body */
static unsigned s_most_attacks, s_most_bodies, s_filled, s_missed;

/* Wireframes. The renderer's thread finds the game's heap, the game's thread takes a block from it for the strips. */
static des_game_fn s_set_state;
static des_game_fn s_sphere, s_capsule, s_outline, s_draw_user;   /* s_draw_user: 0 when wireframes can't be drawn */
static volatile uint32_t s_heap, s_wire;
static uint32_t s_drawer;                 /* the shape being drawn; 0 outside one of ours */
static unsigned s_carrying;              /* meshes of this shape seen so far, when it carries a view */
static volatile uint32_t s_attack_strips = 1;   /* draw one line of each attack in so many: more when there are many */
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
    if (!s_logged_full++) s_api->log("demons_tools_classic", "too many shapes for one frame: some are left out");
    return 0;
}

/* What one frame may send to the renderer, in bytes. Its output buffer is about 6 MB, shared with the game's own
 * picture, and Soulbrandt stops the renderer for good when it waits too long for room there: too many shapes at once
 * froze the game. What is nearest to the player goes first, and the rest is left out. */
#define FRAME_BYTES     (256 * 1024)
#define HIDDEN_BYTES(n) ((n) + (n) * 3 / 5)  /* lines that characters hide are cut in more pieces */
#define ATTACK_LINES    (23 * 1024)   /* an attack's shape, measured: as lines, all of them, and filled */
#define ATTACK_FILLED   (29 * 1024)

static int s_left;                        /* of FRAME_BYTES */
static unsigned s_cut;                    /* shapes left out, for the log */

static int draw_attack(des_plugin_ctx* ctx, uint32_t buffer, uint32_t attack)
{
    if (!readable(attack, ATK_SIZE) || !readable(rd(attack + ATK_SHAPE), 0x40)) return 1;
    if (rd(attack + ATK_OWNER) == 0xFFFFFFFFu) return 1;
    if (!room(buffer, ROOM_ATTACK)) return 0;
    const int lines = s_wire && !s_show_filled;
    const int bytes = lines ? (s_bodies_hide ? HIDDEN_BYTES(ATTACK_LINES + ATTACK_LINES / 6) : ATTACK_LINES) / (int)s_attack_strips : ATTACK_FILLED;
    if (bytes > s_left) {
        s_cut++;
        return 0;
    }
    s_left -= bytes;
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
        s_api->log("demons_tools_classic", "layer: commands %08X, list %08X, colour %08X, depth %08X, drawable %08X, camera %08X",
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
    if (depth && s_see_through && !s_bodies_hide) ADD(LIST_CLEAR, 2, 0, ONE, 0);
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
        wr(value, s_see_through && !(s_bodies_hide && wire) ? BLEND_THROUGH : BLEND_HIDDEN);
        wr(value + 4, wire != 0);
        wr(state, fields | STATE_BLEND | STATE_OUTLINE);
        for (uint32_t c = color; c < color + 0x20; c += 0x10) {
            for (uint32_t i = 0; rgb && i < 3; i++) wrf(c + i * 4, rgb[i]);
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
        block = call_game(ctx, alloc, heap, WIRE_SIZE + RAY_SIZE, 0x10);
        r[2] = toc;
    }
    if (block && readable(block, WIRE_SIZE + RAY_SIZE)) s_wire = block;
    s_api->log("demons_tools_classic", "wireframe: %s (%08X)", s_wire ? "ready" : "no memory for it, filled shapes instead", block);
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

/* Half a line's width at a distance of 1: the picture is 2 / zoom high there. Attacks, the ones with a full alpha, have
 * wider lines. */
static float line_width(float zoom)
{
    return (rdf(rd(s_drawer + DRAWER_STATE) + 0x2C) > 0.95f ? 2.6f : 1.5f) / 1080.0f / zoom;
}

/* Draw one strip in so many: small shapes on the screen have fewer lines, not to become a blot. */
static uint32_t line_skip(vec x, vec away, float zoom)
{
    const float size = sqrtf(dot(x, x)) * zoom * 540.0f / sqrtf(dot(away, away) + 0.01f);
    const uint32_t every = size > 45.0f ? 1 : size > 18.0f ? 2 : 3, many = s_attack_strips;
    return every < many ? many : every;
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

    const float half = line_width(zoom);
    const uint32_t every = line_skip(x, sub(at, eye), zoom);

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

/* The renderer's states, by the game's numbers. */
#define ST_DEPTH        0x06u
#define ST_DEPTH_FUNC   0x07u
#define ST_DEPTH_WRITE  0x08u
#define VIEW_STATES     0x08u         /* -> the game's copy of each state, a word each, from +0x10 on */
#define ST_CACHED       0x10u
#define CMP_LESS_EQUAL  3u

static void set_state(des_plugin_ctx* ctx, uint32_t id, uint32_t value) { call_game(ctx, s_set_state, id, value, 0); }

/* What the next draws do where something is in front of them: hide, or show through it. */
static void set_depth(des_plugin_ctx* ctx, int hides)
{
    set_state(ctx, ST_DEPTH, hides != 0);
    set_state(ctx, ST_DEPTH_FUNC, CMP_LESS_EQUAL);
    set_state(ctx, ST_DEPTH_WRITE, 0);
}

static void restore_depth(des_plugin_ctx* ctx, uint32_t view)
{
    const uint32_t states = rd(view + VIEW_STATES);
    for (uint32_t id = ST_DEPTH; states && id <= ST_DEPTH_WRITE; id++) set_state(ctx, id, rd(states + ST_CACHED + id * 4));
}

/* Draws the triangles in s_wire. The game copies them before it returns. */
static void draw_strips(des_plugin_ctx* ctx, uint32_t view, uint32_t vertices, uint32_t indices)
{
    uint64_t* const r = s_api->gpr(ctx);
    const uint64_t sp = r[1];
    r[1] = sp - 0x100;
    wr((uint32_t)r[1], (uint32_t)(sp >> 32)), wr((uint32_t)r[1] + 4, (uint32_t)sp);
    wr((uint32_t)r[1] + 0x70, 0), wr((uint32_t)r[1] + 0x74, VERTEX_SIZE);   /* the ninth value */
    r[3] = view, r[4] = TRIANGLES, r[5] = 0, r[6] = vertices - 1, r[7] = indices;
    r[8] = s_wire + WIRE_VERTICES * VERTEX_SIZE, r[9] = 0, r[10] = s_wire;
    s_draw_user(ctx);
    r[1] = sp;
}

/* ---- The other views: the navmesh, event areas, enemy paths, sight and sounds. Their data is read from the game's
 * memory on the game's thread and drawn as lines and triangles in the world. To get them into the picture, each view
 * has the game draw one more capsule, the "carrier": when the renderer's thread comes to it, the view's shapes are drawn
 * in its place. The carrier's alpha tells which view it stands for. */

#define PP_NAV_MAN      0x01B4AC70u   /* +4, +8: the maps, begin and end */
#define MAP_PARTS       0x08u
#define MAP_PART_COUNT  0x0Cu
#define PART_SIZE       0x1Cu
#define PART_MESH       0x0Cu
#define NAV_GRAPH       0x14u         /* +0xC, +0x10: the gate nodes, begin and end; node -> -> +4: its place */
#define NAV_DATA        0x08u         /* -> -> the header */
#define NAV_MATRIX      0x10u         /* 3 rows of 4: to the world */
#define NAV_VERTICES    0x04u         /* how many, then where */
#define NAV_TRIANGLES   0x0Cu         /* the same */
#define TRIANGLE_SIZE   0x1Cu         /* 3 vertices, 3 neighbours, flags */

#define PP_AI_MAN       0x01B49BD8u
#define AI_LIST         0x38u         /* begin, end */
#define AI_CHR          0x10u
#define AI_PARAMS       0x38u         /* how far it sees at +0x20, to each side at +0x28 (degrees), all around at +0x38 */
#define AI_PATH         0x3Cu         /* -> +4: the path */
#define PATH_LEGS       0x10u
#define LEG_SIZE        0x50u
#define LEG_IDS         0x08u         /* begin, end */
#define LEG_USED        0x18u
#define LEG_GATES       0x28u
#define LEG_START       0x30u
#define LEG_END         0x40u
#define AI_SOUNDS       0x60u         /* three lists, 0x30 apart: begin at +4, end at +8 */
#define SOUND_SIZE      0x30u
#define CHR_HP          0x3C4u
#define CHR_EFFECTS     0x304u        /* -> +4: the first; +0x10 its state (0, 1: off), +0x1C its row, +0x20 the next */
#define EFFECT_SIGHT_CUT 0xF4u

#define PP_AREAS        0x01B42A80u   /* -> -> +0x14: the head of a sorted tree, +0x18: how many */
#define NODE_AREA       0x10u
#define NODE_END        0x15u

#define SHOW_SWITCHES   0x019D9C60u   /* a byte each: map, objects, characters, effects; 1: shown */

/* A view's fill comes right after its lines. */
enum { VIEW_NAVMESH, VIEW_NAVMESH_FILL, VIEW_AREAS, VIEW_PATHS, VIEW_SIGHT, VIEW_SIGHT_FILL, VIEW_SIGHT_ROUND,
       VIEW_SOUND, VIEW_SOUND_FILL, VIEW_SOUND_ROUND, VIEW_HURT, VIEW_HURT_FILL, VIEW_BODY, VIEW_BODY_FILL,
       VIEW_SOLID, VIEW_SOLID_FILL, VIEWS };
/* VIEW_BODY: the characters' own capsules. FILL: on the ground, for sight and sounds; ROUND: around the lines above and
 * below it, more transparent because one looks through several. */
static const float s_view_rgb[VIEWS][3] = {
    {0.1f, 0.9f, 0.9f}, {0.1f, 0.6f, 0.9f}, {1.0f, 1.0f, 1.0f}, {0.3f, 1.0f, 0.2f},
    {1.0f, 0.3f, 0.9f}, {1.0f, 0.3f, 0.9f}, {1.0f, 0.3f, 0.9f}, {1.0f, 0.55f, 0.1f}, {1.0f, 0.55f, 0.1f}, {1.0f, 0.55f, 0.1f},
    {0.1f, 0.1f, 0.9f}, {0.1f, 0.1f, 0.9f}, {1.0f, 0.85f, 0.15f}, {0.1f, 0.45f, 1.0f},
    {0.65f, 0.45f, 1.0f}, {0.55f, 0.35f, 1.0f}};
/* How solid each is. Lines and fills must stay further apart than all the steps below together. */
static const float s_view_alpha[VIEWS] = {0.80f, 0.25f, 0.80f, 0.80f, 0.80f, 0.12f, 0.08f, 0.80f, 0.16f, 0.10f,
                                         0.80f, 0.20f, 0.80f, 0.30f, 0.80f, 0.22f};

#define NAV_BYTES       (112 * 1024)  /* the navmesh's part of it: it comes closer rather than take more */
#define POINT_BYTES     (2 * (int)VERTEX_SIZE)
#define SEGMENT_BYTES   24
#define FILL_BYTES      32            /* a capsule's: its triangles share their corners */
#define SECTOR_FILL_BYTES 48          /* a flat disc's: each has a corner of its own */
#define NAV_FILL_BYTES  108           /* the navmesh's: they may not */

#define CHR_PARTS       0x14u         /* in its physics -> +0x1C: the body parts, +8 where and +0xC how many */
#define PART_SHAPE      0x10u
#define PART_LAYER      0x2Cu         /* the low 6 bits: 8 and 11 can be hit */
#define PART_MATRIX     0xE0u         /* 3 columns, then the place; 16 bytes each */
#define PART_BODY_SIZE  0x120u
#define SHAPE_KIND      0x0Cu         /* 2: sphere, 6: capsule; +0x10 its radius, +0x20 and +0x30 a capsule's ends */
#define MAX_PARTS       128u
#define HURT_NEAR       20.0f

#define NAV_NEAR        12.0f         /* metres around the player */
#define NAV_HEIGHT      5.0f          /* and above or below */
#define AREAS_NEAR      40.0f
#define ENEMIES_NEAR    60.0f
#define VIEW_POINTS     8000u         /* the most for one view */
#define VIEW_FILLS      4000u
#define FRAMES          4u            /* the renderer is at most this far behind the game's thread */
#define ALPHA_STEP      0.00025f      /* a carrier's alpha: its view's, and a step for each view and frame, too small to see */
#define PI              3.14159265f

typedef struct { vec p[3]; } fill_t;
typedef struct {
    unsigned points, fills;
    vec point[VIEW_POINTS];               /* lines, joined where one starts at the last one's end */
    uint8_t first[VIEW_POINTS];           /* 1: a new line starts here */
    fill_t fill[VIEW_FILLS];
} view_t;

_Static_assert(VIEWS <= sizeof s_most_lines / sizeof s_most_lines[0], "a view without its place in the log");
static view_t s_views[FRAMES][VIEWS];
static view_t* s_view;                    /* the one being filled */
static unsigned s_frame;                  /* which of s_views this frame fills */
static unsigned s_parts, s_other_parts, s_other_kind;   /* body parts drawn, and ones of a shape not known, for the log */
static volatile unsigned s_carried;
static float s_nav_near;
static int s_fill_bytes = FILL_BYTES;

static vec add(vec a, vec b) { return (vec){a.x + b.x, a.y + b.y, a.z + b.z}; }
static vec mul(vec a, float f) { return (vec){a.x * f, a.y * f, a.z * f}; }
static int sound_vec(vec a) { return fabsf(a.x) < 1e5f && fabsf(a.y) < 1e5f && fabsf(a.z) < 1e5f; }

static int same(vec a, vec b) { return a.x == b.x && a.y == b.y && a.z == b.z; }

/* Takes a shape's bytes from the frame's; 0 when there are not enough left. */
static int spend(int bytes)
{
    if (s_bodies_hide) bytes = HIDDEN_BYTES(bytes);
    if (bytes > s_left) {
        s_cut++;
        return 0;
    }
    s_left -= bytes;
    return 1;
}

static void add_line(vec a, vec b)
{
    const unsigned n = s_view->points;
    const int joined = n && same(s_view->point[n - 1], a);
    if (n + 2 > VIEW_POINTS || !sound_vec(a) || !sound_vec(b)) return;
    if (!spend((joined ? 1 : 2) * POINT_BYTES + SEGMENT_BYTES)) return;
    if (!joined) s_view->point[n] = a, s_view->first[n] = 1, s_view->points++;
    s_view->point[s_view->points] = b, s_view->first[s_view->points] = 0, s_view->points++;
}

static void add_fill(vec a, vec b, vec c)
{
    if (s_view->fills == VIEW_FILLS || !sound_vec(a) || !sound_vec(b) || !sound_vec(c) || !spend(s_fill_bytes)) return;
    s_view->fill[s_view->fills++] = (fill_t){{a, b, c}};
}

/* A circle around `at`, in the plane of u and v (their lengths: the radius). */
static void add_circle(vec at, vec u, vec v)
{
    vec was = add(at, u);
    for (int i = 1; i <= 32; i++) {
        const float a = (float)i * PI / 16.0f;
        const vec p = add(at, add(mul(u, cosf(a)), mul(v, sinf(a))));
        add_line(was, p);
        was = p;
    }
}

static void add_sphere(vec at, float r)
{
    const vec x = {r, 0, 0}, y = {0, r, 0}, z = {0, 0, r};
    add_circle(at, x, z);
    add_circle(at, x, y);
    add_circle(at, z, y);
}

#define FLOOR_LIFT      0.3f          /* flat shapes lie this far above the feet, for the floor not to hide them */

#define SECTOR_STEPS    32

/* Which way a sector's edge goes at one of its steps, from 0 to SECTOR_STEPS. */
static vec sector_way(vec front, float half, int step)
{
    const float a = (half > PI - 0.01f ? PI : half) * ((float)step * 2.0f / (float)SECTOR_STEPS - 1.0f);
    const vec right = {front.z, 0, -front.x};
    return add(mul(front, cosf(a)), mul(right, sinf(a)));
}

/* Part of a flat disc, filled: `half` radians to each side of `front`. `reach`: how far it goes at each step, when not
 * `r` everywhere. The fill goes to the view after this one. */
static void add_sector(vec at, vec front, float half, float r, const float* reach)
{
    const int whole = half > PI - 0.01f;
    at.y += FLOOR_LIFT;
    vec was = at;
    for (int i = 0; i <= SECTOR_STEPS; i++) {
        const vec p = add(at, mul(sector_way(front, half, i), reach ? reach[i] : r));
        if (i || !whole) add_line(was, p);
        if (i) {
            s_view++;
            s_fill_bytes = SECTOR_FILL_BYTES;
            add_fill(at, was, p);
            s_fill_bytes = FILL_BYTES;
            s_view--;
        }
        was = p;
    }
    if (!whole) add_line(was, at);
}

/* A list's begin and count, from its begin and end pointers; 0 when it is empty or doesn't look like one. */
static uint32_t list_of(uint32_t at, uint32_t stride, uint32_t most, uint32_t* begin)
{
    if (!readable(at, 8)) return 0;
    const uint32_t from = rd(at), to = rd(at + 4);
    if (!from || to <= from || (to - from) % stride || (to - from) / stride > most || !readable(from, to - from)) return 0;
    *begin = from;
    return (to - from) / stride;
}

static uint32_t follow(uint32_t at) { return readable(at, 4) ? rd(at) : 0; }

typedef struct { uint32_t vertices, triangles, vertex_count, count; vec x, y, z, at; } nav_t;

static int open_nav(uint32_t mesh, nav_t* n)
{
    if (!readable(mesh, 0x40)) return 0;
    const uint32_t header = follow(rd(mesh + NAV_DATA));
    if (!readable(header, 0x14)) return 0;
    n->vertex_count = rd(header + NAV_VERTICES), n->vertices = rd(header + NAV_VERTICES + 4);
    n->count = rd(header + NAV_TRIANGLES), n->triangles = rd(header + NAV_TRIANGLES + 4);
    if (!n->count || n->count > 65536 || n->vertex_count > 65536 || !readable(n->vertices, n->vertex_count * 12) ||
        !readable(n->triangles, n->count * TRIANGLE_SIZE)) return 0;
    const uint32_t m = mesh + NAV_MATRIX;
    n->x = (vec){rdf(m), rdf(m + 0x10), rdf(m + 0x20)}, n->y = (vec){rdf(m + 4), rdf(m + 0x14), rdf(m + 0x24)};
    n->z = (vec){rdf(m + 8), rdf(m + 0x18), rdf(m + 0x28)}, n->at = (vec){rdf(m + 0xC), rdf(m + 0x1C), rdf(m + 0x2C)};
    return 1;
}

static int nav_triangle(const nav_t* n, uint32_t i, vec p[3])
{
    if (i >= n->count) return 0;
    for (uint32_t k = 0; k < 3; k++) {
        const uint32_t v = rd(n->triangles + i * TRIANGLE_SIZE + k * 4);
        if (v >= n->vertex_count) return 0;
        const vec o = rdv(n->vertices + v * 12);
        p[k] = add(add(mul(n->x, o.x), mul(n->y, o.y)), add(mul(n->z, o.z), n->at));
    }
    return 1;
}

static vec middle(const vec p[3]) { return mul(add(add(p[0], p[1]), p[2]), 1.0f / 3.0f); }

/* The triangle's closest point to the player is near enough: by its box, so that a large one underfoot counts. */
static int near_box(const vec p[3], vec at)
{
    const float lo_x = fminf(p[0].x, fminf(p[1].x, p[2].x)), hi_x = fmaxf(p[0].x, fmaxf(p[1].x, p[2].x));
    const float lo_y = fminf(p[0].y, fminf(p[1].y, p[2].y)), hi_y = fmaxf(p[0].y, fmaxf(p[1].y, p[2].y));
    const float lo_z = fminf(p[0].z, fminf(p[1].z, p[2].z)), hi_z = fmaxf(p[0].z, fmaxf(p[1].z, p[2].z));
    const float x = fmaxf(fmaxf(lo_x - at.x, at.x - hi_x), 0.0f), z = fmaxf(fmaxf(lo_z - at.z, at.z - hi_z), 0.0f);
    return x * x + z * z < s_nav_near * s_nav_near && lo_y - at.y < NAV_HEIGHT && at.y - hi_y < NAV_HEIGHT;
}

/* Whether a triangle's side c was drawn with the neighbour that shares it. */
static int drawn_before(const nav_t* n, uint32_t i, uint32_t c, vec at)
{
    const uint32_t own = n->triangles + i * TRIANGLE_SIZE, a = rd(own + c * 4), b = rd(own + (c + 1) % 3 * 4);
    for (uint32_t k = 3; k < 6; k++) {
        const uint32_t other = rd(own + k * 4);
        if (other >= i) continue;   /* none is -1 */
        int shared = 0;
        for (uint32_t v = 0; v < 3; v++) {
            const uint32_t w = rd(n->triangles + other * TRIANGLE_SIZE + v * 4);
            shared += w == a || w == b;
        }
        vec p[3];
        if (shared == 2 && nav_triangle(n, other, p) && near_box(p, at)) return 1;
    }
    return 0;
}

static void scan_navmesh(vec at)
{
    uint32_t map = 0;
    const uint32_t n = list_of(follow(PP_NAV_MAN) + 4, 4, 256, &map);
    for (uint32_t i = 0; i < n; i++) {
        const uint32_t m = rd(map + i * 4);
        if (!readable(m, 0x34)) continue;
        const uint32_t parts = rd(m + MAP_PARTS), count = rd(m + MAP_PART_COUNT);
        if (count > 4096 || !readable(parts, count * PART_SIZE)) continue;
        for (uint32_t k = 0; k < count; k++) {
            nav_t nav;
            if (!open_nav(rd(parts + k * PART_SIZE + PART_MESH), &nav)) continue;
            for (uint32_t t = 0; t < nav.count; t++) {
                vec p[3];
                if (!nav_triangle(&nav, t, p) || !near_box(p, at)) continue;
                for (int c = 0; c < 3; c++) p[c].y += 0.1f;   /* just above the floor it lies on */
                if (s_show_filled) add_fill(p[0], p[1], p[2]);
                for (uint32_t c = 0; c < 3; c++)
                    if (!drawn_before(&nav, t, c, at)) add_line(p[c], p[(c + 1) % 3]);
            }
        }
    }
}

/* The navmesh around the player. The game's own view of all of it can run out of memory; this one has a fixed size, and
 * comes closer where there is too much of it. Looking through every triangle takes a while, so what was found is kept
 * until the player has moved. */
static void find_navmesh(vec at)
{
    static view_t kept;
    static int cost;
    static vec was;
    static unsigned age;
    static int look;
    view_t* const out = s_view;
    const vec moved = sub(at, was);
    const int left = s_left;
    if (age && age < 60 && dot(moved, moved) < 1.0f && look == (s_bodies_hide | s_show_filled << 1)) {
        age++;
    } else {
        s_view = &kept;
        was = at, age = 1, look = s_bodies_hide | s_show_filled << 1;
        for (s_nav_near = NAV_NEAR; s_nav_near > 2.0f; s_nav_near *= 0.75f) {
            const unsigned cuts = s_cut;
            kept.points = kept.fills = 0;
            s_left = NAV_BYTES;
            s_fill_bytes = NAV_FILL_BYTES;
            scan_navmesh(at);
            s_fill_bytes = FILL_BYTES;
            cost = NAV_BYTES - s_left;
            if (s_cut == cuts) break;
            s_cut = cuts;
        }
    }
    s_view = out;
    s_left = left;
    if (cost > s_left) {
        s_cut++;
        return;
    }
    s_left -= cost;
    out->points = kept.points;
    memcpy(out->point, kept.point, kept.points * sizeof(vec));
    memcpy(out->first, kept.first, kept.points);
    view_t* const fill = out + (VIEW_NAVMESH_FILL - VIEW_NAVMESH);
    fill->fills = s_show_filled ? kept.fills : 0;
    memcpy(fill->fill, kept.fill, fill->fills * sizeof(fill_t));
}

/* An area's rotation, in radians, as the game applies it: around z, then x, then y, with z's angle for x too. */
static vec turned(vec p, vec turn)
{
    const float x = turn.z, y = turn.y, z = turn.z;
    p = (vec){p.x * cosf(z) - p.y * sinf(z), p.x * sinf(z) + p.y * cosf(z), p.z};
    p = (vec){p.x, p.y * cosf(x) - p.z * sinf(x), p.y * sinf(x) + p.z * cosf(x)};
    return (vec){p.x * cosf(y) + p.z * sinf(y), p.y, p.z * cosf(y) - p.x * sinf(y)};
}

static void add_area(uint32_t entry, vec player)
{
    if (!readable(entry, 0x38)) return;
    const uint32_t shape = rd(entry + 0xC), sizes = rd(entry + 0x30);
    static const uint32_t size_count[6] = {0, 1, 1, 2, 2, 3};
    if (shape < 1 || shape > 5 || !readable(sizes, size_count[shape] * 4)) return;
    const vec at = rdv(entry + 0x10), turn = rdv(entry + 0x1C);
    float size[3] = {0, 0, 0}, reach = 0;
    for (uint32_t i = 0; i < size_count[shape]; i++) {
        size[i] = rdf(sizes + i * 4);
        if (!(size[i] > 0.0f && size[i] < 5000.0f)) return;
        reach += size[i];
    }
    const vec away = sub(at, player);
    if (!sound_vec(at) || !sound_vec(turn) || dot(away, away) > (AREAS_NEAR + reach) * (AREAS_NEAR + reach)) return;

    if (shape == 2) {
        add_sphere(at, size[0]);
    } else if (shape == 1 || shape == 3) {
        const vec u = turned((vec){size[0], 0, 0}, turn), v = turned((vec){0, 0, size[0]}, turn);
        const vec up = turned((vec){0, size[1], 0}, turn);
        add_circle(at, u, v);
        if (shape == 1) return;
        add_circle(add(at, up), u, v);
        const vec side[4] = {u, v, mul(u, -1), mul(v, -1)};
        for (int i = 0; i < 4; i++) add_line(add(at, side[i]), add(add(at, side[i]), up));
    } else {
        const float x = size[0] / 2, z = size[1] / 2;
        const vec up = turned((vec){0, size[2], 0}, turn);
        vec c[4] = {{-x, 0, -z}, {x, 0, -z}, {x, 0, z}, {-x, 0, z}};
        for (int i = 0; i < 4; i++) c[i] = add(at, turned(c[i], turn));
        for (int i = 0; i < 4; i++) add_line(c[i], c[(i + 1) % 4]);
        for (int i = 0; i < 4 && shape == 5; i++) add_line(add(c[i], up), add(c[(i + 1) % 4], up));
        for (int i = 0; i < 4 && shape == 5; i++) add_line(c[i], add(c[i], up));
    }
}

static void find_areas(vec player)
{
    const uint32_t areas = follow(follow(PP_AREAS));
    if (!readable(areas, 0x1C)) return;
    const uint32_t head = rd(areas + 0x14), count = rd(areas + 0x18);
    if (!readable(head, 0x18) || !count || count > 8192) return;
    uint32_t stack[64];
    unsigned depth = 0;
    stack[depth++] = rd(head + 4);
    for (uint32_t seen = 0; depth && seen <= count * 2 + 1; seen++) {
        const uint32_t node = stack[--depth];
        if (node == head || !readable(node, 0x18) || *(const uint8_t*)s_api->guest(node + NODE_END)) continue;
        const uint32_t area = rd(node + NODE_AREA);
        if (readable(area, 8)) add_area(rd(area + 4), player);
        if (depth + 2 > sizeof stack / sizeof stack[0]) return;
        stack[depth++] = rd(node), stack[depth++] = rd(node + 8);
    }
}

static int gate_place(int32_t id, vec* p)
{
    uint32_t nodes = 0;
    const uint32_t n = list_of(follow(follow(PP_NAV_MAN) + NAV_GRAPH) + 0xC, 4, 65536, &nodes);
    if (id < 0 || (uint32_t)id >= n) return 0;
    const uint32_t place = follow(rd(nodes + (uint32_t)id * 4));
    if (!readable(place, 0x10)) return 0;
    *p = rdv(place + 4);
    return 1;
}

static void add_path(uint32_t ai)
{
    const uint32_t path = follow(follow(ai + AI_PATH) + 4);
    if (!readable(path, PATH_LEGS + 3 * LEG_SIZE)) return;
    const vec lift = {0, 0.15f, 0};
    for (uint32_t leg = path + PATH_LEGS; leg < path + PATH_LEGS + 3 * LEG_SIZE; leg += LEG_SIZE) {
        if (rd(leg + LEG_USED) != 1) continue;
        const int gates = *(const uint8_t*)s_api->guest(leg + LEG_GATES) != 0;
        uint32_t ids = 0;
        const uint32_t n = list_of(leg + LEG_IDS, 4, 1024, &ids);
        nav_t nav;
        const int have = gates || open_nav(rd(leg), &nav);
        vec was = add(rdv(leg + LEG_START), lift);
        int started = !gates;
        for (uint32_t i = 0; have && i < n; i++) {
            const int32_t id = (int32_t)rd(ids + i * 4);
            vec p[3], to;
            if (gates ? !gate_place(id, &to) : id < 0 || !nav_triangle(&nav, (uint32_t)id, p)) continue;
            to = add(gates ? to : middle(p), lift);
            if (started) add_line(was, to);
            was = to, started = 1;
        }
        if (gates) continue;
        const vec end = add(rdv(leg + LEG_END), lift);
        add_line(was, end);
        add_circle(end, (vec){0.3f, 0, 0}, (vec){0, 0, 0.3f});
    }
}

/* How well enemies see the player: 1, or less with an effect against it (the strongest counts, in percent). */
static float seen_by(uint32_t player)
{
    float cut = 0.0f;
    uint32_t at = follow(follow(player + CHR_EFFECTS) + 4);
    for (int i = 0; i < 128 && readable(at, 0x24); i++, at = rd(at + 0x20)) {
        const uint32_t state = rd(at + 0x10), row = rd(at + 0x1C);
        if (state < 2 || !readable(row, EFFECT_SIGHT_CUT + 4)) continue;
        const uint32_t kind = rd(row + 4) >> 24;
        if (kind == 7 || kind == 0x35) continue;   /* these don't hide from ordinary enemies */
        const int32_t whole = (int32_t)rd(row + EFFECT_SIGHT_CUT);
        const float value = whole > 100 ? 100.0f : (float)whole;
        if (value > cut) cut = value;
    }
    return 1.0f - cut / 100.0f;
}

/* What an enemy sees stops at walls, by the ray the game itself sends from the enemy's height to the target's. Rays take
 * time, so each enemy has its turn, and keeps what was found until the next one. */
#define PP_PHYSICS      0x01B3BFE8u   /* +0x10 -> +4: the world, 0 when there is none */
#define RAY_FILTER      0x1Fu         /* what blocks sight, as in the game's check (0x6D0CF8) */
#define RAYS_MS         1.0           /* the most for one frame */

/* Above and below the ground's sector, the shape is a grid: SIGHT_ROWS heights, but the middle one is the sector itself,
 * and SIGHT_COLUMNS from one side to the other. */
#define SIGHT_ROWS      5
#define SIGHT_COLUMNS   9
#define SIGHT_WAYS      (SECTOR_STEPS + 1 + SIGHT_ROWS * SIGHT_COLUMNS)
#define SIGHT_FILLED    4             /* the nearest enemies only: more would cover the whole picture */
#define SIGHT_FINE      12.0f         /* enemies nearer than this have a rounder shape */
#define SIGHT_DETAIL    20.0f         /* enemies further from the player only have the sector: the grid takes many rays */

typedef struct {
    uint32_t ai;
    unsigned last;                        /* the frame it was last drawn in */
    int next, known;                      /* the way to look at next, and how many have been, one after the other */
    float reach[SIGHT_WAYS];              /* the sector's steps, then the grid */
} sight_t;

static des_game_fn s_ray;
static sight_t s_sights[MAX_CHRS];
static unsigned s_sight_filled;           /* how many are filled so far in this frame */
static unsigned s_sight_frame, s_sight_count, s_sight_turns = 1;   /* the enemies drawn, and the frames for all of them */
static unsigned s_rays, s_rays_hit;       /* for the log */
static double s_rays_ms, s_rays_from;
static double s_ray_ms, s_ray_ms_of;      /* the time of the last rays and how many they were, the older the less */

static uint32_t ray_world(void)
{
    const uint32_t man = follow(PP_PHYSICS), holder = readable(man, 0x14) ? rd(man + 0x10) : 0;
    const uint32_t world = readable(holder, 8) ? rd(holder + 4) : 0;
    return s_ray && s_wire && readable(world, 0x10) ? world : 0;
}

/* How far along from a to b the first thing in the way is: 1 when there is none. On the game's thread only. */
static float ray(des_plugin_ctx* ctx, uint32_t world, vec a, vec b)
{
    const uint32_t in = s_wire + WIRE_SIZE, out = in + 0x30;
    if (!sound_vec(a) || !sound_vec(b)) return 1.0f;
    memset(s_api->guest(in), 0, RAY_SIZE);
    wrf(in, a.x), wrf(in + 4, a.y), wrf(in + 8, a.z);
    wrf(in + 0x10, b.x), wrf(in + 0x14, b.y), wrf(in + 0x18, b.z);
    wr(in + 0x24, RAY_FILTER);
    wrf(out + 0x10, 1.0f);
    wr(out + 0x14, 0xFFFFFFFFu);
    wr(out + 0x20, 0xFFFFFFFFu);
    uint64_t* const r = s_api->gpr(ctx);
    const uint64_t toc = r[2];
    r[2] = toc + RAY_TOC;
    call_game(ctx, s_ray, world, in, out);
    r[2] = toc;
    s_rays++;
    const float part = rdf(out + 0x10);
    if (!rd(out + 0x44) || !(part >= 0.0f && part <= 1.0f)) return 1.0f;
    s_rays_hit++;
    return part;
}

/* Notes the time of the rays sent since `from`, when there had been `before`. */
static void count_rays(double from, unsigned before)
{
    const double ms = now_ms() - from;
    s_rays_ms += ms, s_ray_ms += ms;
    s_ray_ms_of += s_rays - before;
}

/* Once a frame. What rays cost, in the log, twenty times, half a minute apart. */
static void report_rays(void)
{
    static double last;
    static unsigned reports;
    s_ray_ms *= 0.5, s_ray_ms_of *= 0.5;
    if (!s_rays || reports >= 20 || now_ms() - last < 30000.0) return;
    s_api->log("demons_tools_classic", "rays: %u, %u hit something, %.4f ms each; world %08X", s_rays, s_rays_hit, s_rays_ms / s_rays,
               ray_world());
    last = now_ms();
    reports++;
    s_rays = s_rays_hit = 0;
    s_rays_ms = 0.0;
}

/* What an enemy's row says about its sight, in the log, once for each of the first twenty rows. */
static void report_sight(uint32_t params)
{
    static uint32_t seen[20];
    static unsigned count;
    for (unsigned i = 0; i < count; i++)
        if (seen[i] == params) return;
    if (count == sizeof seen / sizeof seen[0]) return;
    seen[count++] = params;
    s_api->log("demons_tools_classic", "an enemy sees %g m far, %g degrees up and down, %g to each side; %g m all around",
               rdf(params + 0x20), rdf(params + 0x24), rdf(params + 0x28), rdf(params + 0x38));
}

static sight_t* sight_of(uint32_t ai)
{
    sight_t* oldest = &s_sights[0];
    for (unsigned i = 0; i < MAX_CHRS; i++) {
        sight_t* const s = &s_sights[i];
        if (s->ai == ai && s_sight_frame - s->last <= 1) {
            s->last = s_sight_frame;
            return s;
        }
        if (s_sight_frame - s->last > s_sight_frame - oldest->last) oldest = s;
    }
    *oldest = (sight_t){.ai = ai, .last = s_sight_frame};
    return oldest;
}

/* Which way a point of the grid is, `up` radians being the highest. */
static vec grid_way(vec front, float half, float up, int row, int column)
{
    const float a = up * ((float)row * 2.0f / (float)(SIGHT_ROWS - 1) - 1.0f);
    const vec way = mul(sector_way(front, half, column * SECTOR_STEPS / (SIGHT_COLUMNS - 1)), cosf(a));
    return (vec){way.x, sinf(a), way.z};
}

/* Sends an enemy's rays, as many as there is time for. `target`: the top of the player's head, whose height and distance
 * decide what a low wall hides: exact where the player stands, and a good guess further away. `head`: the same height over
 * the enemy's own feet, for the ways up and down. */
static void look_around(des_plugin_ctx* ctx, uint32_t world, sight_t* s, vec eye, vec front, float half, float up, float r,
                        vec target, vec head, int detail)
{
    const int ways = detail && up > 0.0f ? SIGHT_WAYS : SECTOR_STEPS + 1;
    if (s->next >= ways) s->next = 0;
    if (s->known > ways) s->known = ways;
    const vec flat = {target.x - eye.x, 0, target.z - eye.z};
    const float away = sqrtf(dot(flat, flat));
    const vec from = {eye.x, target.y, eye.z};
    for (int i = 0; i < ways && now_ms() - s_rays_from < RAYS_MS; i++) {
        const int grid = s->next - (SECTOR_STEPS + 1);
        if (grid >= 0) {
            const int row = grid / SIGHT_COLUMNS;
            if (row != SIGHT_ROWS / 2) {
                const vec way = grid_way(front, half, up, row, grid % SIGHT_COLUMNS);
                s->reach[s->next] = r * ray(ctx, world, eye, add(head, mul(way, r)));
            }
            if (s->known <= s->next) s->known = s->next + 1;
            s->next = (s->next + 1) % ways;
            continue;
        }
        const vec way = sector_way(front, half, s->next);
        const int two = away > 0.5f && away < r;
        float reach = two ? away * ray(ctx, world, eye, add(from, mul(way, away))) : r;
        if (!two || reach >= away) {
            const float further = r * ray(ctx, world, eye, add(from, mul(way, r)));
            reach = two && further < away ? away : further;
        }
        s->reach[s->next] = reach;
        if (s->known <= s->next) s->known = s->next + 1;
        s->next = (s->next + 1) % ways;
    }
}

static float between(float a, float b, float part) { return a * (1.0f - part) + b * part; }

/* How far the grid goes at one of its points; the middle row is the sector's. */
static float grid_reach(const float* reach, int row, int column)
{
    return reach[row == SIGHT_ROWS / 2 ? column * SECTOR_STEPS / (SIGHT_COLUMNS - 1)
                                       : SECTOR_STEPS + 1 + row * SIGHT_COLUMNS + column];
}

/* The part of an enemy's sight above and below the ground: where the player's feet could be. Its round side is filled, and
 * its flat ones, with lines on the edges and in between. The points between the grid's are for a round shape: `fine` times
 * as many, by the reach of the ones around them. The fill goes two views further, to the ROUND one. */
static void add_sight_grid(vec at, vec front, float half, float up, float r, const float* reach, int fine, int filled)
{
    enum { FINE = 3, MOST_ROWS = (SIGHT_ROWS - 1) * FINE + 1, MOST_COLUMNS = (SIGHT_COLUMNS - 1) * 2 + 1 };
    vec p[MOST_COLUMNS][MOST_ROWS];
    const int by_row = fine ? FINE : 2, by_column = fine ? 2 : 1;
    const int rows = (SIGHT_ROWS - 1) * by_row, columns = (SIGHT_COLUMNS - 1) * by_column;
    at.y += FLOOR_LIFT;
    for (int k = 0; k <= columns; k++) {
        const vec way = sector_way(front, half, k * SECTOR_STEPS / columns);
        const int column = k < columns ? k / by_column : SIGHT_COLUMNS - 2;
        const float across = (float)(k - column * by_column) / (float)by_column;
        for (int i = 0; i <= rows; i++) {
            const int row = i < rows ? i / by_row : SIGHT_ROWS - 2;
            const float along = (float)(i - row * by_row) / (float)by_row;
            float far_to = r;
            if (reach && i * 2 == rows) far_to = reach[k * SECTOR_STEPS / columns];
            else if (reach)
                far_to = between(between(grid_reach(reach, row, column), grid_reach(reach, row, column + 1), across),
                                 between(grid_reach(reach, row + 1, column), grid_reach(reach, row + 1, column + 1), across),
                                 along);
            const float a = up * ((float)i * 2.0f / (float)rows - 1.0f);
            p[k][i] = add(at, mul((vec){way.x * cosf(a), sinf(a), way.z * cosf(a)}, far_to));
        }
    }
    const int whole = half > PI - 0.01f, pole = up > PI / 2.0f - 0.02f;   /* no flat sides; no edge around the top */

    for (int k = 0; k <= columns; k += columns / 4) {
        const int edge = !whole && (k == 0 || k == columns);
        if (edge) add_line(at, p[k][0]);
        for (int i = 1; i <= rows; i++) add_line(p[k][i - 1], p[k][i]);
        if (edge) add_line(p[k][rows], at);
    }
    for (int i = 0; i <= rows && !pole; i += rows)
        for (int k = 1; k <= columns; k++) add_line(p[k - 1][i], p[k][i]);

    if (!filled) return;
    s_view += VIEW_SIGHT_ROUND - VIEW_SIGHT;
    for (int k = 1; k <= columns; k++)
        for (int i = 1; i <= rows; i++) {
            if (i > 1 || !pole) add_fill(p[k - 1][i - 1], p[k][i - 1], p[k][i]);
            if (i < rows || !pole) add_fill(p[k - 1][i - 1], p[k][i], p[k - 1][i]);
        }
    s_fill_bytes = SECTOR_FILL_BYTES;
    for (int k = 0; k <= columns && !whole; k += columns)
        for (int i = 1; i <= rows; i++) add_fill(at, p[k][i - 1], p[k][i]);
    s_fill_bytes = FILL_BYTES;
    s_view -= VIEW_SIGHT_ROUND - VIEW_SIGHT;
}

/* Where the enemy would see the player, as the game checks it (0x6D0DE8): feet to feet, within an angle to each side and
 * another up and down, as far as a ball around its feet or the first wall, and all around, even through walls, when very
 * near. The game's own leftover drawing is only five lines from the feet, half of them under the floor. */
static void add_sight(des_plugin_ctx* ctx, uint32_t ai, uint32_t movement, uint32_t body, uint32_t player, float scale)
{
    const uint32_t params = rd(ai + AI_PARAMS);
    if (!readable(params, 0x3C) || !readable(movement, 0x7C)) return;
    report_sight(params);
    const float side = rdf(params + 0x28) * PI / 180.0f, up = rdf(params + 0x24) * PI / 180.0f;
    const float sees = rdf(params + 0x20) * scale, touch = rdf(params + 0x38);
    const float radii = rdf(body + BODY_RADIUS) + rdf(player + BODY_RADIUS);
    const vec at = rdv(body + BODY_POSITION);
    const vec apart = sub(rdv(player + BODY_POSITION), at);
    const int detail = (s_wanted & IN_3D) && dot(apart, apart) < SIGHT_DETAIL * SIGHT_DETAIL;
    vec front = {-rdf(movement + 0x58), 0, -rdf(movement + 0x78)};
    const float length = sqrtf(dot(front, front));
    if (!(radii >= 0.0f && radii < 100.0f) || !(length > 0.01f)) return;
    front = mul(front, 1.0f / length);
    if (sees > 0.0f && sees < 1000.0f && side > 0.0f && side < 7.0f) {
        const float r = sees + radii;
        const uint32_t world = ray_world();
        sight_t* const s = world ? sight_of(ai) : 0;
        const vec eye = add(at, (vec){0, rdf(body + BODY_HEIGHT), 0});
        const vec tall = {0, rdf(player + BODY_HEIGHT), 0}, target = add(rdv(player + BODY_POSITION), tall);
        const float height = up > 0.0f ? up < PI / 2.0f ? up : PI / 2.0f : 0.0f;   /* 0 too when it isn't a number */
        if (s && s_sight_count++ % s_sight_turns == s_sight_frame % s_sight_turns) {
            const double from = now_ms();
            const unsigned before = s_rays;
            look_around(ctx, world, s, eye, front, side, height, r, target, add(at, tall), detail);
            count_rays(from, before);
        }
        for (int i = 0; s && i < SIGHT_WAYS; i++)
            if (s->reach[i] > r) s->reach[i] = r;
        if (!s || s->known > SECTOR_STEPS) add_sector(at, front, side, r, s ? s->reach : 0);
        if (detail && height > 0.0f && (!s || s->known == SIGHT_WAYS))
            add_sight_grid(at, front, side, height, r, s ? s->reach : 0, dot(apart, apart) < SIGHT_FINE * SIGHT_FINE,
                           s_sight_filled++ < SIGHT_FILLED);
    }
    if (touch > 0.0f && touch < 1000.0f) {
        const float r = touch + radii;
        const vec middle = add(at, (vec){0, FLOOR_LIFT, 0});
        if (detail) add_sphere(middle, r);
        else add_circle(middle, (vec){r, 0, 0}, (vec){0, 0, r});
    }
}

static void find_enemies(des_plugin_ctx* ctx, vec player, int sight)
{
    const uint32_t you = rd(rd(PP_CHR_MAN) + CM_PLAYER);   /* checked by draw_views */
    const float scale = sight ? seen_by(you) : 1.0f;
    if (sight) {
        /* Two enemies a frame, or one when the rays turn out slow. */
        const unsigned each = s_ray_ms_of > 0.0 && s_ray_ms / s_ray_ms_of * (SECTOR_STEPS + 1 + SIGHT_WAYS) > RAYS_MS / 2 ? 1 : 2;
        s_sight_turns = s_sight_count > each ? (s_sight_count + each - 1) / each : 1;
        s_sight_count = s_sight_filled = 0;
        s_sight_frame++;
        s_rays_from = now_ms();
    }
    uint32_t ais = 0;
    const uint32_t n = list_of(follow(PP_AI_MAN) + AI_LIST, 4, MAX_CHRS, &ais);
    /* Nearest first: the furthest are the ones to leave out when there are too many. */
    static struct { uint32_t ai, chr, body; float away; } found[MAX_CHRS];
    unsigned count = 0;
    for (uint32_t i = 0; i < n; i++) {
        const uint32_t ai = rd(ais + i * 4);
        if (!readable(ai, 0x40)) continue;
        const uint32_t chr = rd(ai + AI_CHR), body = body_of(chr);
        if (!readable(body, BODY_SIZE) || !readable(chr + CHR_HP, 4) || (int32_t)rd(chr + CHR_HP) <= 0) continue;
        const vec to = sub(rdv(body + BODY_POSITION), player);
        const float away = dot(to, to);
        if (!(away < ENEMIES_NEAR * ENEMIES_NEAR)) continue;
        unsigned k = count++;
        for (; k > 0 && found[k - 1].away > away; k--) found[k] = found[k - 1];
        found[k].ai = ai, found[k].chr = chr, found[k].body = body, found[k].away = away;
    }
    for (unsigned i = 0; i < count; i++) {
        if (sight) add_sight(ctx, found[i].ai, rd(found[i].chr + CHR_PHYSICS), found[i].body, body_of(you), scale);
        else add_path(found[i].ai);
    }
}

/* The surface of a ball, for the ROUND view. */
static void fill_ball(vec at, float r)
{
    enum { SIDES = 16, RINGS = 8 };
    vec p[SIDES + 1][RINGS + 1];
    for (int k = 0; k <= SIDES; k++)
        for (int i = 0; i <= RINGS; i++) {
            const float a = (float)(k % SIDES) * 2.0f * PI / (float)SIDES, up = PI * ((float)i / (float)RINGS - 0.5f);
            const float flat = i == 0 || i == RINGS ? 0.0f : r * cosf(up);
            p[k][i] = add(at, (vec){flat * cosf(a), r * sinf(up), flat * sinf(a)});
        }
    for (int k = 1; k <= SIDES; k++)
        for (int i = 1; i <= RINGS; i++) {
            if (i > 1) add_fill(p[k - 1][i - 1], p[k][i - 1], p[k][i]);
            if (i < RINGS) add_fill(p[k - 1][i - 1], p[k][i], p[k - 1][i]);
        }
}

/* A sound reaches a ball around it, even through walls. The disc at its own height is filled too. */
#define SOUND_BALLS     4

static void find_sounds(void)
{
    const uint32_t man = follow(PP_AI_MAN);
    struct { vec at; float r; } ball[SOUND_BALLS];
    unsigned balls = 0;
    for (uint32_t k = 0; k < 3; k++) {
        uint32_t sounds = 0;
        const uint32_t n = list_of(man + AI_SOUNDS + k * 0x30 + 4, SOUND_SIZE, 256, &sounds);
        for (uint32_t i = n; i-- > 0;) {   /* the newest first */
            const float r = rdf(sounds + i * SOUND_SIZE + 0x14);
            if (!(r > 0.0f && r < 1000.0f)) continue;
            const vec at = rdv(sounds + i * SOUND_SIZE);
            /* Steps make many sounds in nearly the same place: one ball for them, and only a circle for the others. */
            int covered = balls == SOUND_BALLS;
            for (unsigned b = 0; b < balls && !covered; b++) {
                const vec to = sub(at, ball[b].at);
                covered = sqrtf(dot(to, to)) + r < ball[b].r * 1.3f;
            }
            if (covered) {
                add_circle(add(at, (vec){0, FLOOR_LIFT, 0}), (vec){r, 0, 0}, (vec){0, 0, r});
                continue;
            }
            ball[balls].at = at, ball[balls++].r = r;
            add_sector(at, (vec){1, 0, 0}, PI, r, 0);
            if (!(s_wanted & IN_3D)) continue;
            add_circle(at, (vec){r, 0, 0}, (vec){0, r, 0});
            add_circle(at, (vec){0, 0, r}, (vec){0, r, 0});
            s_view += VIEW_SOUND_ROUND - VIEW_SOUND;
            fill_ball(at, r);
            s_view -= VIEW_SOUND_ROUND - VIEW_SOUND;
        }
    }
}

/* A capsule: its outline goes to `lines`, its surface to `fills`, each unless it is 0. The surface's triangles all go
 * round the same way, seen from outside. `sides`: 12, 8 or 6 around it; `ribs`: how many of them have a line from pole
 * to pole; `rings`: lines around its round ends too, not only where they start. */
static void add_capsule(view_t* lines, view_t* fills, vec a, vec b, float r, int sides, int ribs, int rings)
{
    static float turn_cos[24], turn_sin[24];
    if (!turn_cos[0])
        for (int k = 0; k < 24; k++) turn_cos[k] = cosf((float)k * PI / 12.0f), turn_sin[k] = sinf((float)k * PI / 12.0f);
    view_t* const was_view = s_view;
    vec axis = sub(b, a);
    const float length = sqrtf(dot(axis, axis));
    axis = length > 1e-4f ? mul(axis, 1.0f / length) : (vec){0, 1, 0};
    vec u = cross(axis, fabsf(axis.y) < 0.9f ? (vec){0, 1, 0} : (vec){1, 0, 0});
    u = mul(u, r / sqrtf(dot(u, u)));
    const vec w = cross(axis, u);
    vec turn[12], ring[8][13];
    for (int k = 0; k < sides; k++)
        turn[k] = add(mul(u, turn_cos[k * 24 / sides]), mul(w, turn_sin[k * 24 / sides]));
    const int half = sides == 12 ? 4 : 3, all = half * 2;   /* rings from a's pole to b's */
    for (int i = 0; i < all; i++) {
        const int up = (half - 1 - (i < half ? i : all - 1 - i)) * 6 / (half - 1);   /* 0: the widest, 6: a pole */
        const vec at = add(i < half ? a : b, mul(axis, i < half ? -r * turn_sin[up] : r * turn_sin[up]));
        for (int k = 0; k < sides; k++) ring[i][k] = up == 6 ? at : add(at, mul(turn[k], turn_cos[up]));
        ring[i][sides] = ring[i][0];
    }
    if (lines) {
        s_view = lines;
        for (int i = 1; i < all - 1; i++) {
            if (!rings && i != half - 1 && i != half) continue;
            if (i == half && length <= 1e-4f) continue;
            for (int k = 0; k < sides; k++) add_line(ring[i][k], ring[i][k + 1]);
        }
        for (int k = 0; k < sides; k += sides / ribs)
            for (int i = 1; i < all; i++) add_line(ring[i - 1][k], ring[i][k]);
    }
    if (fills) {
        s_view = fills;
        for (int i = 1; i < all; i++)
            for (int k = 0; k < sides; k++) {
                if (i > 1) add_fill(ring[i - 1][k], ring[i - 1][k + 1], ring[i][k + 1]);
                if (i < all - 1) add_fill(ring[i - 1][k], ring[i][k + 1], ring[i][k]);
            }
    }
    s_view = was_view;
}

/* What attacks are tested against: the parts of the body, each a capsule or a ball that moves with it. */
static void add_hurtboxes(uint32_t chr, float away)
{
    const uint32_t physics = rd(chr + CHR_PHYSICS);
    const uint32_t set = follow(follow(physics + CHR_PARTS) + 0x1C);
    if (!readable(set, 0x10)) return;
    const uint32_t parts = rd(set + 8), count = rd(set + 0xC);
    if (!count || count > MAX_PARTS || !readable(parts, count * 4)) return;
    for (uint32_t i = 0; i < count; i++) {
        const uint32_t part = rd(parts + i * 4);
        if (!readable(part, PART_BODY_SIZE)) continue;
        const uint32_t layer = rd(part + PART_LAYER) & 0x3F, shape = rd(part + PART_SHAPE);
        if ((layer != 8 && layer != 11) || !readable(shape, 0x40)) continue;
        const uint32_t kind = rd(shape + SHAPE_KIND), m = part + PART_MATRIX;
        const float r = rdf(shape + 0x10);
        if (kind != 6 && kind != 2) {
            s_other_parts++;
            s_other_kind = kind;
            continue;
        }
        if (!(r > 0.0f && r < 50.0f)) continue;
        const vec x = rdv(m), y = rdv(m + 0x10), z = rdv(m + 0x20), at = rdv(m + 0x30);
        vec end[2] = {at, at};
        for (uint32_t k = 0; k < 2 && kind == 6; k++) {
            const vec o = rdv(shape + 0x20 + k * 0x10);
            end[k] = add(add(mul(x, o.x), mul(y, o.y)), add(mul(z, o.z), at));
        }
        if (!sound_vec(end[0]) || !sound_vec(end[1])) continue;
        add_capsule(s_view, s_show_filled ? s_view + 1 : 0, end[0], end[1], r, away < 10.0f ? 8 : 6, away < 4.0f ? 4 : 2, 0);
        s_parts++;
    }
}

/* A character's own capsule, from its feet to its height. */
static void add_body(uint32_t body, float away)
{
    const float r = rdf(body + BODY_RADIUS), height = rdf(body + BODY_HEIGHT);
    if (!sane(r) || !sane(height)) return;
    const vec feet = rdv(body + BODY_POSITION);
    const float high = height - r;
    view_t* const lines = s_show_filled ? 0 : s_view;
    view_t* const fills = s_show_filled ? s_view + 1 : 0;
    add_capsule(lines, fills, add(feet, (vec){0, r, 0}), add(feet, (vec){0, high > r ? high : r, 0}), r,
                away < 20.0f ? 12 : 6, away < 10.0f ? 6 : away < 20.0f ? 4 : 2, away < 10.0f);
    s_bodies++;
}

/* The characters around the player, nearest first: the player's own is the first. Once a frame. */
typedef struct { uint32_t chr, body; float away; } near_t;
static near_t s_near[MAX_CHRS + 1];
static unsigned s_near_count;

static void find_near(uint32_t body)
{
    const uint32_t man = rd(PP_CHR_MAN), player = rd(man + CM_PLAYER);   /* checked by player_body */
    const vec at = rdv(body + BODY_POSITION);
    s_player = body;
    s_near[0] = (near_t){player, body, 0.0f};
    s_near_count = 1;
    const uint32_t array = rd(man + CM_ARRAY), count = rd(man + CM_COUNT);
    if (!count || count > MAX_CHRS || !readable(array, count * 4)) return;
    for (uint32_t i = 0; i < count; i++) {
        const uint32_t chr = rd(array + i * 4), other = chr == player ? 0 : body_of(chr);
        if (!readable(other, BODY_SIZE)) continue;
        const vec to = sub(rdv(other + BODY_POSITION), at);
        const float away = sqrtf(dot(to, to));
        if (!(away < ENEMIES_NEAR)) continue;
        unsigned k = s_near_count++;
        for (; k > 1 && s_near[k - 1].away > away; k--) s_near[k] = s_near[k - 1];
        s_near[k] = (near_t){chr, other, away};
    }
}

static void find_characters(int view)
{
    for (unsigned i = 0; i < s_near_count; i++) {
        const near_t* const c = &s_near[i];
        if (view == VIEW_BODY) add_body(c->body, c->away);
        else if (c->away < HURT_NEAR && (!i || (readable(c->chr + CHR_HP, 4) && (int32_t)rd(c->chr + CHR_HP) > 0)))
            add_hurtboxes(c->chr, c->away);
    }
}

/* Lines that show through walls but not through characters. The depth alone can't tell the two apart, and Soulbrandt has
 * no stencil to mark one of them in. So the renderer's thread looks at which lines pass behind a character, or inside it:
 * those are drawn with the depth, for its body to hide them, and the others without. A character that is itself behind a
 * wall hides nothing: a ray from the camera tells, for its legs, trunk and head apart. */
#define HIDERS          32
#define BANDS           3
#define HIDERS_MS       0.5           /* the most for the rays of one frame */

typedef struct {
    vec feet;
    float r, height;                      /* wide enough for its arms */
    uint8_t seen[BANDS];
} hider_t;

static struct { unsigned count; hider_t at[HIDERS]; } s_hiders[FRAMES];
static struct { uint32_t chr; uint8_t seen[BANDS]; } s_hider_seen[HIDERS];   /* what the rays found last */
static volatile unsigned s_hiders_ready;   /* the last frame of s_hiders that is whole */
static volatile int s_eye_known;
static vec s_eye;                         /* the camera's place, from the renderer's thread */

static void find_hiders(des_plugin_ctx* ctx)
{
    static unsigned turn;
    if (!s_bodies_hide) return;
    const uint32_t world = s_eye_known ? ray_world() : 0;
    const vec eye = s_eye;
    const double from = now_ms();
    const unsigned before = s_rays;
    const unsigned count = s_near_count < HIDERS ? s_near_count : HIDERS;
    unsigned n = 0;
    turn++;
    for (unsigned i = 0; i < count; i++) {
        const float radius = rdf(s_near[i].body + BODY_RADIUS), height = rdf(s_near[i].body + BODY_HEIGHT);
        if (!sane(radius) || !sane(height)) continue;
        hider_t* const h = &s_hiders[s_frame].at[n++];
        h->feet = rdv(s_near[i].body + BODY_POSITION);
        h->r = radius * 1.6f + 0.1f;
        h->height = height * 1.1f + 0.1f;

        /* The slot depends on the place in the list, which changes little; a new character is seen until its turn. */
        const int same_one = s_hider_seen[i].chr == s_near[i].chr;
        if (!same_one) s_hider_seen[i].chr = s_near[i].chr, memset(s_hider_seen[i].seen, 1, BANDS);
        if (world && (!same_one || (turn + i) % 8 == 0) && now_ms() - from < HIDERS_MS) {
            for (int band = 0; band < BANDS; band++) {
                const vec to = add(h->feet, (vec){0, height * ((float)band + 0.5f) / (float)BANDS, 0});
                const vec way = sub(to, eye);
                const float away = sqrtf(dot(way, way)), stop = radius + 0.15f;   /* before its own body */
                s_hider_seen[i].seen[band] =
                    !(away > stop + 0.1f) || ray(ctx, world, eye, add(eye, mul(way, 1.0f - stop / away))) >= 1.0f;
            }
        }
        memcpy(h->seen, s_hider_seen[i].seen, BANDS);
    }
    count_rays(from, before);
    s_hiders[s_frame].count = n;
    s_hiders_ready = s_frame;
}

/* Which character the way from the eye to p goes through, from 1 on: an upright cylinder around each. The furthest, when
 * there are several; 0 when there is none. */
static int behind_body(const hider_t* h, unsigned count, vec eye, vec p)
{
    const hider_t* const all = h;
    int found = 0;
    float furthest = -1.0f;
    const float dx = p.x - eye.x, dz = p.z - eye.z, a = dx * dx + dz * dz;
    for (; count; count--, h++) {
        const float cx = h->feet.x - eye.x, cz = h->feet.z - eye.z, side = dx * cz - dz * cx, r2 = h->r * h->r;
        if (side * side > r2 * a) continue;   /* it passes beside this one */
        float in = 0.0f, out = 1.0f;
        if (cx * cx + cz * cz < r2 && eye.y > h->feet.y && eye.y < h->feet.y + h->height) continue;   /* the camera is in it */
        if (a > 1e-6f) {
            const float middle = (dx * cx + dz * cz) / a, half = sqrtf(r2 / a - side * side / (a * a));
            if (middle - half > in) in = middle - half;
            if (middle + half < out) out = middle + half;
        } else if (cx * cx + cz * cz > r2) {
            continue;
        }
        if (in > out) continue;
        /* The heights at which it is inside the cylinder, over the feet. */
        const float rise = p.y - eye.y, base = eye.y - h->feet.y;
        float low = base + rise * in, high = base + rise * out;
        if (low > high) { const float swap = low; low = high, high = swap; }
        if (low < -0.2f) low = -0.2f;
        if (high > h->height) high = h->height;
        if (low > high) continue;
        const int band = (int)((low + high) * 0.5f / h->height * (float)BANDS);
        if (h->seen[band < 0 ? 0 : band >= BANDS ? BANDS - 1 : band] && cx * cx + cz * cz > furthest)
            furthest = cx * cx + cz * cz, found = (int)(h - all) + 1;
    }
    return found;
}

/* The player's body, when it can be read; else 0. */
static uint32_t player_body(void)
{
    const uint32_t man = follow(PP_CHR_MAN);
    const uint32_t body = readable(man, CM_PLAYER + 4) ? body_of(rd(man + CM_PLAYER)) : 0;
    return readable(body, BODY_SIZE) ? body : 0;
}

static float carrier_alpha(unsigned frame, unsigned view)
{
    return s_view_alpha[view] + (float)(frame * VIEWS + view) * ALPHA_STEP;
}

/* The view a shape carries, by its alpha; 0 for the hitboxes. */
static const view_t* carried(float alpha)
{
    for (unsigned f = 0; f < FRAMES; f++)
        for (unsigned v = 0; v < VIEWS; v++)
            if (fabsf(alpha - carrier_alpha(f, v)) < ALPHA_STEP / 4) return &s_views[f][v];
    return 0;
}

/* Has the game draw a capsule that stands for a view. 0 when there is no room left. */
static int draw_carrier(des_plugin_ctx* ctx, uint32_t layer, uint32_t buffer, uint32_t body, unsigned v)
{
    const view_t* const view = &s_views[s_frame][v];
    if (view->points > s_most_lines[v]) s_most_lines[v] = view->points;
    if (!view->points && !view->fills) return 1;
    const uint32_t next = rd(buffer + 8);
    const unsigned bodies = s_bodies;
    ask_state(layer);
    const int drawn = draw_body(ctx, buffer, body);
    set_look(buffer, next, 1, carrier_alpha(s_frame, v), s_view_rgb[v]);
    s_bodies = bodies;
    return drawn;
}

/* The start of a frame. Returns the player's body, or 0 when the views can't be drawn. */
static uint32_t begin_views(des_plugin_ctx* ctx, uint32_t layer, uint32_t buffer)
{
    s_frame = (s_frame + 1) % FRAMES;
    for (unsigned v = 0; v < VIEWS; v++) s_views[s_frame][v].points = s_views[s_frame][v].fills = 0;
    s_left = FRAME_BYTES;
    s_near_count = 0;
    const uint32_t body = player_body();
    if (!body) return 0;
    if (!s_wire) {   /* the block for the triangles comes with the first shape drawn: here an invisible one */
        const uint32_t next = rd(buffer + 8);
        if (s_heap) return 0;
        const unsigned bodies = s_bodies;
        ask_state(layer);
        draw_body(ctx, buffer, body);
        set_look(buffer, next, 0, 0.0f, s_view_rgb[0]);
        s_bodies = bodies;
        return 0;
    }
    find_near(body);
    find_hiders(ctx);
    return body;
}

#include "collision.h"

static void draw_views(des_plugin_ctx* ctx, uint32_t layer, uint32_t buffer, uint32_t body)
{
    const vec at = rdv(body + BODY_POSITION);
    view_t* const views = s_views[s_frame];

    /* The ones with the least to draw first, so that they are never the ones left out. */
    s_view = &views[VIEW_SOUND];
    if (s_wanted & SHOW_SOUND) find_sounds();
    s_view = &views[VIEW_SIGHT];
    if (s_wanted & SHOW_SIGHT) find_enemies(ctx, at, 1);
    s_view = &views[VIEW_PATHS];
    if (s_wanted & SHOW_PATHS) find_enemies(ctx, at, 0);
    s_view = &views[VIEW_AREAS];
    if (s_wanted & SHOW_AREAS) find_areas(at);
    s_view = &views[VIEW_NAVMESH];
    if (s_wanted & SHOW_NAVMESH) find_navmesh(at);
    s_view = &views[VIEW_BODY];
    if (s_show_characters) find_characters(VIEW_BODY);
    s_view = &views[VIEW_HURT];
    if (s_wanted & SHOW_HURTBOXES) find_characters(VIEW_HURT);
    s_view = &views[VIEW_SOLID];   /* takes what is left, and comes closer when that isn't much */
    if (s_wanted & SHOW_SOLID) find_solid(ray_world(), at);

    for (unsigned v = 0; v < VIEWS; v++)
        if (!draw_carrier(ctx, layer, buffer, body, v)) break;
}

/* On the renderer's thread: triangles in a view's place, in the carrier's own space. */
typedef struct {
    des_plugin_ctx* ctx;
    uint32_t view;
    uint8_t like[VERTEX_SIZE];
    vec at, yz, zx, xy;
    float det;
    uint32_t v, n;
    vec at_vertex[WIRE_VERTICES];         /* where each vertex is, to share the ones that fills have in common */
} batch_t;

static void send_batch(batch_t* b)
{
    if (b->n) draw_strips(b->ctx, b->view, b->v, b->n);
    b->v = b->n = 0;
}

static void batch_vertex(batch_t* b, vec p)
{
    uint8_t* const to = (uint8_t*)s_api->guest(s_wire) + b->v * VERTEX_SIZE;
    b->at_vertex[b->v++] = p;
    p = sub(p, b->at);
    memcpy(to, b->like, VERTEX_SIZE);
    putf(to, dot(b->yz, p) / b->det);
    putf(to + 4, dot(b->zx, p) / b->det);
    putf(to + 8, dot(b->xy, p) / b->det);
}

/* A vertex of a fill: one of the last ones, when it is in the same place. */
static uint32_t shared_vertex(batch_t* b, vec p)
{
    for (uint32_t i = b->v; i > 0 && i + 28 > b->v; i--)
        if (same(b->at_vertex[i - 1], p)) return i - 1;
    batch_vertex(b, p);
    return b->v - 1;
}

/* Both ways round: only one of them faces the camera. */
static void batch_triangle(batch_t* b, uint32_t i, uint32_t j, uint32_t k)
{
    uint8_t* const to = (uint8_t*)s_api->guest(s_wire) + WIRE_VERTICES * VERTEX_SIZE;
    const uint32_t index[6] = {i, j, k, i, k, j};
    for (int q = 0; q < 6; q++) put16(to + b->n++ * 2, index[q]);
}

/* Lines, as points that are joined where `first` is 0. */
#define SPLIT_POINTS    (VIEW_POINTS + VIEW_POINTS / 4)
#define SPLIT_STEP      0.4f          /* narrower than any character */

typedef struct {
    unsigned points;
    vec point[SPLIT_POINTS];
    uint8_t first[SPLIT_POINTS];
    uint8_t behind[SPLIT_POINTS];         /* the character that the piece ending here passes behind, or 0 */
} split_t;

static void split_point(split_t* to, vec p, int first, int behind)
{
    if (to->points == SPLIT_POINTS) return;
    to->point[to->points] = p, to->first[to->points] = (uint8_t)first, to->behind[to->points] = (uint8_t)behind;
    to->points++;
}

/* Cuts the lines where they go behind a character or come out. */
static void split_lines(split_t* to, const vec* point, const uint8_t* first, unsigned points, unsigned frame, vec eye)
{
    const hider_t* const h = s_hiders[frame].at;
    const unsigned count = s_hiders[frame].count < HIDERS ? s_hiders[frame].count : HIDERS;
    int was = 0;
    to->points = 0;
    for (unsigned i = 0; i < points; i++) {
        if (first[i] || !i) {
            was = behind_body(h, count, eye, point[i]);
            split_point(to, point[i], 1, 0);
            continue;
        }
        const vec a = point[i - 1], step = sub(point[i], a);
        const float length = sqrtf(dot(step, step));
        const int pieces = length > SPLIT_STEP * 32.0f ? 32 : length > SPLIT_STEP ? (int)(length / SPLIT_STEP) + 1 : 1;
        for (int k = 1; k <= pieces; k++) {
            const int now = behind_body(h, count, eye, add(a, mul(step, (float)k / (float)pieces)));
            if (now == was) continue;
            float low = (float)(k - 1) / (float)pieces, high = (float)k / (float)pieces;
            for (int t = 0; t < 5; t++) {
                const float middle = (low + high) * 0.5f;
                if (behind_body(h, count, eye, add(a, mul(step, middle))) == was) low = middle;
                else high = middle;
            }
            split_point(to, add(a, mul(step, high)), 0, was);
            was = now;
        }
        split_point(to, point[i], 0, was);
    }
}

/* Where to draw a point that a character is in front of: on the same place of the screen, but right behind that character,
 * so that its body hides it and a wall further back doesn't. */
static vec bring_near(const hider_t* h, vec eye, vec p)
{
    const vec way = sub(p, eye), to = sub(h->feet, eye);
    const float flat = sqrtf(way.x * way.x + way.z * way.z), stop = sqrtf(to.x * to.x + to.z * to.z) + h->r;
    return flat > stop ? add(eye, mul(way, stop / flat)) : p;
}

/* Each line's points become two vertices, one on each side of it. `behind`: only the pieces with `want` there, or all of
 * them when there is no list. `body`: the character these pieces are behind, or 0. */
static void batch_lines(batch_t* b, const vec* p, const uint8_t* first, const uint8_t* behind, int want, unsigned points,
                        const hider_t* body, vec eye, float half)
{
    int drawing = 0;   /* the last pair of vertices is the point before this one */
    vec last[2] = {{0, 0, 0}, {0, 0, 0}};
    for (unsigned i = 0, start = 0, end = 0; i < points; i++) {
        if (i == end) {
            start = i;
            for (end = i + 1; end < points && !first[end];) end++;
        }
        const int here = i > start && (!behind || behind[i] == want);
        const int next = i + 1 < end && (!behind || behind[i + 1] == want);
        if (!here && !next) {
            drawing = 0;
            continue;
        }
        const int closed = end - start > 2 && same(p[start], p[end - 1]);
        const vec before = i > start ? p[i - 1] : closed ? p[end - 2] : p[i];
        const vec after = i + 1 < end ? p[i + 1] : closed ? p[start + 1] : p[i];
        const vec to_eye = sub(eye, p[i]);
        vec side = cross(sub(after, before), to_eye);
        const float length = sqrtf(dot(side, side));
        side = mul(side, length > 1e-9f ? half * sqrtf(dot(to_eye, to_eye)) / length : 0.0f);
        if (b->v + 4 > WIRE_VERTICES || b->n + 12 > WIRE_INDICES) {
            send_batch(b);
            if (drawing) batch_vertex(b, last[0]), batch_vertex(b, last[1]);
        }
        last[0] = sub(p[i], side), last[1] = add(p[i], side);
        if (body) last[0] = bring_near(body, eye, last[0]), last[1] = bring_near(body, eye, last[1]);
        batch_vertex(b, last[0]);
        batch_vertex(b, last[1]);
        if (here && drawing) {
            const uint32_t v = b->v - 4;
            batch_triangle(b, v, v + 1, v + 2);
            batch_triangle(b, v + 2, v + 1, v + 3);
        }
        drawing = 1;
    }
}

/* `hide`: characters hide what is behind them. */
static void draw_points(batch_t* b, const vec* p, const uint8_t* first, unsigned points, unsigned frame, int hide, vec eye,
                        float half)
{
    static split_t split;   /* only the renderer's thread comes here */
    if (!hide) {
        batch_lines(b, p, first, 0, 0, points, 0, eye, half);
        send_batch(b);
        return;
    }
    s_eye = eye, s_eye_known = 1;
    split_lines(&split, p, first, points, frame, eye);
    uint8_t used[HIDERS + 1] = {0};
    for (unsigned i = 0; i < split.points; i++) used[split.behind[i]] = 1;
    set_depth(b->ctx, 0);
    batch_lines(b, split.point, split.first, split.behind, 0, split.points, 0, eye, half);
    send_batch(b);
    set_depth(b->ctx, 1);
    for (int i = 1; i <= HIDERS; i++)
        if (used[i])
            batch_lines(b, split.point, split.first, split.behind, i, split.points, &s_hiders[frame].at[i - 1], eye, half);
    send_batch(b);
}

/* Gets a batch ready for the mesh being drawn, and tells where the camera is. 0 when it can't be. */
static int open_batch(batch_t* b, des_plugin_ctx* ctx, uint32_t mesh, uint32_t view, vec* eye, float* zoom)
{
    const uint32_t values = rd(rd(s_drawer + DRAWER_SHADER) + SHADER_VALUES), camera = rd(view + VIEW_CAMERA);
    const uint32_t vertices = rd(mesh + MESH_VERTICES);
    if (!values || !camera || !vertices) return 0;
    const uint32_t m = values + VALUES_MATRIX;
    const vec x = {rdf(m), rdf(m + 0x10), rdf(m + 0x20)}, y = {rdf(m + 4), rdf(m + 0x14), rdf(m + 0x24)};
    const vec z = {rdf(m + 8), rdf(m + 0x18), rdf(m + 0x28)};
    memcpy(b->like, s_api->guest(vertices), sizeof b->like);
    b->ctx = ctx, b->view = view, b->v = b->n = 0;
    b->at = (vec){rdf(m + 0xC), rdf(m + 0x1C), rdf(m + 0x2C)};
    b->yz = cross(y, z), b->zx = cross(z, x), b->xy = cross(x, y), b->det = dot(x, cross(y, z));
    *eye = rdv(camera + 0x40);
    *zoom = rdf(camera + 0xA4);
    return fabsf(b->det) > 1e-12f && *zoom > 0.01f;
}

static batch_t s_batch;                   /* only for the renderer's thread */

static void draw_view(des_plugin_ctx* ctx, const view_t* from, uint32_t mesh, uint32_t view)
{
    batch_t* const b = &s_batch;
    const int hide = s_bodies_hide;   /* once: the game's thread may change it meanwhile */
    vec eye;
    float zoom;
    if (!open_batch(b, ctx, mesh, view, &eye, &zoom)) return;
    if (hide && from->fills) set_depth(ctx, 0);   /* only lines are hidden by characters */
    for (unsigned i = 0; i < from->fills && i < VIEW_FILLS; i++) {
        if (b->v + 3 > WIRE_VERTICES || b->n + 6 > WIRE_INDICES) send_batch(b);
        const fill_t* const f = &from->fill[i];
        const uint32_t c0 = shared_vertex(b, f->p[0]), c1 = shared_vertex(b, f->p[1]), c2 = shared_vertex(b, f->p[2]);
        batch_triangle(b, c0, c1, c2);
    }
    if (hide) send_batch(b);   /* the lines have another state */
    draw_points(b, from->point, from->first, from->points < VIEW_POINTS ? from->points : VIEW_POINTS,
                (unsigned)(from - &s_views[0][0]) / VIEWS, hide, eye, 1.6f / 1080.0f / zoom);
    if (hide) restore_depth(ctx, view);
    s_carried++;
}

/* The lines of the mesh being drawn, in the world. Returns how many points. */
static unsigned mesh_lines(uint32_t mesh, vec eye, float zoom, vec* point, uint8_t* first, unsigned most)
{
    const uint32_t vertices = rd(mesh + MESH_VERTICES), lines = rd(mesh + MESH_LINES);
    const uint32_t vertex_count = rd(mesh + MESH_COUNT), count = rd(mesh + MESH_LINE_COUNT);
    if (!lines) return 0;
    const uint32_t m = rd(rd(s_drawer + DRAWER_SHADER) + SHADER_VALUES) + VALUES_MATRIX;   /* checked by open_batch */
    const vec x = {rdf(m), rdf(m + 0x10), rdf(m + 0x20)}, y = {rdf(m + 4), rdf(m + 0x14), rdf(m + 0x24)};
    const vec z = {rdf(m + 8), rdf(m + 0x18), rdf(m + 0x28)}, at = {rdf(m + 0xC), rdf(m + 0x1C), rdf(m + 0x2C)};
    const uint32_t every = line_skip(x, sub(at, eye), zoom);
    unsigned n = 0;
    uint32_t strip = 0;
    int fresh = 1;
    for (uint32_t i = 0; i < count; i++) {
        const uint32_t index = rd16(lines + i * 2);
        if (index == 0xFFFFu) {
            strip++, fresh = 1;
            continue;
        }
        if (index >= vertex_count) return 0;
        if (strip % every) continue;
        if (n == most) break;
        const vec o = rdv(vertices + index * VERTEX_SIZE);
        const vec p = add(add(mul(x, o.x), mul(y, o.y)), add(mul(z, o.z), at));
        if (!fresh) {   /* the rings at the poles are a single point */
            const vec step = sub(p, point[n - 1]);
            if (dot(step, step) < 1e-10f) continue;
        }
        point[n] = p, first[n++] = (uint8_t)fresh;
        fresh = 0;
    }
    return n;
}

/* An attack's lines, when characters hide what is behind them. 0 when it can't be done. */
static int draw_attack_lines(des_plugin_ctx* ctx, uint32_t mesh, uint32_t view)
{
    static vec point[VIEW_POINTS];
    static uint8_t first[VIEW_POINTS];
    batch_t* const b = &s_batch;
    vec eye;
    float zoom;
    if (!open_batch(b, ctx, mesh, view, &eye, &zoom)) return 0;
    const unsigned points = mesh_lines(mesh, eye, zoom, point, first, VIEW_POINTS);
    if (!points) return 0;
    draw_points(b, point, first, points, s_hiders_ready, 1, eye, line_width(zoom));
    restore_depth(ctx, view);
    return 1;
}

/* The game's own switches for what it draws. Only touched when asked, and put back once. */
static void hide_things(void)
{
    static uint32_t hidden;
    const uint32_t want = s_wanted / HIDE_MAP & 15u;
    if (!(want | hidden) || !readable(SHOW_SWITCHES, 4)) return;
    uint8_t* const shown = (uint8_t*)s_api->guest(SHOW_SWITCHES);
    for (uint32_t i = 0; i < 4; i++) {
        if (want >> i & 1u) shown[i] = 0;
        else if (hidden >> i & 1u) shown[i] = 1;
    }
    hidden = want;
}

/* The lines of a mesh: for one of our shapes, draws the strips or the view it carries instead. */
static void outline(des_plugin_ctx* ctx)
{
    uint64_t* const r = s_api->gpr(ctx);
    const uint32_t mesh = (uint32_t)r[3], view = (uint32_t)r[4];
    uint32_t vertices = 0;
    const double from = now_ms();
    const view_t* const other = s_drawer && s_wire ? carried(rdf(rd(s_drawer + DRAWER_STATE) + 0x2C)) : 0;
    if (other) {   /* a capsule has three meshes: the first one's turn is enough */
        if (!s_carrying++) draw_view(ctx, other, mesh, view);
        s_wire_ms += now_ms() - from;
        return;
    }
    if (s_bodies_hide && s_drawer && s_wire && draw_attack_lines(ctx, mesh, view)) {
        s_wired++;
        s_wire_ms += now_ms() - from;
        return;
    }
    const uint32_t indices = s_drawer && s_wire ? make_wire(mesh, view, &vertices) : 0;
    if (!indices) {
        if (s_drawer) s_unwired++;
        s_outline(ctx);
        return;
    }
    draw_strips(ctx, view, vertices, indices);
    s_wired++;
    s_wire_ms += now_ms() - from;
}

static void draw_shape(des_plugin_ctx* ctx, des_game_fn fn)
{
    s_drawer = (uint32_t)s_api->gpr(ctx)[3];
    s_carrying = 0;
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
    s_api->log("demons_tools_classic", "most: %u attacks, %u characters; %.2f ms a frame; %u looks set, %u missed; "
               "%u wireframes, %u without, %.2f ms a frame",
               s_most_attacks, s_most_bodies, total / frames, s_filled, s_missed, s_wired, s_unwired,
               s_wire_ms / frames);
    s_api->log("demons_tools_classic", "views: %u drawn; most points: navmesh %u, areas %u, paths %u, sight %u, sounds %u", s_carried,
               s_most_lines[VIEW_NAVMESH], s_most_lines[VIEW_AREAS], s_most_lines[VIEW_PATHS],
               s_most_lines[VIEW_SIGHT], s_most_lines[VIEW_SOUND]);
    s_api->log("demons_tools_classic", "hurtboxes: %u drawn, %u of another shape (the last: %u); most points %u", s_parts, s_other_parts,
               s_other_kind, s_most_lines[VIEW_HURT]);
    report_solid(frames);
    if (s_cut) s_api->log("demons_tools_classic", "too much for one frame: %u shapes left out", s_cut);
    s_cut = 0;
    s_carried = 0;
    s_parts = s_other_parts = 0;
    memset(s_most_lines, 0, sizeof s_most_lines);
    if (readable(s_player, BODY_SIZE))
        s_api->log("demons_tools_classic", "the player: at %g %g %g, height %g, radius %g", rdf(s_player + BODY_POSITION),
                   rdf(s_player + BODY_POSITION + 4), rdf(s_player + BODY_POSITION + 8), rdf(s_player + BODY_HEIGHT),
                   rdf(s_player + BODY_RADIUS));
    else
        s_api->log("demons_tools_classic", "the player: not found");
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
        if ((s_wanted & (SHOW_CHARACTERS | SHOW_ATTACKS | ANY_VIEW)) && readable(camera, CAM_SIZE) && readable(buffer, 0x20)) {
            const double from = now_ms();
            s_attacks = s_bodies = 0;
            get_wire(ctx);
            if (s_wire && !s_wired && s_unwired > 200) {   /* it doesn't work here: better filled than nothing */
                s_wire = 0;
                s_api->log("demons_tools_classic", "the wireframes could not be made: filled shapes instead");
            }
            const int wire = s_wire && !s_show_filled;
            const uint32_t body = begin_views(ctx, layer, buffer);
            uint32_t next = rd(buffer + 8);
            ask_state(layer);
            if (s_show_attacks) draw_attacks(ctx, buffer);
            set_look(buffer, next, wire, wire ? 1.0f : 0.5f, 0);   /* in the game's colours: they tell an attack's state */
            /* Fewer lines at once, but more only after a while: the renderer may still be at an earlier frame. */
            static unsigned calm;
            const uint32_t strips = s_attacks > 6 ? 3 : s_attacks > 3 ? 2 : 1;
            calm = strips < s_attack_strips ? calm + 1 : 0;
            if (strips > s_attack_strips || calm > 30) s_attack_strips = strips, calm = 0;
            if (body) draw_views(ctx, layer, buffer, body);
            show_layer(ctx, gfx, layer, camera);
            report(now_ms() - from);
            report_rays();
        }
        forget_pages();
    }
    s_submit(ctx);
}

/* The memory shared with the app, zeros at first. The app writes the first word, the plugin the second. */
#define SHARED_NAME     "Local\\DemonsToolsClassicHitboxes"
#define SHARED_SIZE     4096

typedef struct {
    uint32_t wanted;                      /* SHOW_CHARACTERS and the others */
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

#include "attacks.h"

static void every_frame(void* user)
{
    static uint32_t was;
    (void)user;
    if (!s_shared) return;
#ifdef _WIN32
    s_shared->alive = GetTickCount();
#endif
    const uint32_t wanted = s_shared->wanted;
    s_wanted = wanted;
    hide_things();
    attacks_frame();
    if (wanted == was) return;
    was = wanted;
    s_show_characters = (wanted & SHOW_CHARACTERS) != 0;
    s_show_attacks = (wanted & SHOW_ATTACKS) != 0;
    s_show_filled = (wanted & SHOW_FILLED) != 0;
    s_see_through = (wanted & SEE_THROUGH) != 0;
    s_bodies_hide = s_see_through && (wanted & BODIES_HIDE) && s_set_state != 0;
    s_api->log("demons_tools_classic", "wanted %04X: characters %s, attacks %s, %s, %s", wanted, s_show_characters ? "shown" : "hidden",
               s_show_attacks ? "shown" : "hidden", s_show_filled ? "filled" : "wireframe",
               s_bodies_hide ? "seen through walls but not characters" : s_see_through ? "seen through everything"
                                                                                      : "hidden by walls");
}

EXPORT int des_plugin_init(const des_plugin_api* api)
{
    if (api->version < 1 || api->size < sizeof(des_plugin_api)) return 1;
    s_api = api;
    if (strcmp(api->disc, "BLUS30443") != 0) {
        api->log("demons_tools_classic", "only for the US disc (BLUS30443), not %s", api->disc);
        return 1;
    }
    const des_game_fn cams = api->find(FN_CAMERAS), out = api->find(FN_SUBMIT);
    s_draw_attack = api->find(FN_DRAW_ATTACK);
    s_draw_body = api->find(FN_DRAW_BODY);
    s_send_camera = api->find(FN_SEND_CAMERA);
    s_cmd_begin = api->find(FN_CMD_BEGIN);
    s_cmd_end = api->find(FN_CMD_END);
    s_ray = api->find(FN_RAY);               /* without it, walls don't cut what enemies see */
    s_set_state = api->find(FN_SET_STATE);   /* without it, characters don't hide what shows through walls */
    if (!cams || !out || !s_draw_attack || !s_draw_body || !s_send_camera || !s_cmd_begin || !s_cmd_end) {
        api->log("demons_tools_classic", "the game's drawing code was not found: not used");
        return 1;
    }
    if (api->hook(cams, cameras, &s_cameras) != 0 || api->hook(out, submit, &s_submit) != 0) {
        api->log("demons_tools_classic", "the hooks failed: not used");
        return 1;
    }
    /* Without these, the shapes are filled. */
    const des_game_fn sph = api->find(FN_SPHERE), cap = api->find(FN_CAPSULE), lines = api->find(FN_OUTLINE);
    const des_game_fn user = api->find(FN_DRAW_USER);
    if (sph && cap && lines && user && api->hook(sph, sphere, &s_sphere) == 0 &&
        api->hook(cap, capsule, &s_capsule) == 0 && api->hook(lines, outline, &s_outline) == 0)
        s_draw_user = user;
    else
        api->log("demons_tools_classic", "no wireframe: the shapes will be filled");
    api->on_frame(every_frame, 0);
    api->log("demons_tools_classic", open_shared() ? "version " HITBOX_VERSION " ready: Demon's Tools Classic chooses what it shows"
                                       : "version " HITBOX_VERSION ": the app can't reach it, so nothing will show");
    attacks_init();
    return 0;
}
