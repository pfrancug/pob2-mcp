# Rankings

[← All tools](../tools.md) · [Setup and build library](setup.md) · [The open build](build.md) · [Compare and check](compare.md) · **Rankings** · [Optimise and plan](optimise.md) · [Game data](game-data.md)

Rank passives, supports, anoints, runes, Spirit skills, items, mods and timeless jewels by DPS, life or a weighted goal.

## Rankings (no build is changed)

Built on `evaluate_many`: every candidate is measured on its own against the build as it
is, by PoB's fast calculator, in a hidden PoB. Nothing is changed or saved. `build` names a saved build
to rank without opening it.

| Tool | Does |
|---|---|
| `rank_passives(metric="CombinedDPS", max_path_cost=3, types=None, fields=None, config=None, rank_by="gain", limit=15, verify=5, goals=None, limits=None, weapon_set=0, expected_build="", build="")` | Unallocated passives within `max_path_cost` points, each measured with its whole path. `types` are any of Notable, Keystone, Normal (default Notable and Keystone). `rank_by` is `gain` (largest change) or `per_point` (change per point spent). Each row: node, type, points, `allocate` (the path ids, ready for an `allocate` change), the metric's `gain` and `gain_percent`, and every reported stat that moved. Every candidate is measured, however many there are (about 5 ms each). `weapon_set` 1-3 measures each passive taken into that weapon set (it counts only while that set is in use); rows then carry `weapon_set` for the `allocate` change. |
| `rank_supports(group, metric="CombinedDPS", fields=None, config=None, query="", limit=15, verify=5, goals=None, limits=None, rank_by="gain", spirit_free=None, expected_build="", build="")` | Every support gem PoB knows, added on its own to a socket group (1-based, as `get_build` lists them), best first. Supports that change nothing (they do not fit the skill) are left out. `query` narrows by name or tag. This ranks additions; for a swap use `evaluate_many` with a `gems` change. A support that reserves Spirit also has `spirit` (how much, by PoB) and `per_spirit` (the gain per Spirit); `rank_by="per_spirit"` lists only those, best per Spirit first. `fits` says whether the free Spirit is enough: PoB's, or `spirit_free`, the free Spirit the game shows. `not_counted_by_pob` names supports whose effect PoB leaves out, so their gain says nothing. |
| `rank_spirit(metric="CombinedDPS", query="", fields=None, config=None, limit=15, verify=5, goals=None, limits=None, spirit_free=None, expected_build="", build="")` | What each skill that reserves Spirit gives per Spirit. `in_build`: the build's own skill groups that reserve Spirit (all but the main one), each taken out on its own, with `worth` as in `rank_items`. `new`: every skill PoB knows that reserves Spirit and is not in the build, each added in a group of its own without supports at the highest level the character can use, with `gain` and `fits` (false when it needs more than the free Spirit, `spirit_free`). Rows have `spirit` (what PoB reserves for it) and `per_spirit`, best first, so the end of `in_build` against the top of `new` shows a possible swap. `query` narrows the new skills by name or tag. The numbers are the main skill's and the character's: a skill that only deals its own damage, or needs a choice first (a spectre, a curse for Blasphemy), shows no gain and is only counted (`new_without_gain`), and what a group gives a party is not counted. `limit` and `verify` count for each list. `spirit_free` takes the free Spirit the game shows when it differs from PoB's (banners in Enduring Legacy), and `fits` then goes by it. `not_counted_by_pob` as `rank_supports`. |
| `rank_anoints(metric="CombinedDPS", slot="Amulet", query="", nodes=None, fields=None, config=None, limit=15, verify=5, goals=None, limits=None, expected_build="", build="")` | Anoints the item in `slot` with each candidate notable in turn (replacing its current anoint) and ranks them, best first. Candidates are the notables PoB's own Anoint button offers, minus allocated ones and the current anoint; each row has the notable, its stats, the emotions it needs (`recipe`, when PoB knows them), `gain`, `gain_percent` and the other stats that moved. When PoB has no anoint list for the build's passive tree version, every unallocated notable is a candidate and the answer says so (`anoint_list: false`, plus a `note`): check in game that a pick can be anointed. `query` narrows by name or stat text (`"life"`, `"cold"`); `nodes` measures only the notables you name (names or ids). Every candidate is measured (about 10 ms each; 1000 notables take about 11 s). Anoints that change nothing are left out. |
| `rank_runes(slot, metric="CombinedDPS", socket=0, query="", fields=None, config=None, limit=15, verify=5, goals=None, limits=None, expected_build="", build="")` | Puts each rune, soul core and idol PoB offers for the item in `slot` into one socket and ranks them, best first. `socket` picks which (1-based; 0 is the first empty one, else the first whose rune can be taken out); `replaces` names what it holds now, so gains are against keeping it. Each row has the rune, its type, its mod lines, `gain`, `gain_percent`, the other stats that moved, and `limit` when PoB limits how many you may wear. Runes above the character's level (`too_high`) and limited ones already worn (`at_limit`) are listed apart. `query` narrows by name or mod text; runes that change nothing are left out. Nothing is changed. `verify` as in `rank_items`. |
| `rank_items(metric="CombinedDPS", slots=None, fields=None, config=None, limit=0, verify=5, goals=None, limits=None, expected_build="", build="")` | What each equipped item is worth. The item in every slot (or in `slots`, e.g. `["Helmet", "Ring 1"]`) is taken off on its own and PoB's numbers are compared with the build as it is now. Each row has the slot, the item, `worth` (how much of `metric` the build loses without it; negative when the build is better off without it), `worth_percent` and `without` (every reported stat that moves). Largest worth first. Try `TotalEHP` or `Life` for defensive items: an item can be worth nothing for damage. No build is changed. `verify` re-checks the biggest N with PoB's full calculation. Jewels on the passive tree are slots too (`Jewel <passive id>`). |
| `rank_item_mods(slot, metric="CombinedDPS", fields=None, config=None, verify=5, goals=None, limits=None, expected_build="", build="")` | Which mods on one item matter. Each implicit and explicit line of the item in `slot` is left off on its own and PoB's numbers are compared with the build as it is now. Each row has the mod, whether it is implicit or explicit, `worth` and `without`, largest first; a line worth 0 does nothing for `metric`, so expensive mods that do little stand out. No build is changed. `verify` as in `rank_items`. |
| `rank_allocated(metric="CombinedDPS", types=None, fields=None, config=None, limit=20, verify=5, goals=None, limits=None, expected_build="", build="")` | What each allocated passive is worth, to find wasted points. Every allocated Notable, Keystone and Normal passive (or those in `types`) is removed on its own, together with any passives that would lose their connection to the tree (`also_removed`), and PoB's numbers are compared with the build as it is now. Each row has the passive, its stats, `worth`, `worth_percent` and `without`. Least valuable first, so the weakest points come first. Judge by more than one stat: a passive worth 0 for damage may carry your life or resistances (see `without`, or run it again with another `metric`). No build is changed. `verify` re-checks the least valuable N. Quest reward passives cost no point and are left out. A worth of 0 only means PoB's reported stats do not move: what a passive gives allies, or an effect PoB does not count, does not show. |
| `rank_timeless(metric="TotalEHP", jewel="", socket=0, max_path_cost=0, outcomes=None, fields=None, config=None, limit=10, goals=None, limits=None, expected_build="", build="")` | Which timeless jewel (Heroic Tragedy, Undying Hate) to look for. See [Timeless jewels](#timeless-jewels). |

`metric` is any PoB stat name (`CombinedDPS`, `TotalEHP`, `Life`, `EnergyShield`, ...).
`FullDPS` adds up every skill marked "Include in Full DPS" in PoB; it takes longer to
measure, as PoB calculates each of those skills.
`fields` and `config` work as in `evaluate_many`. Before answering, the best `verify`
rows (default 5, never more than `limit`; 0 turns it off) are re-checked with PoB's full
calculation, as `evaluate_many`'s `verify` does: each has `verified` with the full `gain`
(or `worth`), so the fast and the full number are always side by side, also when they agree.
`verification` sums it up.

### Timeless jewels

The number on a timeless jewel decides which notables it gives. Path of Building has no table for
that, so `rank_timeless` cannot name a number or say how likely a notable is. It answers what PoB can
calculate: which jewel and name, in which socket, and which notables to look for.

It puts every timeless jewel PoB knows into each allocated jewel socket in turn, in place of the jewel
there (`replaces`). `jewel` keeps to one jewel or name (`"Undying Hate"`, `"Kurgal"`), `socket` to one
socket (its passive id, also an unallocated one). `max_path_cost` also tries sockets that many points
away; those results have `points`, `allocate` and `path_alone` (the path without the jewel). Only one
of these jewels can be worn, so one you wear elsewhere is taken out (`also_takes_out`).

Each result has:

- `names`: the names that give the same here. A name only matters for a keystone you have in the radius.
- `keystones`, `small_passives`, `notables`: what the jewel reaches of the passives you have.
- `with_notables_kept`: PoB's own view. It changes keystones and small passives and leaves the notables
  as they are; in the game the jewel changes them.
- `if_notables_give_nothing`: the same without anything from those notables.
- `best_found`: the best mix found for your notables (`null`: none helps), `verified` with PoB's full
  calculation. It is a search, not a jewel known to exist. Below 0 the jewel is not worth it here.
- `possible_notables`: what one of each notable adds, best first. These are the ones to look for.

To measure a jewel you have seen, look in the game at what your notables become and give that as
`outcomes`, with `jewel`: `{"Your Notable": "New Notable"}`. The answer has it as `as_seen`.

`limit` is the number of results and of notables in each. `not_counted_by_pob` lists notables with
lines PoB cannot read, so what they add is too low. What a jewel gives allies is not counted. PoB
cannot save the changed notables in a build.

### Goals and limits

Every ranking tool and `evaluate_many` take two optional arguments for when one stat is
not the whole story ("most damage, but keep resistances capped and lose at most 5% EHP").
Without them, everything works as described above.

`goals` replaces `metric` with a weighted score: `{"CombinedDPS": 1, "TotalEHP": 0.5}`.
Each goal stat's percent change against the build as it is now is multiplied by its
weight and summed, so stats of very different sizes can be weighed together (+10% DPS
and -4% EHP at weight 0.5 score 8). A negative weight means less is better
(`{"ManaCost": -1}`).

`{"mapping": 1}` is a ready-made goal for clearing maps: `CombinedDPS` (weight 1),
`AreaOfEffectRadiusMetres` (1), `ProjectileCount` (0.25), `ChainMax` (0.1) and
`EffectiveMovementSpeedMod` (2), all for the main skill. A stat the build does not have, or
has at 0, is left out and listed under `objective.left_out`, so a change that only adds a
first chain or projectile type does not score for it. Its number multiplies every weight,
other goals can be added beside it, and a stat you name yourself replaces the preset's
weight. Pierce is not part of it, because PoB counts "all targets" as 100; add
`PierceCount` as a goal or a limit when it matters.

Rows then carry `score` instead of `gain` (`rank_passives` also
`score_per_point`; with `rank_by="per_point"` rows sort by it), and in `rank_items`,
`rank_item_mods` and `rank_allocated` `worth` is the score lost without the thing. A
goal stat must be one PoB reports for the build and not 0.

`limits` are conditions a change must keep, a list of:

| Limit | Meaning |
|---|---|
| `{"stat": "Life", "at_least": 4000}` | The stat must stay at or above the value. `at_most` for an upper bound. The bound may be another PoB stat name (`{"stat": "ManaCost", "at_most": "Mana"}`). |
| `{"stat": "TotalEHP", "max_drop_percent": 5}` | The stat may fall at most this many percent below the build's current value. `max_drop` for an amount instead. |
| `{"capped": "elemental"}` | Fire, cold and lightning resistance stay at their cap (PoB's own "missing resistance" figure stays 0). `"all"` adds chaos; a list such as `["Fire", "Cold"]` picks elements. |

A limit the build already breaks (for example fire resistance 6% under the cap) only
asks that a change does not make it worse; the answer lists those under
`objective.already_broken`. The answer's `objective` repeats the goals and limits in
words.

In `evaluate_many`, `rank_passives`, `rank_supports` and `rank_anoints`, each row gets
`meets_limits`; a row that breaks a limit lists what and by how much under `breaks`
(`value` and the `needed` value) and comes after every row that keeps them. Only rows
that keep the limits are re-checked with the full calculation. In `rank_items` and
`rank_item_mods`, an item or mod whose removal would break a limit is
`needed_for_limits` (with `removing_breaks`) and comes first. In `rank_allocated` such
a passive comes last, so the passives at the top are the ones you can take out without
breaking anything. A re-checked row has its full `score` and
limit check (or `worth` and `needed_for_limits`) under `verified`.
