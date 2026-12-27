/* The map's collision: the walls and floors that stop characters, which the game's physics (Havok) keeps apart from what
 * is seen. Included by demons_tools_classic.c, once.
 *
 * The physics world has a list of bodies that never move, and lists of others. Each has a layer, which says what it
 * collides with, and a shape. All shapes near the player are turned into triangles, and the nearest ones are drawn. */

#define WORLD_FIXED     0x20u         /* the bodies that never move: an island, +0x48 the bodies, +0x4C how many */
#define WORLD_ACTIVE    0x28u         /* islands of the others, moving; then how many */
#define WORLD_INACTIVE  0x34u         /* the same, at rest */
#define ISLAND_BODIES   0x48u
#define SOLID_LAYERS    0x00303000u   /* what stops a walking character: 12, 13 (objects), 20, 21 (the map) */

#define KIND_SPHERE     2u            /* a shape's kind, at SHAPE_KIND */
#define KIND_CYLINDER   3u            /* +0x14 its radius, +0x20 and +0x30 its ends */
#define KIND_TRIANGLE   4u            /* +0x20, +0x30, +0x40 */
#define KIND_BOX        5u            /* +0x20: half its size */
#define KIND_CAPSULE    6u
#define KIND_CONVEX     7u            /* +0x40: its corners, in fours; +0x4C how many; +0x50: its planes, +0x54 how many */
#define KIND_LIST       10u           /* +0x18: its shapes, 0x10 bytes each; +0x1C how many */
#define KIND_MOPP       11u           /* a search tree around a mesh: +0x34 */
#define KIND_MOVED      12u           /* another shape at +0x18, moved by +0x20 */
#define KIND_TURNED     13u           /* the same, with a matrix at +0x20 */
#define KIND_MESH       15u           /* +0x20 its scale, +0x50 its parts, +0x54 how many, +0x58 parts that are shapes */
#define KIND_PLACED     28u           /* another shape at +0x14, with a matrix at +0x30 */

#define MESH_PART       0x40u         /* the size of a part */
#define MESH_ONLY_PART  0x70u         /* where the mesh keeps its part when it has one */
#define SOLID_NEAR      12.0f         /* metres around the player */
#define SOLID_BYTES     (144 * 1024)  /* its share of a frame */
#define SOLID_FLAT      5.0f          /* lines inside a flat surface wait behind others up to this much further away */
#define SOLID_LIFT      0.03f         /* drawn this much in front of the surface, for it not to hide them */
#define SOLID_MS        1.0           /* the most for the search in one frame */
#define SOLID_FRAMES    30u           /* look again after so many, for doors and lifts */
#define SOLID_MOST      4096u         /* triangles */
#define SOLID_HASH      32768u
#define SOLID_STEPS     64u

typedef struct { vec p[3], way; float away; } solid_t;
typedef struct { vec a, b, way, other; float away; int sides; } solid_edge_t;
typedef struct { vec x, y, z, at; } placed_t;

static struct {
    solid_t found[SOLID_MOST];            /* by the search under way */
    unsigned count;
    float reach;                          /* less than SOLID_NEAR when there were too many */
    vec from;                             /* where the player was when it began */
    unsigned island, body, part, triangle;   /* where it goes on */
    uint32_t body_at;
    int busy;
    unsigned age;
    solid_t shown[SOLID_MOST];            /* by the last whole one */
    unsigned shown_count;
    solid_edge_t edge[SOLID_MOST * 3];
    unsigned edges;
    uint32_t item[SOLID_MOST * 4];        /* the nearest first: an edge, or a triangle when the highest bit is set */
    unsigned items;
    uint16_t hash[SOLID_HASH];
} s_solid;
static unsigned s_solid_bodies, s_solid_most, s_solid_searches;   /* for the log */
static uint32_t s_solid_kinds, s_solid_unknown, s_solid_layers;   /* a bit each */
static double s_solid_ms;

static placed_t placed(uint32_t m)   /* 3 columns, then the place */
{
    return (placed_t){rdv(m), rdv(m + 0x10), rdv(m + 0x20), rdv(m + 0x30)};
}

static vec to_turn(const placed_t* t, vec p) { return add(add(mul(t->x, p.x), mul(t->y, p.y)), mul(t->z, p.z)); }
static vec to_place(const placed_t* t, vec p) { return add(to_turn(t, p), t->at); }

static placed_t inside(const placed_t* t, const placed_t* in)
{
    return (placed_t){to_turn(t, in->x), to_turn(t, in->y), to_turn(t, in->z), to_place(t, in->at)};
}

static float closest_on_line(vec p, vec a, vec b)
{
    const vec along = sub(b, a), to = sub(p, a);
    const float length = dot(along, along);
    const float part = length > 0.0f ? fminf(1.0f, fmaxf(0.0f, dot(to, along) / length)) : 0.0f;
    const vec d = sub(to, mul(along, part));
    return sqrtf(dot(d, d));
}

/* How far p is from a triangle; way: its direction, one long. */
static float closest(vec p, const vec t[3], vec way)
{
    int in = 1;
    for (int i = 0; i < 3 && in; i++) in = dot(cross(sub(t[(i + 1) % 3], t[i]), sub(p, t[i])), way) >= 0.0f;
    if (in) return fabsf(dot(sub(p, t[0]), way));
    return fminf(closest_on_line(p, t[0], t[1]), fminf(closest_on_line(p, t[1], t[2]), closest_on_line(p, t[2], t[0])));
}

static void add_solid(vec a, vec b, vec c)
{
    solid_t s = {{a, b, c}, cross(sub(b, a), sub(c, a)), 0};
    const vec p = s_solid.from;
    const float r = s_solid.reach;
    /* Most are too far: out by their box first. */
    if (!(fminf(a.x, fminf(b.x, c.x)) < p.x + r && fmaxf(a.x, fmaxf(b.x, c.x)) > p.x - r &&
          fminf(a.y, fminf(b.y, c.y)) < p.y + r && fmaxf(a.y, fmaxf(b.y, c.y)) > p.y - r &&
          fminf(a.z, fminf(b.z, c.z)) < p.z + r && fmaxf(a.z, fmaxf(b.z, c.z)) > p.z - r)) return;
    if (!sound_vec(a) || !sound_vec(b) || !sound_vec(c)) return;
    const float size = sqrtf(dot(s.way, s.way));
    if (!(size > 1e-9f)) return;
    s.way = mul(s.way, 1.0f / size);
    s.away = closest(p, s.p, s.way);
    if (!(s.away < r)) return;
    while (s_solid.count == SOLID_MOST) {   /* too many: only the nearest */
        unsigned kept = 0;
        s_solid.reach *= 0.85f;
        for (unsigned i = 0; i < SOLID_MOST; i++)
            if (s_solid.found[i].away < s_solid.reach) s_solid.found[kept++] = s_solid.found[i];
        s_solid.count = kept;
        if (s_solid.reach < 0.5f) return;
    }
    if (s.away < s_solid.reach) s_solid.found[s_solid.count++] = s;
}

static void add_solid_quad(vec a, vec b, vec c, vec d)
{
    add_solid(a, b, c);
    add_solid(a, c, d);
}

/* A box around a point, at any angle: whether it comes near enough. */
static int box_near(const placed_t* t, vec centre, vec half)
{
    const vec c = sub(to_place(t, centre), s_solid.from);
    const float r = s_solid.reach;
    half = (vec){fabsf(half.x), fabsf(half.y), fabsf(half.z)};
    if (half.x + half.y + half.z == 0.0f) return 1;   /* not filled in */
    return fabsf(c.x) < r + fabsf(t->x.x) * half.x + fabsf(t->y.x) * half.y + fabsf(t->z.x) * half.z &&
           fabsf(c.y) < r + fabsf(t->x.y) * half.x + fabsf(t->y.y) * half.y + fabsf(t->z.y) * half.z &&
           fabsf(c.z) < r + fabsf(t->x.z) * half.x + fabsf(t->y.z) * half.y + fabsf(t->z.z) * half.z;
}

/* A tube from a to b with n sides; ends: 1 flat, 2 points r further out, for a capsule. */
static void add_tube(vec a, vec b, float r, int ends)
{
    vec along = sub(b, a);
    const float length = sqrtf(dot(along, along));
    along = length > 1e-6f ? mul(along, 1.0f / length) : (vec){0, 1, 0};
    vec u = cross(along, fabsf(along.y) < 0.9f ? (vec){0, 1, 0} : (vec){1, 0, 0});
    u = mul(u, r / sqrtf(dot(u, u)));
    const vec v = cross(along, u), out = mul(along, ends == 2 ? r : 0.0f);
    const vec low = sub(a, out), high = add(b, out);
    vec was = u;
    for (int i = 1; i <= 8; i++) {
        const float turn = (float)i * PI / 4.0f;
        const vec now = i == 8 ? u : add(mul(u, cosf(turn)), mul(v, sinf(turn)));
        add_solid_quad(add(a, was), add(a, now), add(b, now), add(b, was));
        add_solid(low, add(a, now), add(a, was));
        add_solid(high, add(b, was), add(b, now));
        was = now;
    }
}

static void add_box(const placed_t* t, vec h)
{
    vec p[8];
    for (int i = 0; i < 8; i++) p[i] = to_place(t, (vec){i & 1 ? h.x : -h.x, i & 2 ? h.y : -h.y, i & 4 ? h.z : -h.z});
    static const uint8_t side[6][4] = {{0, 2, 3, 1}, {4, 5, 7, 6}, {0, 1, 5, 4}, {2, 6, 7, 3}, {0, 4, 6, 2}, {1, 3, 7, 5}};
    for (int i = 0; i < 6; i++) add_solid_quad(p[side[i][0]], p[side[i][1]], p[side[i][2]], p[side[i][3]]);
}

/* A hull has corners and planes: the corners on each plane, in order around it, are a side. */
static void add_hull(uint32_t shape, const placed_t* t)
{
    vec corner[SOLID_STEPS];
    const uint32_t fours = rd(shape + 0x40), count = rd(shape + 0x4C), planes = rd(shape + 0x50), sides = rd(shape + 0x54);
    if (count < 4 || count > SOLID_STEPS || sides < 4 || sides > 256 || !readable(fours, (count + 3) / 4 * 0x30) ||
        !readable(planes, sides * 0x10)) return;
    for (uint32_t i = 0; i < count; i++) {
        const uint32_t at = fours + i / 4 * 0x30 + i % 4 * 4;
        corner[i] = (vec){rdf(at), rdf(at + 0x10), rdf(at + 0x20)};
    }
    for (uint32_t s = 0; s < sides; s++) {
        const vec way = rdv(planes + s * 0x10);
        vec on[SOLID_STEPS], mid = {0, 0, 0};
        float turn[SOLID_STEPS], top = -1e30f;
        unsigned n = 0;
        /* The planes may stand a little outside of the corners, so the furthest corners say where it is. */
        for (uint32_t i = 0; i < count; i++) top = fmaxf(top, dot(corner[i], way));
        for (uint32_t i = 0; i < count; i++)
            if (dot(corner[i], way) > top - 0.005f) on[n++] = corner[i], mid = add(mid, corner[i]);
        if (n < 3) continue;
        mid = mul(mid, 1.0f / (float)n);
        const vec u = sub(on[0], mid), v = cross(way, u);
        for (unsigned i = 0; i < n; i++) {
            const vec d = sub(on[i], mid);
            const float a = atan2f(dot(d, v), dot(d, u));
            const vec p = on[i];
            unsigned k = i;
            for (; k && turn[k - 1] > a; k--) turn[k] = turn[k - 1], on[k] = on[k - 1];
            turn[k] = a, on[k] = p;
        }
        for (unsigned i = 1; i + 1 < n; i++) add_solid(to_place(t, on[0]), to_place(t, on[i]), to_place(t, on[i + 1]));
    }
}

/* A mesh's triangles, from where the search was. 0: the time is up. */
static int add_mesh(uint32_t shape, const placed_t* t, double until)
{
    const uint32_t count = rd(shape + 0x54), parts = count == 1 ? shape + MESH_ONLY_PART : rd(shape + 0x50);
    const vec scale = rdv(shape + 0x20);
    unsigned done = 0;
    if (!count || count > 4096 || !readable(parts, count * MESH_PART)) return 1;
    for (; s_solid.part < count; s_solid.part++, s_solid.triangle = 0) {
        const uint32_t part = parts + s_solid.part * MESH_PART;
        const uint32_t triangles = rd(part + 0x10), vertices = rd(part + 0x14), step = rd(part + 0x18), most = rd(part + 0x1C);
        const uint32_t indices = rd(part + 0x30), row = rd(part + 0x34), look = rd(part + 0x38);
        const uint32_t wide = look >> 24 == 1 ? 2 : look >> 24 == 2 ? 4 : 0, flips = look >> 16 & 1;
        if (!wide || !triangles || triangles > 0x100000 || !most || most > 0x100000 || step < 12 || step > 256 || (step & 3) ||
            row < wide || row > 256 || row % wide || (vertices & 3) || (indices & (wide - 1)) ||
            !readable(vertices, (most - 1) * step + 12) || !readable(indices & ~3u, (triangles - 1) * row + wide * 3 + 2))
            continue;
        for (; s_solid.triangle < triangles; s_solid.triangle++) {
            if (done && !(done & 127) && now_ms() > until) return 0;
            done++;
            vec p[3];
            int fine = 1;
            for (uint32_t k = 0; k < 3; k++) {
                const uint32_t at = indices + s_solid.triangle * row + k * wide, v = wide == 2 ? rd16(at) : rd(at);
                if (v >= most) { fine = 0; break; }
                const vec o = rdv(vertices + v * step);
                p[k] = to_place(t, (vec){o.x * scale.x, o.y * scale.y, o.z * scale.z});
            }
            if (fine) add_solid(p[0], p[flips & s_solid.triangle ? 2 : 1], p[flips & s_solid.triangle ? 1 : 2]);
        }
    }
    return 1;
}

/* A shape's triangles. 0: the time is up, and the mesh in it goes on in the next frame. */
static int add_shape(uint32_t shape, const placed_t* t, int deep, double until)
{
    if (deep > 4 || !readable(shape, 0x60)) return 1;
    const uint32_t kind = rd(shape + SHAPE_KIND);
    if (kind < 32) s_solid_kinds |= 1u << kind;
    switch (kind) {
    case KIND_MOPP:
        return add_shape(rd(shape + 0x34), t, deep + 1, until);
    case KIND_MESH:
        if (!readable(shape, MESH_ONLY_PART + MESH_PART) || !box_near(t, rdv(shape + 0x40), rdv(shape + 0x30))) return 1;
        return add_mesh(shape, t, until);
    case KIND_MOVED: {
        const placed_t in = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}, rdv(shape + 0x20)}, both = inside(t, &in);
        return add_shape(rd(shape + 0x18), &both, deep + 1, until);
    }
    case KIND_TURNED:
    case KIND_PLACED: {
        const uint32_t m = shape + (kind == KIND_TURNED ? 0x20 : 0x30);
        if (!readable(m, 0x40)) return 1;
        const placed_t in = placed(m), both = inside(t, &in);
        return add_shape(rd(shape + (kind == KIND_TURNED ? 0x18 : 0x14)), &both, deep + 1, until);
    }
    case KIND_LIST: {
        const uint32_t list = rd(shape + 0x18), count = rd(shape + 0x1C);
        if (count > 256 || !readable(list, count * 0x10)) return 1;
        for (uint32_t i = 0; i < count; i++) {
            const uint32_t in = rd(list + i * 0x10);
            /* Meshes in lists are left out: the search goes on in one mesh of a body only. */
            const uint32_t is = readable(in, 0x10) ? rd(in + SHAPE_KIND) : 0;
            if (is == KIND_MOPP || is == KIND_MESH) s_solid_unknown |= 1u << KIND_LIST;
            else add_shape(in, t, deep + 1, until);
        }
        return 1;
    }
    case KIND_BOX:
        if (box_near(t, (vec){0, 0, 0}, rdv(shape + 0x20))) add_box(t, rdv(shape + 0x20));
        return 1;
    case KIND_CONVEX:
        if (box_near(t, rdv(shape + 0x30), rdv(shape + 0x20))) add_hull(shape, t);
        return 1;
    case KIND_TRIANGLE:
        add_solid(to_place(t, rdv(shape + 0x20)), to_place(t, rdv(shape + 0x30)), to_place(t, rdv(shape + 0x40)));
        return 1;
    case KIND_SPHERE:
    case KIND_CYLINDER:
    case KIND_CAPSULE: {
        const float r = rdf(shape + (kind == KIND_CYLINDER ? 0x14 : 0x10));
        const vec a = kind == KIND_SPHERE ? t->at : to_place(t, rdv(shape + 0x20));
        const vec b = kind == KIND_SPHERE ? t->at : to_place(t, rdv(shape + 0x30));
        if (r > 0.0f && r < 1000.0f && closest_on_line(s_solid.from, a, b) < s_solid.reach + r)
            add_tube(a, b, r, kind == KIND_CYLINDER ? 1 : 2);
        return 1;
    }
    default:
        s_solid_unknown |= kind < 32 ? 1u << kind : 1u;
        return 1;
    }
}

/* One of the islands: the fixed one, then those that move. 0 past the last. */
static uint32_t solid_island(uint32_t world, unsigned n)
{
    if (!n) return rd(world + WORLD_FIXED);
    n--;
    for (uint32_t list = WORLD_ACTIVE; list <= WORLD_INACTIVE; list += WORLD_INACTIVE - WORLD_ACTIVE) {
        const uint32_t at = rd(world + list), count = rd(world + list + 4);
        if (count > 4096 || !readable(at, count * 4)) continue;
        if (n < count) return rd(at + n * 4);
        n -= count;
    }
    return 0;
}

/* Goes on with the search. 1: all bodies were looked at. The game may add and take away bodies between two frames, so
 * everything is read and checked again. */
static int search_solid(uint32_t world, double until)
{
    for (unsigned looked = 0;; s_solid.island++, s_solid.body = s_solid.part = s_solid.triangle = 0) {
        const uint32_t island = solid_island(world, s_solid.island);
        if (!island) return 1;
        if (!readable(island, 0x50)) continue;
        const uint32_t bodies = rd(island + ISLAND_BODIES), count = rd(island + ISLAND_BODIES + 4);
        if (count > 65536 || !readable(bodies, count * 4)) continue;
        for (; s_solid.body < count; s_solid.body++, s_solid.part = s_solid.triangle = 0) {
            const uint32_t body = rd(bodies + s_solid.body * 4);
            if (body != s_solid.body_at) s_solid.body_at = body, s_solid.part = s_solid.triangle = 0;
            if ((++looked & 31) == 0 && now_ms() > until) return 0;
            if (!readable(body, PART_BODY_SIZE)) continue;
            const uint32_t layer = rd(body + PART_LAYER) & 0x3F;
            if (layer < 32) s_solid_layers |= 1u << layer;
            if (layer > 31 || !(SOLID_LAYERS >> layer & 1u)) continue;
            const placed_t t = placed(body + PART_MATRIX);
            if (!sound_vec(t.at)) continue;
            const unsigned before = s_solid.count;
            if (!add_shape(rd(body + PART_SHAPE), &t, 0, until)) return 0;
            if (s_solid.count > before) s_solid_bodies++;
        }
    }
}

static uint32_t mix(vec p)
{
    uint32_t v[3];
    memcpy(v, &p, sizeof v);
    return (v[0] * 0x9E3779B1u ^ v[1] * 0x85EBCA77u ^ v[2] * 0xC2B2AE3Du) * 0x27D4EB2Fu;
}

static void solid_edge(vec a, vec b, const solid_t* of)
{
    const uint32_t start = mix(a) + mix(b);   /* the same both ways */
    for (uint32_t i = start >> 7;; i++) {
        uint16_t* const slot = &s_solid.hash[i % SOLID_HASH];
        solid_edge_t* e = &s_solid.edge[*slot ? *slot - 1u : s_solid.edges];
        if (!*slot) {
            *e = (solid_edge_t){a, b, of->way, of->way, closest_on_line(s_solid.from, a, b), 1};
            *slot = (uint16_t)++s_solid.edges;
            return;
        }
        if ((same(e->a, a) && same(e->b, b)) || (same(e->a, b) && same(e->b, a))) {
            if (e->sides++ == 1) e->other = of->way;
            return;
        }
    }
}

/* The search is over: its triangles are shown from now on. The lines are put in order, the nearest first, and those
 * inside a flat surface later: they say less than the ones where it bends or ends. */
static void show_solid(void)
{
    static uint16_t bucket[SOLID_MOST * 4];
    unsigned of[SOLID_STEPS + 1] = {0};
    s_solid.shown_count = s_solid.count;
    memcpy(s_solid.shown, s_solid.found, s_solid.count * sizeof(solid_t));
    memset(s_solid.hash, 0, sizeof s_solid.hash);
    s_solid.edges = 0;
    for (unsigned i = 0; i < s_solid.shown_count; i++) {
        solid_t* const s = &s_solid.shown[i];
        /* Seen from the player's side: which side is the front isn't the same for all meshes. */
        if (dot(sub(s_solid.from, s->p[0]), s->way) < 0.0f) s->way = mul(s->way, -1.0f);
        for (int c = 0; c < 3; c++) solid_edge(s->p[c], s->p[(c + 1) % 3], s);
    }
    s_solid.items = s_solid.edges + s_solid.shown_count;
    for (unsigned i = 0; i < s_solid.items; i++) {
        float away;
        if (i < s_solid.edges) {
            const solid_edge_t* const e = &s_solid.edge[i];
            away = e->away + (e->sides > 1 && fabsf(dot(e->way, e->other)) > 0.9995f ? SOLID_FLAT : 0.0f);
        } else {
            away = s_solid.shown[i - s_solid.edges].away;
        }
        const float at = away * (float)SOLID_STEPS / (SOLID_NEAR + SOLID_FLAT);
        bucket[i] = (uint16_t)(at > (float)(SOLID_STEPS - 1) ? SOLID_STEPS - 1 : at);
        of[bucket[i] + 1]++;
    }
    for (unsigned i = 0; i < SOLID_STEPS; i++) of[i + 1] += of[i];
    for (unsigned i = 0; i < s_solid.items; i++)
        s_solid.item[of[bucket[i]]++] = i < s_solid.edges ? i : 0x80000000u | (i - s_solid.edges);
    if (s_solid.shown_count > s_solid_most) s_solid_most = s_solid.shown_count;
    s_solid_searches++;
}

/* The part of a line within SOLID_NEAR of the player: map triangles can be very long. */
static int cut_near(vec* a, vec* b)
{
    const vec d = sub(*b, *a), from = sub(*a, s_solid.from);
    const float aa = dot(d, d), bb = dot(from, d), cc = dot(from, from) - SOLID_NEAR * SOLID_NEAR, in = bb * bb - aa * cc;
    if (!(aa > 1e-10f) || !(in > 0.0f)) return 0;
    const float low = fmaxf(0.0f, (-bb - sqrtf(in)) / aa), high = fminf(1.0f, (-bb + sqrtf(in)) / aa);
    if (low >= high) return 0;
    *b = high < 1.0f ? add(*a, mul(d, high)) : *b;
    *a = low > 0.0f ? add(*a, mul(d, low)) : *a;
    return 1;
}

static void find_solid(uint32_t world, vec at)
{
    static uint32_t of;
    static vec was;
    const double from = now_ms();
    at.y += 1.0f;   /* from the middle of the body, not the feet */
    if (of != world) s_solid.busy = 0, s_solid.shown_count = s_solid.items = s_solid.age = 0, of = world;
    if (!world || !readable(world, 0x40)) return;
    if (!s_solid.busy) {
        const vec moved = sub(at, was);
        if (!s_solid.age || ++s_solid.age > SOLID_FRAMES || dot(moved, moved) > 0.5f) {
            s_solid.busy = 1, s_solid.from = was = at, s_solid.reach = SOLID_NEAR;
            s_solid.count = s_solid.island = s_solid.body = s_solid.part = s_solid.triangle = 0;
            s_solid.body_at = 0;
            s_solid_bodies = 0;
        }
    }
    if (s_solid.busy && search_solid(world, from + SOLID_MS)) {
        show_solid();
        s_solid.busy = 0, s_solid.age = 1;
    }

    view_t* const lines = s_view, * const fills = s_view + (VIEW_SOLID_FILL - VIEW_SOLID);
    const int left = s_left, share = left < SOLID_BYTES ? left : SOLID_BYTES;
    const unsigned cuts = s_cut;
    int filled = 0;
    s_left = share;
    for (unsigned i = 0; i < s_solid.items && s_cut == cuts; i++) {
        if (s_solid.item[i] >> 31) {
            if (!s_show_filled || filled > share / 5 * 3) continue;   /* some must be left for the lines */
            const int before = s_left;
            const solid_t* const s = &s_solid.shown[s_solid.item[i] & 0x7FFFFFFFu];
            const vec up = mul(s->way, SOLID_LIFT);
            s_view = fills, s_fill_bytes = NAV_FILL_BYTES;
            add_fill(add(s->p[0], up), add(s->p[1], up), add(s->p[2], up));
            s_view = lines, s_fill_bytes = FILL_BYTES;
            filled += before - s_left;
        } else {
            const solid_edge_t* const e = &s_solid.edge[s_solid.item[i]];
            const vec up = mul(add(e->way, e->other), SOLID_LIFT / 2);
            vec a = e->a, b = e->b;
            if (cut_near(&a, &b)) add_line(add(a, up), add(b, up));
        }
    }
    s_cut = cuts;   /* the furthest ones are left out on purpose */
    s_left = left - (share - s_left);
    s_solid_ms += now_ms() - from;
}

static void report_solid(unsigned frames)
{
    if (!s_solid_searches) return;
    s_api->log("demons_tools_classic", "map collision: most %u triangles, %u lines drawn, %u bodies in the last search; %u searches, %.2f ms a frame",
               s_solid_most, s_most_lines[VIEW_SOLID] / 2, s_solid_bodies, s_solid_searches, s_solid_ms / frames);
    s_api->log("demons_tools_classic", "map collision: kinds %08X, not known %08X, layers %08X, the last within %.1f m", s_solid_kinds,
               s_solid_unknown, s_solid_layers, s_solid.reach);
    s_solid_searches = s_solid_most = 0;
    s_solid_ms = 0.0;
}
