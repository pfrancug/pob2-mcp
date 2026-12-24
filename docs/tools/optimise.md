# Optimise and plan

[← All tools](../tools.md) · [Setup and build library](setup.md) · [The open build](build.md) · [Compare and check](compare.md) · [Rankings](rankings.md) · **Optimise and plan** · [Game data](game-data.md)

Optimise the tree or the whole build, plan leveling, and play support.

## Optimise the passive tree (changes nothing unless `apply` is set)

| Tool | Does |
|---|---|
| `optimize_tree(metric="CombinedDPS", goals=None, limits=None, points=None, respec=0, require=None, avoid=None, keep=None, max_path_cost=None, types=None, candidates=3, fields=None, apply=0, max_seconds=120, expected_build="", quest_points=None, keep_requirements=true, spirit_free=None, build="")` | Finds a better passive tree and returns the best few, each with a change list ready for `edit_build`. Every passive within `max_path_cost` points is measured with its whole path; the path with the best gain per point that keeps the `limits` is allocated in a hidden copy, and the search repeats until the points run out or nothing gains. By default it searches with paths of up to 4 points, then, while time is left, again with up to 8, and puts the better tree first; a number (1 to 10) searches with that length only. With many points to spend, a higher `max_seconds` gives the second search time to finish. `points` is how many more points the tree may use than now (default: the unspent points PoB counts; more plans ahead). PoB assumes every quest point is done: `quest_points` is how many passive points from quests the character really has, and `points.assumed` in the answer says what was counted. With `respec` (a number of points) it also takes back weak allocated passives, with any passive that would lose its connection, and spends the points elsewhere while that gains. `require` lists passives the tree must have (their paths come first and count against `points`), `avoid` passives never to take (every passive of that name), `keep` allocated passives a respec must leave. `types` limits what a step aims for and a respec may take back (default Normal, Notable, Keystone). Quest reward passives are never taken or taken back (they are free; `build_warnings` lists the ones missing). The configuration is never changed. `apply` is a result rank (1 = the best): that result is put into the open build right away, as `edit_build` would (not saved, one `undo_edit` step), and PoB's numbers before and after come back under `applied`. If the open build was changed, or another one opened, during the search, nothing is applied. With `build` that build's file is changed instead: written at once, with a backup and an undo step (`undo_edit` with `build`); refused while it is open in PoB. Default 0 changes nothing. `spirit_free` is the free Spirit the game shows; Spirit is then kept by the game's number. `points.level` and `points.quest_points` are the level and quest points that count assumes, and `ingame_disagrees` lists recorded in-game results that PoB's numbers get wrong. `stopped_early` says the time was up before the search was done, so "nothing found" does not mean there is nothing. |

`metric`, `goals` and `limits` work as in the ranking tools. Each further candidate starts
from a different first notable or keystone, so the answer offers different trees (with
only `respec` and no points to spend there is one). Every tree is then checked with PoB's
full calculation of the build with its change list applied, the same numbers `edit_build`
reports; a tree that comes out worse loses its last steps until it is better
(`dropped_steps`), and a tree that is not better or breaks a limit is left out.

**Only results PoB allows.** Both optimisers check every step, and every finished result,
against PoB's own "Warnings": too many gem groups or passive points, more than one of a
lineage support, an unmet Strength, Dexterity or Intelligence requirement, Spirit below
zero, a skill you cannot pay for, jewel and socket limits. Two supports of the same family
on one skill count as a problem too, because PoB silently uses only one of them. A step that
adds such a problem, or makes one worse, is not taken and is listed under `not_allowed` with
the reason. `already_flagged` is what PoB flags about the build as it is now; that does not
stop the search. `keep_requirements=false` lets attribute and Spirit problems through; they
are then listed in the result's `pob_notices`.

A change for which PoB gives an infinite damage per second (it does for some summoned
minions) is left out, and `infinite_damage` says so.

Weapon-set points are used too. PoB counts a passive in a weapon set for that set only, and
the points spent are those of the fullest set. So a set with fewer passives than another
takes more for no point at all, and one point pays for a passive in each of two sets. The
search takes the free ones first and tries the best paths of two sets as a pair. These
steps say `weapon_set` (or `weapon_sets` for a pair), and their `allocate` changes carry the
`weapon_set`. `points.weapon_sets` shows the most a set may hold (`max`), what each has
`used` and how many more each takes for free (`free_now`).

Each result has `changes` (deallocate, allocate and the attribute chosen for each new
Attribute passive: pass it to `edit_build` as is), `points` (net points it uses), `gain`
and `gain_percent` (or `score` with goals) from PoB's full calculation, `fast_gain` (or
`fast_score`) from the fast one for comparison, `change` (every stat that moved, before and
after), `stats` (all reported stats after), `steps` in the order the search took them
(`take`, `points`, and `give_up` for a respec swap) and `taken_back` (passives it
removes). The answer also has `base`, `points` (`available`, `unspent_now`, `respec`) and
`trials`. The search stops after `max_seconds` and says so (`stopped_early`); a larger
respec takes about 20 to 40 s, a few points about 10 s. Apply a result
with `edit_build`, then `get_stats` to confirm; `undo_edit` puts it back.

The search and the final checks run in hidden copies of Path of Building; the open one only gives a
copy of the build, so you can go on using it. `build` searches a saved build without opening it. The
search uses up to six copies at once. They run your installed PoB's own files, only read them, and
close when the search ends; `hidden_copies` in the answer is how many were used. When the extra copies
cannot be used, give other numbers, or stop on the way, the search goes on in one PoB and
`slower_because` says why. With little free memory fewer copies start, or none. The environment
variable `POB2_MCP_WORKERS` sets the number (0: no hidden copies at all).

## Optimise the whole build (changes nothing unless `apply` is set)

| Tool | Does |
|---|---|
| `optimize_build(metric="CombinedDPS", goals=None, limits=None, parts=None, points=None, respec=0, require=None, avoid=None, keep=None, max_path_cost=4, types=None, groups=None, slots=None, keep_requirements=true, protect_defences=true, exclude=None, candidates=3, fields=None, apply=0, craft_roll=None, max_seconds=180, expected_build="", quest_points=None, spirit_free=None, build="")` | Improves passives, support gems and items together, one swap at a time, and returns the best few builds, each with one change list ready for `edit_build`. `parts` picks what it may change (default all): `passives` (spend points, or move them with `respec`, as `optimize_tree`), `gems` (replace one support in a socket group with another; groups keep their size, a support the build already uses is not offered again, nor one of the same family as another support in the group), `uniques` (a unique item PoB knows in the helmet, body armour, gloves, boots, belt, amulet or ring slots; uniques above the character's level are skipped), `anoints` (an amulet anoint PoB's Anoint button offers), `spares` (an item the build stores but does not wear, in each slot PoB lets it go, weapons included; items above the character's level are skipped; the change is an `equip` by item id, so the item it replaces stays stored) and `crafts` (one more mod on a worn magic or rare item that is not corrupted: each mod group PoB's affix list allows on that base, at the best tier the item level and character level allow, stats the item already has left out; one craft per item). When PoB does not know which of an item's mods are prefixes or suffixes, a craft step says `check_open_affix`: check in game that the item has room. `craft_roll` is where a crafted mod rolls in its range, 0 (lowest) to 1 (highest); default PoB's own default affix quality setting. `groups` limits which socket groups' supports may change, `slots` which item slots get uniques, spares and crafts, `exclude` names supports and uniques never to suggest (lineage supports or uniques you cannot get). `points`, `respec`, `require`, `avoid`, `keep`, `max_path_cost`, `types` and `quest_points` work as in `optimize_tree`; weapon-set points are used the same way; with no unspent points, no free room in a weapon set and no `respec` the tree is left alone. The configuration is never changed. `apply` is a result rank (1 = the best): that result is put into the open build right away, as `edit_build` would (not saved, one `undo_edit` step), and PoB's numbers before and after come back under `applied`. If the open build was changed, or another one opened, during the search, nothing is applied. With `build` that build's file is changed instead: written at once, with a backup and an undo step (`undo_edit` with `build`); refused while it is open in PoB. Default 0 changes nothing. `spirit_free` as `optimize_tree`. Measuring the candidates takes at most half of `max_seconds`; `stopped_early` says how many of each kind were not measured. |

`metric`, `goals` and `limits` work as in the ranking tools. Two sets of limits are on by
default: `keep_requirements` keeps Strength, Dexterity and Intelligence at what the gems
and items need and Spirit not over-reserved; `protect_defences` keeps elemental
resistances capped and TotalEHP from dropping more than 10%, so a damage search does not
trade the build's defences for damage. A limit the build already breaks (a resistance
below its cap now) only may not get worse. Turn either off to search on your own
`limits` alone; they are listed under `objective`.

First every candidate is measured once against the build as it is (each support added to
each group, each unique in each slot, each anoint) and the best few of each are kept.
Then the search makes the gem or item swap with the largest gain that keeps the limits,
one at a time, until none gains; then the passive search spends the points; then gems and
items again. Each further candidate does without the biggest swap of every earlier one
(`without`), so it is a real alternative rather than the same build in another order.
Every build is then checked with PoB's full calculation of the build with its change list
applied; one that comes out worse loses its last steps until it is better
(`dropped_steps`), and one that is not better or breaks a limit is left out.

Each result has `changes` (deallocate, allocate, attributes, `replace_gem` and `item`
changes: pass it to `edit_build` as is), `points`, `gain` and `gain_percent` (or `score`
with goals; `fast_gain` or `fast_score` is the fast calculator's figure), `change` (every stat that moved, before and after), `stats`, `steps` in the
order the search took them (`part` gem with `replace` and `with`; unique, anoint, spare or
craft with `slot`, `item` and `replaces`, a spare also with `item_id`, a craft also with
`mod` and `affix`; or passive with `take`), `taken_back` and, for later candidates,
`without`. The answer also has `base`, `measured` (how many supports, uniques, anoints,
spares and crafts were tried, and all trials), `craft_roll` when crafts were tried, `points`, `notes` (a part that could not be
searched, and why) and `stopped_early` when the time ran out. A level 66 build with two
socket groups takes about 2 minutes for three candidates. Apply a result with
`edit_build`, then `get_stats` to confirm; `undo_edit` puts it back.

## Leveling plan (no build is changed)

| Tool | Does |
|---|---|
| `leveling_plan(metric="CombinedDPS", goals=None, checkpoints=None, gems=true, items=true, fields=None, max_seconds=180, item_sets=None, trials=None, expected_build="", build="")` | The order to take a build's passives in while leveling, the character level PoB says each step needs, and PoB's numbers at earlier levels. Class start, weapon-set and quest reward passives are not ordered; they stay as in the build at every checkpoint, and so do ascendancy passives unless `trials` is given. `metric` or weighted `goals` (as in the ranking tools) decide what a passive is worth. `checkpoints` are the character levels to show (default 10, 20, ... 90; those below the build's level, plus its level). `gems=true` puts each gem at the highest of its levels (up to the build's own) the character can use at a checkpoint and switches off a gem whose level 1 needs more; `items=true` takes off items that need a higher level (without a weapon a weapon skill shows little or no damage, and the checkpoint says so); `items=false` keeps the build's gear. `item_sets` names leveling gear: item sets of the build by the level they are worn from. `trials` are the character levels at which the ascendancy trials are done. `fields` are the stats per checkpoint. |

How the order is found: in a hidden copy the finished tree is taken apart, each time
removing the branch that loses least per point (an end passive and the travel passives
only it needs, whole or cut short), measured with PoB's fast calculator. Read backwards,
that is the order to allocate: the branch worth most per point first, each from the tree
outwards, so every step keeps the tree connected. Passives that cost a point but give the
metric nothing still appear when something worth more lies behind them.

Each checkpoint has its own order. It starts from the tree of the next higher checkpoint,
puts the build at the checkpoint's level with the gems and gear the character can use
there, and takes branches out until PoB's own "Required Level" (the one in its top bar,
with quest points per act and extra points) is low enough. A branch the character can only
pay for in part is started, so a checkpoint has no points left over. So the passives you take between
level 20 and 30 are the ones worth most with level 20 gear, and nothing is ever refunded.
When that gear does no damage, because the weapon needs a higher level, the passives
cannot be told apart; the checkpoint is then measured with all of its items on, and if
that is not enough with the build's own items and gem levels. `ordered_with` says which was used. The
checkpoint's `stats` always come from PoB's full calculation with the gear and gems of that
level.

To plan with real leveling gear, make an item set for it in the build (PoB's Items tab, or
`manage_set`) and pass `item_sets`, for example `{"1": "Act 1", "33": "Act 4", "65": "Endgame"}`
(names or ids from `list_sets`). Each checkpoint wears the set with the highest level it has
reached, both for its order and its `stats`, and its `item_set` names it. Checkpoints before
the first set wear the build's active set, and so does the build's own level.

PoB has no levels for the ascendancy trials, so without `trials` the ascendancy passives stay
in the build at every checkpoint and lower levels look too strong. Give the character level
you do each trial at, in order, for example `[24, 40, 62, 78]`; each gives two points. A
checkpoint then has only the points earned by its level, and `ascendancy_order` lists the
passives to take after each trial (`trial`, `trial_level`, `passives`,
`ascendancy_points`), found the same way as the main order. The build's own level always
has all of its ascendancy passives.

Returns `order` (each step: `passives`, `required_level`, `points_used`, `measured_at`, the
checkpoint level it was measured at, and `gain_per_point`, or `score_per_point` with goals;
gains measured at different levels cannot be compared), `checkpoints` (`level`, `steps`, `points_used`, `new_passives` since the last
checkpoint, `stats`, `gems_lowered`, `gems_off`, `items_off`, `ordered_with`, `item_set`, `new_ascendancy` and a `note` when the weapon
is off), `gems` (per gem: `usable_from`, the level its level 1 needs, and
`build_level_from`, the level its build level needs), `items` (each item's level
requirement), `kept` (passives not ordered), `taken_first` (passives that passives which
stay depend on, taken before step 1) and `notes`. Weapon-set passives and
the path to them stay at every checkpoint, so a low checkpoint of such a build can show more
passives than the character has; a note says when. Expect half a minute to a minute and a
half; more checkpoints and passives take longer.

## Party play (support builds and the Party tab)

| Tool | Does |
|---|---|
| `party_export(build="open", expected_build="")` | What a build gives its party, as PoB exports a support character ("Export Support" in the Import/Export tab): `buffs` (each aura, curse, mark, warcry and link skill with PoB's effect as a percent), `curse_limit`, and `sections`, the text PoB writes for each part (party member stats, auras, curses, warcries, link skills, enemy conditions and enemy modifiers). `build` is "open", a path in PoB's build folder, or a build code or link. Nothing is changed. `not_modelled` lists what the build uses that PoB does not (fully) pass to the party. `curse_limit` is PoB's curse limit for the enemy and includes the mark. |
| `party_apply(support="", apply=false, clear=false, fields=None, expected_build="", build="")` | Puts a support build into the Party tab of a build (the open one, or `build`) and shows PoB's numbers before and after (its full calculation, Party tab effects included). `support` is a path in PoB's build folder, or a build code or link; what it gives replaces whatever the Party tab imported before, like PoB's Party tab import with "All" and Append off. `clear=true` empties the Party tab instead. `apply=false` (default) only measures on a hidden copy; `apply=true` puts it into the open build (not saved) with one `undo_edit` step; refused when the build was changed since it was measured. With `build` that build's file is changed instead: written at once, with a backup and an undo step; refused while it is open in PoB. Returns `buffs`, `party_before` and `party_after` (the Party tab's sections) and `stats`. `support_notes` says the same for the support build. `curses` are the curses that count on the enemy and `curses_not_used` those of the support PoB leaves out. |
| `rank_party(support, options=None, carry="open", leave_out=false, curse_limit=None, metric="CombinedDPS", goals=None, limits=None, fields=None, max_seconds=120, expected_build="")` | Ranks changes to a support build by what they do for the carry it plays with. `support` and `carry` are each "open", a path in PoB's build folder, or a build code or link. `options` is `{"option name": [changes]}` with changes to the support in the shapes of `edit_build` (at most 100). `leave_out=true` also shows what each single effect the support gives is worth to the carry. Runs in a hidden PoB; `build` in the answer names the carry. No build is changed. |

An option of `rank_party` can also be an object with any of `changes`, `leave_out` (names of
effects the support then does not give, such as `["Enfeeble"]`, or `"Curse: Enfeeble"` when
two kinds share a name), `support` (another support build to try instead) and `curse_limit`
(for this option only). `metric`, `goals` and `limits` are the carry's and work as in the
ranking tools. The support replaces whatever the carry's Party tab holds, as `party_apply`
does. Every number is PoB's full calculation.

The answer has `base` (the carry with the support as it is), `without_support` (how the
carry's numbers change with no support at all) and `options`, best first. Each has `gain`
and `gain_percent` (or `score` with goals), `change` (every carry stat that moved),
`party_change` (what the support gives differently; empty when the change does not reach the
carry), `support_change` (the support's own Life, EnergyShield, TotalEHP and Spirit) and
`support_problems` (what PoB flags about the changed support, such as Spirit below zero;
these options come last). With `leave_out`, `effects` lists each aura, buff, curse, warcry,
link, enemy condition and enemy modifier with its `worth`: what the carry loses without it.
Below 0 means the carry is better off without it. Effects that change nothing are only named,
in `effects_without_change`. `leave_out` only removes the effect: the Spirit or gem slot it
would free on the support is not used for anything else.

When PoB gets the support's banners wrong (see [Banners](compare.md#banners)), the carry is
measured a second time with them as strong as in game: `banners_in_game` has that base, and
each option and effect an `in_game` part. The order follows PoB's own numbers. The carry's own
banners are not corrected.

**Curse limit.** PoB allows as many curses on the enemy as the carry's own curse limit, also
when the support brings them. The carry's own curses go first, and PoB picks among the
support's in no fixed order, so two calls can differ. `curses` shows which ones landed and
`curses_not_used` which did not, with a `curse_note`. `curse_limit` sets the limit for the
measurement: a number, or "support" for the higher of the two builds' limits.
