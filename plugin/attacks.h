/* An enemy's attacks: which ones it was seen doing, and making it do one of them again. Part of demons_tools_classic.c.
 *
 * An enemy decides with "goals". When the goal of its script starts (Activate), or reacts to something (Interupt), it
 * lines up a few smaller goals: walk up to the player, attack 3000, attack 3001, step back. The game then carries them
 * out one after the other. Goals can be nested: some enemies have one for the ground and one for the air.
 *
 * This notes each such list that has an attack in it, once the attack has really started. To make the enemy do it again,
 * the list that its script has just lined up is swapped for the noted one, with the game's own functions, before the
 * first of its goals has started. All of that happens in the game's own thread, inside the two functions hooked here;
 * the app only says what it wants. */

#define FN_LUA_ACTIVATE 0x006CA470u   /* (definition, AI's wrapper, goal's wrapper): a script's goal starts */
#define FN_LUA_INTERUPT 0x006C9F80u   /* the same: it reacts; 1 when it lined up something else */
#define FN_GOAL_CLEAR   0x006B8918u   /* (goal): ends and drops the goals lined up under it */
#define FN_GOAL_ADD     0x006B8400u   /* (goal, id, time it may take, 8 values): lines up one more; 0 when it can't */
#define FN_AI_FLYING    0x006A6010u   /* (AI) */
#define FN_AI_DISTANCE  0x00683720u   /* (AI's wrapper, target): a script's GetDist, in f1 */
#define FN_AI_MAGIC     0x006A6220u   /* (AI, slot): the spell for the next cast */

#define AI_GOALS        0x18u         /* the memory of its goals */
#define AI_GOAL_COUNT   32u
#define AI_KIND         0x34u         /* its row in the game's table of enemy behaviours */
#define AI_ATTACK       0x48u         /* a byte each: attack asked for, started, finished; cleared when a goal starts */

#define GOAL_SIZE       0xA0u
#define GOAL_AI         0x00u
#define GOAL_WRAPPER    0x04u         /* what scripts are given; the goal comes 4 bytes before it */
#define GOAL_LIFE       0x0Cu
#define GOAL_SUBS       0x18u         /* the goals lined up: a ring of blocks of 4 */
#define GOAL_VALUES     0x30u
#define GOAL_ID         0x50u

#define GOAL_APPROACH   2015u         /* (target, how near, what to look at, walk, guard) */
#define ENEMY_GOALS     10000u        /* the ids from here on belong to one kind of enemy, those below to all */
#define MANEATER_BITE   304005u       /* the only attack that isn't lined up as one */
#define MANEATER_BITE_ATTACK 304000u

#define MAX_SUBS        8u
#define MAX_LEVELS      4u
#define MAX_NUMBERS     6u
#define KIND_ATTACKS     16u           /* for each kind; the app reads the same number */
#define MAX_KINDS       24u
#define MAX_MINDS       32u

typedef struct { uint32_t id; float life, values[8]; } sub_t;

/* A list, with the goal it belongs to. */
typedef struct { uint32_t goal, count; sub_t subs[MAX_SUBS]; } level_t;

typedef struct {
    uint32_t uid;                     /* never used twice; 0: none */
    uint32_t used;                    /* when it was last seen */
    uint32_t count, numbers[MAX_NUMBERS];
    uint32_t flying;
    int32_t spell;                    /* -1: not a spell, or not known */
    float distance;                   /* to the player, when it was lined up; negative: not known */
    uint32_t approaches;              /* its list already brings the enemy to the player */
    uint32_t levels;                  /* the first has the attack, each next one is around the one before */
    level_t level[MAX_LEVELS];
} attack_t;

typedef struct { uint32_t id, used, walks, last; attack_t attacks[KIND_ATTACKS]; } kind_t;

/* An enemy that lined up something, by its AI. */
typedef struct {
    uint32_t ai, used, kind;
    int32_t spell;
    uint32_t pending;                 /* `next` is lined up, but its attack hasn't started */
    uint32_t forced;                  /* the attack we lined up, not started yet; 0: none */
    uint32_t misses, skip;            /* how often a forced one never started; how many of its own to let through */
    attack_t next;
} mind_t;

#define MODE_OFF        0u
#define MODE_LAST       1u            /* the last attack seen when it was asked, or the first one after that */
#define MODE_CHOSEN     2u
#define MODE_NEXT       3u            /* the first attack to start after it was asked */

/* The app's side, then the plugin's, in the shared memory. */
#define SHARED_ASKED    256u          /* in words */
#define SHARED_TOLD     272u

typedef struct { uint32_t mode, target, choice, request; } asked_t;
typedef struct { uint32_t uid, count, numbers[MAX_NUMBERS]; } told_attack_t;
typedef struct {
    uint32_t works;                   /* the hooks are in; 2: MODE_NEXT is known too */
    uint32_t turn;                    /* odd while the rest is being written */
    uint32_t kind, count, last, forced, state, repeats;
    told_attack_t attacks[KIND_ATTACKS];
} told_t;

enum { STATE_NONE, STATE_WAITING, STATE_REPEATING, STATE_MISSING };

static des_game_fn s_lua_activate, s_lua_interupt, s_goal_clear, s_goal_add, s_ai_flying, s_ai_distance, s_ai_magic;
static kind_t s_kinds[MAX_KINDS];
static mind_t s_minds[MAX_MINDS];
static uint32_t s_attack_clock, s_attack_uid;
static uint32_t s_mode, s_choice, s_target_ai, s_target_kind, s_forced, s_forced_kind, s_repeats;

static int is_attack_goal(uint32_t id)
{
    return id == 2100 || id == 2102 || id == 2103 || id == 2104 || id == 2105 || id == 2106 || id == 2109 || id == 2112 ||
           id == MANEATER_BITE;
}

/* The numbers below 100 are what human enemies have: 0 and 1 the right hand, 2 a push, 3 the left hand, 6 and 21 magic.
 * The others are steps, guards, items and changes of weapon. */
static int is_attack_number(uint32_t n)
{
    if (n < 100) return n <= 3 || n == 6 || n == 21;
    if (n >= 700 && n < 710) return 0;                       /* steps */
    return n < 9000 || (n >= 9800 && n < 9900) || n == MANEATER_BITE_ATTACK;   /* 9000s: landing, turning; 9800: a kick */
}

static int sub_number(const sub_t* s, uint32_t* n)
{
    if (!is_attack_goal(s->id)) return 0;
    if (s->id == MANEATER_BITE) return *n = MANEATER_BITE_ATTACK, 1;
    const float v = s->values[s->id == 2109 ? 2 : 0];
    if (!(v >= 0.0f && v < 1000000.0f)) return 0;
    *n = (uint32_t)v;
    return is_attack_number(*n);
}

/* Memory the game may have given back: asks Windows each time, so only for the odd look. */
static int still_there(uint32_t a, uint32_t size)
{
    if (a < 0x10000u || (a & 3u) || a + size < a) return 0;
    for (uint32_t page = a >> PAGE_BITS; page <= (a + size - 1) >> PAGE_BITS; page++)
        if (!page_ok(page)) return 0;
    return 1;
}

/* The goals lined up under a goal, first to last. */
static uint32_t subs_of(uint32_t goal, uint32_t subs[MAX_SUBS])
{
    const uint32_t map = rd(goal + GOAL_SUBS + 8), blocks = rd(goal + GOAL_SUBS + 0xC);
    const uint32_t first = rd(goal + GOAL_SUBS + 0x10), count = rd(goal + GOAL_SUBS + 0x14);
    if (!count || count > AI_GOAL_COUNT || !blocks || blocks > 1024 || !still_there(map, blocks * 4)) return 0;
    uint32_t n = 0;
    for (uint32_t i = 0; i < count && n < MAX_SUBS; i++) {
        uint32_t block = (first + i) >> 2;
        if (block >= blocks) block -= blocks;
        if (block >= blocks) return 0;
        const uint32_t at = rd(map + block * 4) + ((first + i) & 3u) * 4;
        if (!still_there(at, 4)) return 0;
        const uint32_t sub = rd(at);
        if (!still_there(sub, GOAL_SIZE)) return 0;
        subs[n++] = sub;
    }
    return n;
}

static void read_level(uint32_t goal, level_t* l)
{
    uint32_t subs[MAX_SUBS];
    l->goal = rd(goal + GOAL_ID);
    l->count = subs_of(goal, subs);
    for (uint32_t i = 0; i < l->count; i++) {
        sub_t* const s = &l->subs[i];
        s->id = rd(subs[i] + GOAL_ID);
        s->life = rdf(subs[i] + GOAL_LIFE);
        for (uint32_t k = 0; k < 8; k++) s->values[k] = rdf(subs[i] + GOAL_VALUES + k * 4);
    }
}

/* The goal that this one was lined up under; 0 when it is the first. */
static uint32_t goal_around(uint32_t ai, uint32_t goal)
{
    const uint32_t goals = rd(ai + AI_GOALS);
    if (!still_there(goals, AI_GOAL_COUNT * GOAL_SIZE)) return 0;
    for (uint32_t i = 0; i < AI_GOAL_COUNT; i++) {
        const uint32_t g = goals + i * GOAL_SIZE;
        uint32_t subs[MAX_SUBS];
        if (g == goal || rd(g + GOAL_AI) != ai || (int32_t)rd(g + GOAL_ID) < (int32_t)ENEMY_GOALS) continue;   /* -1: not used */
        if (subs_of(g, subs) && subs[0] == goal) return g;   /* only the first of a list can be under way */
    }
    return 0;
}

static int same_attack(const attack_t* a, const attack_t* b)
{
    return a->count == b->count && a->flying == b->flying && a->spell == b->spell &&
           a->level[0].goal == b->level[0].goal && !memcmp(a->numbers, b->numbers, a->count * sizeof a->numbers[0]);
}

static kind_t* kind_of(uint32_t id, int add)
{
    kind_t* old = 0;                                         /* not seen for longest, and not the player's target */
    for (uint32_t i = 0; i < MAX_KINDS; i++) {
        kind_t* const k = &s_kinds[i];
        if (k->used && k->id == id) return k;
        if (k->used && (k->id == s_target_kind || k->id == s_forced_kind)) continue;
        if (!old || k->used < old->used) old = k;
    }
    if (!add) return 0;
    memset(old, 0, sizeof *old);
    old->id = id;
    old->used = ++s_attack_clock;
    return old;
}

static attack_t* attack_by_uid(kind_t* k, uint32_t uid)
{
    if (k && uid)
        for (uint32_t i = 0; i < KIND_ATTACKS; i++)
            if (k->attacks[i].uid == uid) return &k->attacks[i];
    return 0;
}

static mind_t* mind_of(uint32_t ai, uint32_t kind)
{
    mind_t* m = &s_minds[0];
    for (uint32_t i = 0; i < MAX_MINDS; i++) {
        if (s_minds[i].ai == ai) { m = &s_minds[i]; break; }
        if (s_minds[i].used < m->used) m = &s_minds[i];
    }
    if (m->ai != ai || m->kind != kind) {
        memset(m, 0, sizeof *m);
        m->ai = ai;
        m->kind = kind;
        m->spell = -1;
    }
    m->used = ++s_attack_clock;
    return m;
}

static float distance_now(des_plugin_ctx* ctx, uint32_t wrapper)
{
    uint64_t* const r = s_api->gpr(ctx);
    double* const f = s_api->fpr(ctx);
    uint64_t r_was[32];
    double f_was[32];
    memcpy(r_was, r, sizeof r_was);
    memcpy(f_was, f, sizeof f_was);
    r[1] -= 0x1000;
    r[3] = wrapper, r[4] = 0;                                /* 0: the enemy's target, so the player */
    s_ai_distance(ctx);
    const float d = (float)f[1];
    memcpy(r, r_was, sizeof r_was);
    memcpy(f, f_was, sizeof f_was);
    return d;
}

/* Notes what a goal has just lined up; 0 when there is no attack in it. */
static int note(des_plugin_ctx* ctx, mind_t* m, uint32_t wrapper, uint32_t goal, attack_t* a)
{
    memset(a, 0, sizeof *a);
    read_level(goal, &a->level[0]);
    a->levels = 1;
    int casts = 0;
    for (uint32_t i = 0; i < a->level[0].count; i++) {
        uint32_t n;
        if (a->count < MAX_NUMBERS && sub_number(&a->level[0].subs[i], &n)) {
            a->numbers[a->count++] = n;
            casts |= n == 6 || n == 21;
        }
    }
    if (!a->count) return 0;
    for (uint32_t g = goal; a->levels < MAX_LEVELS && (g = goal_around(m->ai, g)); a->levels++)
        read_level(g, &a->level[a->levels]);
    for (uint32_t l = 0; l < a->levels; l++)
        for (uint32_t i = 0; i < a->level[l].count; i++) {
            const uint32_t id = a->level[l].subs[i].id;
            if (l == 0 && is_attack_goal(id)) break;         /* what comes after the attack doesn't bring it nearer */
            a->approaches |= id == GOAL_APPROACH;
        }
    a->flying = call_game(ctx, s_ai_flying, m->ai, 0, 0) & 1;
    a->spell = casts ? m->spell : -1;
    a->distance = distance_now(ctx, wrapper);
    return 1;
}

static int add_goal(des_plugin_ctx* ctx, uint32_t goal, const sub_t* s)
{
    uint64_t* const r = s_api->gpr(ctx);
    double* const f = s_api->fpr(ctx);
    uint64_t r_was[32];
    double f_was[32];
    memcpy(r_was, r, sizeof r_was);
    memcpy(f_was, f, sizeof f_was);
    r[1] -= 0x1000;
    r[3] = goal, r[4] = s->id;
    f[1] = s->life;
    for (int k = 0; k < 8; k++) f[2 + k] = s->values[k];
    s_goal_add(ctx);
    const int added = (uint32_t)r[3] != 0;
    memcpy(r, r_was, sizeof r_was);
    memcpy(f, f_was, sizeof f_was);
    return added;
}

/* Swaps what the goal has lined up for its part of the attack. 0 when the goal has none in it. */
static int line_up(des_plugin_ctx* ctx, mind_t* m, const kind_t* k, const attack_t* a, uint32_t wrapper, uint32_t goal)
{
    const uint32_t id = rd(goal + GOAL_ID);
    uint32_t l = 0;
    while (l < a->levels && a->level[l].goal != id) l++;
    if (l == a->levels || (call_game(ctx, s_ai_flying, m->ai, 0, 0) & 1) != a->flying) return 0;
    call_game(ctx, s_goal_clear, goal, 0, 0);
    /* The attack was seen from nearer by, and nothing in it would bring the enemy to the player. */
    if (l == a->levels - 1 && !a->approaches && k->walks && a->distance >= 0.0f && distance_now(ctx, wrapper) > a->distance + 0.5f) {
        const sub_t walk = {GOAL_APPROACH, 10.0f, {0.0f, a->distance < 0.5f ? 0.5f : a->distance, 0.0f, 0.0f, -1.0f}};
        add_goal(ctx, goal, &walk);
    }
    for (uint32_t i = 0; i < a->level[l].count; i++) {
        const sub_t* const s = &a->level[l].subs[i];
        if (is_attack_goal(s->id) && s->id != 2109 && s->values[0] == 8.0f) continue;   /* one hand or two: it switches */
        if (!add_goal(ctx, goal, s)) break;
    }
    if (l == 0) {
        if (a->spell >= 0) call_game(ctx, s_ai_magic, m->ai, (uint32_t)a->spell, 0);
        m->forced = a->uid;
        m->pending = 0;
    }
    return 1;
}

/* What this enemy has to do, if anything. */
static attack_t* wanted_attack(const mind_t* m, kind_t* k)
{
    return s_mode != MODE_OFF && m->ai == s_target_ai && m->kind == s_forced_kind ? attack_by_uid(k, s_forced) : 0;
}

/* A script has just lined something up, and none of it has started. */
static void lined_up(des_plugin_ctx* ctx, uint32_t wrapper, uint32_t goal, int reaction)
{
    const uint32_t ai = rd(goal + GOAL_AI);
    if (!ai || (int32_t)rd(goal + GOAL_ID) < (int32_t)ENEMY_GOALS) return;
    static attack_t a;
    mind_t* const m = mind_of(ai, rd(ai + AI_KIND));
    kind_t* k = kind_of(m->kind, 0);
    const int attacks = note(ctx, m, wrapper, goal, &a);
    if (attacks && !k) k = kind_of(m->kind, 1);
    if (!k) return;
    for (uint32_t i = 0; i < a.level[0].count; i++) k->walks |= a.level[0].subs[i].id == GOAL_APPROACH;
    if (reaction) m->forced = m->pending = 0;                /* what was lined up before was cut short, not refused */
    attack_t* const wanted = wanted_attack(m, k);
    if (wanted && !(attacks && same_attack(wanted, &a)) && (attacks || !reaction)) {
        if (m->forced) {                                     /* the last one never started: let it do something else */
            m->forced = 0;
            m->misses++;
            m->skip = m->misses < 3 ? m->misses : 3;
        }
        if (m->skip && attacks) m->skip--;
        else if (!m->skip && line_up(ctx, m, k, wanted, wrapper, goal)) return;
    }
    if (attacks) {
        m->next = a;
        m->pending = 1;
        m->forced = 0;
    }
}

static void lua_activate(des_plugin_ctx* ctx)
{
    const uint32_t wrapper = (uint32_t)s_api->gpr(ctx)[4], goal = (uint32_t)s_api->gpr(ctx)[5] - GOAL_WRAPPER;
    s_lua_activate(ctx);
    if (s_shared) lined_up(ctx, wrapper, goal, 0);
}

static void lua_interupt(des_plugin_ctx* ctx)
{
    const uint32_t wrapper = (uint32_t)s_api->gpr(ctx)[4], goal = (uint32_t)s_api->gpr(ctx)[5] - GOAL_WRAPPER;
    s_lua_interupt(ctx);
    if (s_shared && (s_api->gpr(ctx)[3] & 0xFF)) lined_up(ctx, wrapper, goal, 1);
}

static void ai_magic(des_plugin_ctx* ctx)
{
    const uint32_t ai = (uint32_t)s_api->gpr(ctx)[3];
    const int32_t spell = (int32_t)s_api->gpr(ctx)[4];
    s_ai_magic(ctx);
    if (s_shared && ai) mind_of(ai, rd(ai + AI_KIND))->spell = spell;
}

/* The attack has started: it goes in the list of its kind, in place of the one not seen for longest. */
static void seen(mind_t* m)
{
    kind_t* const k = kind_of(m->kind, 1);
    attack_t* to = 0;
    for (uint32_t i = 0; i < KIND_ATTACKS && !to; i++)
        if (k->attacks[i].uid && same_attack(&k->attacks[i], &m->next)) to = &k->attacks[i];
    for (uint32_t i = 0; i < KIND_ATTACKS && !to; i++)
        if (!k->attacks[i].uid) to = &k->attacks[i];
    if (!to)
        for (uint32_t i = 0; i < KIND_ATTACKS; i++)
            if (k->attacks[i].uid != s_forced && (!to || k->attacks[i].used < to->used)) to = &k->attacks[i];
    const uint32_t uid = to->uid && same_attack(to, &m->next) ? to->uid : ++s_attack_uid;
    *to = m->next;
    to->uid = uid;
    to->used = k->used = ++s_attack_clock;
    k->last = uid;
    s_repeats += uid == s_forced;
    if (s_mode == MODE_NEXT && !s_forced && m->ai == s_target_ai) s_forced = uid, s_forced_kind = m->kind;
}

/* The AI of a character; 0 when it has none. */
static uint32_t ai_of(uint32_t chr)
{
    uint32_t ais;
    const uint32_t n = list_of(follow(PP_AI_MAN) + AI_LIST, 4, MAX_CHRS, &ais);
    for (uint32_t i = 0; chr && i < n; i++) {
        const uint32_t ai = rd(ais + i * 4);
        if (readable(ai, 0x300) && rd(ai + AI_CHR) == chr) return ai;
    }
    return 0;
}

/* Once a frame: what started, what the app wants, and what to tell it. */
static void attacks_frame(void)
{
    static uint32_t request, target;
    if (!s_lua_activate) return;
    volatile asked_t* const asked = (volatile asked_t*)((volatile uint32_t*)s_shared + SHARED_ASKED);
    volatile told_t* const told = (volatile told_t*)((volatile uint32_t*)s_shared + SHARED_TOLD);
    for (uint32_t i = 0; i < MAX_MINDS; i++) {
        mind_t* const m = &s_minds[i];
        if (!m->pending && !m->forced) continue;
        if (!readable(m->ai, 0x300) || rd(m->ai + AI_KIND) != m->kind) {
            m->pending = m->forced = 0;
            continue;
        }
        const uint32_t flags = rd(m->ai + AI_ATTACK);        /* asked for, started */
        if (!(flags >> 24) || !(flags >> 16 & 0xFF)) continue;
        if (m->pending) seen(m);
        if (m->forced) {
            kind_t* const k = kind_of(m->kind, 0);
            if (attack_by_uid(k, m->forced)) k->last = m->forced;
            m->misses = 0;
            s_repeats++;
        }
        m->pending = m->forced = 0;
    }

    const uint32_t chr = asked->target;
    if (chr && (chr != target || !s_target_ai)) {
        const uint32_t ai = ai_of(chr);
        if (ai) {
            target = chr;
            s_target_ai = ai;
            s_target_kind = rd(ai + AI_KIND);
        }
    } else if (s_target_ai && (!readable(s_target_ai, 0x300) || rd(s_target_ai + AI_CHR) != target ||
                               rd(s_target_ai + AI_KIND) != s_target_kind)) {
        s_target_ai = 0;                                     /* gone: its memory is used for something else */
    }
    kind_t* const k = kind_of(s_target_kind, 0);
    if (asked->request != request || asked->mode != s_mode) {
        request = asked->request;
        s_mode = asked->mode;
        s_choice = asked->choice;
        s_forced = 0;
        s_repeats = 0;
        for (uint32_t i = 0; i < MAX_MINDS; i++) s_minds[i].forced = s_minds[i].misses = s_minds[i].skip = 0;
        s_api->log("attacks", "wanted: %u, attack %u of enemy %u", s_mode, s_choice, s_target_kind);
    }
    if (s_mode == MODE_OFF) s_forced = 0;
    /* Another kind of enemy: the choice stays with the first one, unless it is the last attack or the next. */
    if (s_mode == MODE_LAST && k && s_target_ai && (!s_forced || s_forced_kind != s_target_kind))
        s_forced = k->last, s_forced_kind = s_target_kind;
    if (s_mode == MODE_NEXT && s_target_ai && s_forced_kind != s_target_kind) s_forced = 0;
    if (s_mode == MODE_CHOSEN && !s_forced && attack_by_uid(k, s_choice))
        s_forced = s_choice, s_forced_kind = s_target_kind;

    const mind_t* mind = 0;
    for (uint32_t i = 0; s_target_ai && i < MAX_MINDS; i++) if (s_minds[i].ai == s_target_ai) mind = &s_minds[i];
    told->turn++;
    __sync_synchronize();
    told->kind = s_target_kind;
    told->last = k ? k->last : 0;
    told->forced = s_forced_kind == s_target_kind ? s_forced : 0;
    told->repeats = s_repeats;
    told->state = s_mode == MODE_OFF ? STATE_NONE : !told->forced ? STATE_WAITING :
                  mind && mind->misses ? STATE_MISSING : STATE_REPEATING;
    uint32_t n = 0;
    for (uint32_t i = 0; k && i < KIND_ATTACKS; i++) {
        const attack_t* const a = &k->attacks[i];
        if (!a->uid) continue;
        told->attacks[n].uid = a->uid;
        told->attacks[n].count = a->count | a->flying << 8 | (uint32_t)(a->spell + 1) << 16;
        for (uint32_t j = 0; j < MAX_NUMBERS; j++) told->attacks[n].numbers[j] = a->numbers[j];
        n++;
    }
    told->count = n;
    __sync_synchronize();
    told->turn++;
}

static void attacks_init(void)
{
    const des_game_fn activate = s_api->find(FN_LUA_ACTIVATE), interupt = s_api->find(FN_LUA_INTERUPT);
    const des_game_fn magic = s_api->find(FN_AI_MAGIC);
    s_goal_clear = s_api->find(FN_GOAL_CLEAR);
    s_goal_add = s_api->find(FN_GOAL_ADD);
    s_ai_flying = s_api->find(FN_AI_FLYING);
    s_ai_distance = s_api->find(FN_AI_DISTANCE);
    if (!activate || !interupt || !magic || !s_goal_clear || !s_goal_add || !s_ai_flying || !s_ai_distance ||
        s_api->hook(magic, ai_magic, &s_ai_magic) != 0 || s_api->hook(interupt, lua_interupt, &s_lua_interupt) != 0 ||
        s_api->hook(activate, lua_activate, &s_lua_activate) != 0) {
        s_lua_activate = 0;
        s_api->log("attacks", "the enemies' decisions were not found: attacks can't be repeated");
        return;
    }
    if (s_shared) ((volatile told_t*)((volatile uint32_t*)s_shared + SHARED_TOLD))->works = 2;
}
