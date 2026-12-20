# MCP tools

Every tool returns a JSON object. A failure is `{"error": "..."}` with the reason in
plain words, never an exception and never an estimated number.

**Version guard:** tools that change a build or a file refuse (and change nothing) when
PoB was updated since the hooks were set up, or when PoB still runs an older bridge than
the one installed; the message says to call `pob_inject` / `pob_restart`. Numbers come from
Path of Building (`"source": "Path of Building"`); PoB's "no limit" (infinity) comes
back as `null`.

## Control

| Tool | Does |
|---|---|
| `pob_status` | Hooks injected? PoB running? Bridge answering, switched on, clients, last command. Says what to do when something is missing. If a PoB update replaced `Main.lua`, it puts the hooks back by itself (never after a deliberate detach) and says PoB needs a restart. |
| `pob_inject` | Adds or repairs the hook block in PoB's `Modules/Main.lua` (a backup copy is kept). Needs a PoB restart. |
| `pob_detach` | Removes only our lines. Needs a PoB restart. |
| `pob_start` | Starts PoB if it is closed and waits for the bridge. |
| `pob_stop(force=false)` | Closes PoB like its close button. If PoB stays open (it asks about unsaved work), it is left open unless `force=true`, which kills it and loses unsaved work. |
| `pob_restart(force=false)` | Stop, then start. |
| `pob_version(check_latest=true)` | Installed version, version the hooks were applied to, latest GitHub release, whether a staged update is real or only our hook. |
| `bridge_switch(on)` | Off: PoB stays open, the bridge refuses everything but status and the switch. Same as the switch in the pob2-mcp window. |

## Library (PoB's build folder)

Paths are relative to PoB's build folder (`Documents/Path of Building (PoE2)/Builds/`
by default), with or without `.xml`; `..` is refused. PoB does the work, the same way
its own build list does.

| Tool | Does |
|---|---|
| `list_builds(folder="", recursive=true)` | Builds and folders with modification times, and which file is open. |
| `open_build(path, discard_unsaved=false)` | Opens a saved build. Refuses when the open build has unsaved changes. |
| `new_build(name, xml="", discard_unsaved=false)` | Opens a new empty build, or one from build XML. Unsaved until `save_build_as`. |
| `save_build_as(path, overwrite=false)` | Saves the open build under a new path; creates folders; refuses to overwrite another build unless `overwrite=true`, which copies the old file to the backups first. |
| `move_build(path, to)` | Renames or moves a saved build. |
| `delete_build(path, confirm=false)` | Deletes a build file after copying it to the backups (`~/.pob2-mcp/backups`). Ask the user, then `confirm=true`. |
| `create_folder(path)` / `delete_folder(path, confirm=false)` | Folder delete only works on empty folders. |

## The open build

| Tool | Does |
|---|---|
| `get_build` | File, name, class, ascendancy, level, unsaved flag, skill groups with gems, item per slot, passive count. |
| `get_build_xml` | The XML PoB would save. |
| `get_item(slot)` | Full item text in a slot, ready to edit and pass back. |
| `get_stats(fields=None, xml="", skills=true)` | PoB's output for the open build or for the XML given. Default is a headline set (damage, life, energy shield, effective health, resistances, attributes, ...); `["*"]` returns every key. `skills` adds `skills`: one entry per skill group with its main skill, whether it is enabled and the main one, and PoB's own numbers for that skill (damage, combined damage, hit, speed, crit, hit chance, costs; `fields` picks other keys). |
| `edit_build(changes, save=false)` | Applies changes to the open build in PoB, returns what changed and PoB's numbers before and after. Not written to disk unless `save=true`. |
| `undo_edit` | Puts the open build back as it was before the last `edit_build` / `set_config` (20 steps, shared by every agent). Refuses if another build is open. An edit PoB does not take is rolled back automatically. |
| `save_build` | PoB saves the open build to its file; a copy of the old file goes to `~/.pob2-mcp/backups`. |

### Change shapes (for `edit_build` and `compare_changes`)

```json
{"type": "item", "slot": "Helmet", "text": "<item text as PoB shows it>"}
{"type": "equip", "slot": "Ring 2", "item_id": 7}
{"type": "remove_item", "slot": "Ring 2"}
{"type": "level", "value": 90}
{"type": "allocate", "nodes": [12345]}        {"type": "deallocate", "nodes": [12345]}
{"type": "attributes", "nodes": {"12345": "Dexterity"}}
{"type": "quest_rewards"}
{"type": "choose", "nodes": {"22820": "Kabala Clan Relic"}}
{"type": "config", "name": "enemyLevel", "value": 84}
{"type": "add_gem", "group": 1, "name": "Martial Tempo", "level": 20, "quality": 0}
{"type": "replace_gem", "group": 1, "index": 2, "name": "Lightning Arrow", "level": 20}
{"type": "remove_gem", "group": 1, "index": 3}
{"type": "main_group", "group": 2}
```

Groups and gem indexes are 1-based, as `get_build` lists them. Gem names are resolved
by PoB's own gem data.
`quest_rewards` takes every quest reward passive that gives a single reward (they are free
and stand alone on the tree); the pick-one rewards (Clan Relics, the Tattoos, Venom
Draught, ...) come back in `choose_next` with their options. `choose` takes a pick-one
passive with one option, named by the option's name, effect id or a word of its stats.
`allocate` refuses passives PoB only takes into a weapon set (some ascendancy passives);
allocate those in PoB's tree with a weapon set selected.
`equip` wears an item the build already stores, by its id (`optimize_build` gives it);
the item that was in the slot stays stored. `item` replaces the item in the slot.
`attributes` chooses what an Attribute passive gives (Strength, Dexterity or
Intelligence); an allocated Attribute passive without a choice gives nothing in PoB.

## Compare (the open build is not touched)

| Tool | Does |
|---|---|
| `compare_changes(changes, fields=None)` | PoB calculates a hidden copy of the open build with the changes applied; returns before, after, change and change in percent per stat. |
| `compare_options(options, fields=None, sort_by="")` | Several alternatives at once, `{"name": [changes], ...}`; each calculated on a hidden copy, best first by `sort_by`. |
| `compare_builds(a, b="open", fields=None, differences=true)` | Two builds side by side; each is a library path or `"open"`. PoB's numbers per stat, plus what differs between them (the `diff_builds` answer; `differences=false` leaves it out). |
| `diff_builds(a, b="open")` | What differs between two builds in plain terms, without calculating: class, level and main skill, items per slot (name, base and modifier lines only in one of them), allocated passives only in `a` or only in `b` (with names), gem differences per socket group (groups are paired by the gems they share; added, removed, level, quality, enabled), and Configuration differences. Empty sections are left out; `identical` says when nothing differs. Nothing is changed. |
| `evaluate_many(trials, fields=None, config=None, sort_by="", limit=0, verify=0, goals=None, limits=None)` | Many independent changes to the open build in one call, using PoB's fast calculator (about 5 ms per passive, 9 ms per gem swap). Each trial is measured on its own against the build as it is; nothing is changed or saved. Up to 1000 trials. PoB works through them a few milliseconds per frame, so its window keeps responding while they run. |

`evaluate_many` trials. Each needs at least one change:

| Key | Meaning |
|---|---|
| `name` | Label echoed back with the result. |
| `allocate`, `deallocate` | Passive node ids to add or remove (ids from `find_passives` or `passive_path`). Removing a passive also removes every passive that would lose its connection to the tree, as PoB does when you click it off; those are listed in the trial's `orphaned` (id and name). A passive that is not allocated cannot be removed: that trial fails with the reason. |
| `attributes` | `{"node id": "Strength" \| "Dexterity" \| "Intelligence"}` for an added Attribute node; without it PoB's own default (Strength) applies. |
| `gems` | `[{"group": 1, "slot": 2, "gem": "Spark", "level": 18}]`: put that gem in the socket group slot (1-based; one past the end adds; `"gem": null` removes). `level` is optional. |
| `new_groups` | `[["Spark", "Added Cold Damage"]]`: add socket groups made of these gems; `gems` in the same trial can address them as the next group numbers. |
| `item` | `{"slot": "Helmet", "text": "<item text>"}`: replace the item in that slot. |
| `remove_item` | A slot name such as `"Helmet"` or `"Ring 1"`: measure the build with that slot empty (equipment or jewel socket). The slot must hold an item. Not together with `item` or `anoint`. |
| `anoint` | A notable's name or node id, or `{"node": ..., "slot": "Amulet"}`: anoint the item in that slot (default Amulet) with that notable, replacing its current anoint, the way PoB's Anoint button does. Not together with `item`. |
| `mods` | `["+100 to maximum Life", "20% increased Spell Damage"]`: add these modifier lines, the way PoB's Configuration tab "Custom Modifiers" adds them. A line PoB does not understand is refused with the reason. Each such trial rebuilds PoB's calculator (about 25 ms). |

`fields` are PoB stat names (default: the `get_stats` headline list). `config` is
`{"var": value}` Configuration options used for the measurement only (checked like
`set_config`, e.g. `{"enemyIsBoss": "None"}`). The answer holds the current numbers
(`base`) and, per trial, only the stats that differ from it (`change`: the new value and
the difference), best first when `sort_by` names a stat. A trial PoB cannot calculate
has `ok: false` and the reason. Trials on passives PoB treats as identical share one
result (`same_as` gives the first trial's index).

`verify=N` re-checks the first N trials (the best N when `sort_by` is given; at most 25)
with PoB's full calculation, the one behind its sidebar: each change is made for real in
a fresh hidden copy of the build, which takes about half a second per trial. Each
re-checked trial gets `verified`: `matches: true` when the full numbers agree with the
fast ones, otherwise `matches: false`, the stats that differ (`differences`, fast and
full) and the full numbers' `change`. The answer's `verification` says how many were
checked and how many differ, whether the build's own numbers agree (`base_matches`), and
a plain-language `note`. When they disagree, trust the full numbers.

`goals` and `limits` rank by more than one stat; see [Goals and limits](#goals-and-limits)
below. With `goals`, trials come best first by `score` (give `sort_by` or `goals`, not
both).

A freshly loaded build can settle on PoB's second calculation. Every figure uses that
second calculation as the baseline; if the first one differed, the answer carries
`baseline_gap` with the first and second value of each field that moved.

## Rankings (the open build is not touched)

Built on `evaluate_many`: every candidate is measured on its own against the build as it
is, by PoB's fast calculator. Nothing is changed or saved.

| Tool | Does |
|---|---|
| `rank_passives(metric="CombinedDPS", max_path_cost=3, types=None, fields=None, config=None, rank_by="gain", limit=15, verify=5, goals=None, limits=None)` | Unallocated passives within `max_path_cost` points, each measured with its whole path. `types` are any of Notable, Keystone, Normal (default Notable and Keystone). `rank_by` is `gain` (largest change) or `per_point` (change per point spent). Each row: node, type, points, `allocate` (the path ids, ready for an `allocate` change), the metric's `gain` and `gain_percent`, and every reported stat that moved. Every candidate is measured, however many there are (about 5 ms each, PoB stays responsive meanwhile). |
| `rank_supports(group, metric="CombinedDPS", fields=None, config=None, query="", limit=15, verify=5, goals=None, limits=None)` | Every support gem PoB knows, added on its own to a socket group (1-based, as `get_build` lists them), best first. Supports that change nothing (they do not fit the skill) are left out. `query` narrows by name or tag. This ranks additions; for a swap use `evaluate_many` with a `gems` change. |
| `rank_anoints(metric="CombinedDPS", slot="Amulet", query="", nodes=None, fields=None, config=None, limit=15, verify=5, goals=None, limits=None)` | Anoints the item in `slot` with each candidate notable in turn (replacing its current anoint) and ranks them, best first. Candidates are the notables PoB's own Anoint button offers, minus allocated ones and the current anoint; each row has the notable, its stats, the emotions it needs (`recipe`, when PoB knows them), `gain`, `gain_percent` and the other stats that moved. When PoB has no anoint list for the build's passive tree version, every unallocated notable is a candidate and the answer says so (`anoint_list: false`, plus a `note`): check in game that a pick can be anointed. `query` narrows by name or stat text (`"life"`, `"cold"`); `nodes` measures only the notables you name (names or ids). Every candidate is measured (about 10 ms each; 1000 notables take about 11 s, PoB stays responsive meanwhile). Anoints that change nothing are left out. |
| `rank_items(metric="CombinedDPS", slots=None, fields=None, config=None, limit=0, verify=5, goals=None, limits=None)` | What each equipped item is worth. The item in every slot (or in `slots`, e.g. `["Helmet", "Ring 1"]`) is taken off on its own and PoB's numbers are compared with the build as it is now. Each row has the slot, the item, `worth` (how much of `metric` the build loses without it; negative when the build is better off without it), `worth_percent` and `without` (every reported stat that moves). Largest worth first. Try `TotalEHP` or `Life` for defensive items: an item can be worth nothing for damage. The open build is not changed. `verify` re-checks the biggest N with PoB's full calculation. |
| `rank_item_mods(slot, metric="CombinedDPS", fields=None, config=None, verify=5, goals=None, limits=None)` | Which mods on one item matter. Each implicit and explicit line of the item in `slot` is left off on its own and PoB's numbers are compared with the build as it is now. Each row has the mod, whether it is implicit or explicit, `worth` and `without`, largest first; a line worth 0 does nothing for `metric`, so expensive mods that do little stand out. The open build is not changed. `verify` as in `rank_items`. |
| `rank_allocated(metric="CombinedDPS", types=None, fields=None, config=None, limit=20, verify=5, goals=None, limits=None)` | What each allocated passive is worth, to find wasted points. Every allocated Notable, Keystone and Normal passive (or those in `types`) is removed on its own, together with any passives that would lose their connection to the tree (`also_removed`), and PoB's numbers are compared with the build as it is now. Each row has the passive, its stats, `worth`, `worth_percent` and `without`. Least valuable first, so the weakest points come first. Judge by more than one stat: a passive worth 0 for damage may carry your life or resistances (see `without`, or run it again with another `metric`). The open build is not changed. `verify` re-checks the least valuable N. |

`metric` is any PoB stat name (`CombinedDPS`, `TotalEHP`, `Life`, `EnergyShield`, ...).
`fields` and `config` work as in `evaluate_many`. Before answering, the best `verify`
rows (default 5, never more than `limit`; 0 turns it off) are re-checked with PoB's full
calculation, as `evaluate_many`'s `verify` does: each has `verified`, and a row whose full
numbers differ also gets the full `gain` there. `verification` sums it up.

### Goals and limits

Every ranking tool and `evaluate_many` take two optional arguments for when one stat is
not the whole story ("most damage, but keep resistances capped and lose at most 5% EHP").
Without them, everything works as described above.

`goals` replaces `metric` with a weighted score: `{"CombinedDPS": 1, "TotalEHP": 0.5}`.
Each goal stat's percent change against the build as it is now is multiplied by its
weight and summed, so stats of very different sizes can be weighed together (+10% DPS
and -4% EHP at weight 0.5 score 8). A negative weight means less is better
(`{"ManaCost": -1}`). Rows then carry `score` instead of `gain` (`rank_passives` also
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
breaking anything. A re-checked row whose full numbers differ gets its full `score` and
limit check (or `worth` and `needed_for_limits`) under `verified`.

## Optimise the passive tree (the open build is not touched)

| Tool | Does |
|---|---|
| `optimize_tree(metric="CombinedDPS", goals=None, limits=None, points=None, respec=0, require=None, avoid=None, keep=None, max_path_cost=4, types=None, candidates=3, fields=None, apply=0, max_seconds=120)` | Finds a better passive tree and returns the best few, each with a change list ready for `edit_build`. Every passive within `max_path_cost` points is measured with its whole path; the path with the best gain per point that keeps the `limits` is allocated in a hidden copy, and the search repeats until the points run out or nothing gains. `points` is how many more points the tree may use than now (default: the unspent points PoB counts; more plans ahead). With `respec` (a number of points) it also takes back weak allocated passives, with any passive that would lose its connection, and spends the points elsewhere while that gains. `require` lists passives the tree must have (their paths come first and count against `points`), `avoid` passives never to take (every passive of that name), `keep` allocated passives a respec must leave. `types` limits what a step aims for and a respec may take back (default Normal, Notable, Keystone). Quest reward passives are never taken or taken back (they are free; `build_warnings` lists the ones missing). The configuration is never changed. `apply` is a result rank (1 = the best): that result is put into the open build right away, as `edit_build` would (not saved, one `undo_edit` step), and PoB's numbers before and after come back under `applied`. Default 0 changes nothing. |

`metric`, `goals` and `limits` work as in the ranking tools. Each further candidate starts
from a different first notable or keystone, so the answer offers different trees (with
only `respec` and no points to spend there is one). Every tree is then checked with PoB's
full calculation of the build with its change list applied, the same numbers `edit_build`
reports; a tree that comes out worse loses its last steps until it is better
(`dropped_steps`), and a tree that is not better or breaks a limit is left out.

Each result has `changes` (deallocate, allocate and the attribute chosen for each new
Attribute passive: pass it to `edit_build` as is), `points` (net points it uses), `gain`
and `gain_percent` (or `score` with goals), `change` (every stat that moved, before and
after), `stats` (all reported stats after), `steps` in the order the search took them
(`take`, `points`, and `give_up` for a respec swap) and `taken_back` (passives it
removes). The answer also has `base`, `points` (`available`, `unspent_now`, `respec`) and
`trials`. The search stops after `max_seconds` and says so (`stopped_early`); spending
30 points takes about 30 to 40 s per candidate, a few points a few seconds. Apply a result
with `edit_build`, then `get_stats` to confirm; `undo_edit` puts it back.

## Optimise the whole build (the open build is not touched)

| Tool | Does |
|---|---|
| `optimize_build(metric="CombinedDPS", goals=None, limits=None, parts=None, points=None, respec=0, require=None, avoid=None, keep=None, max_path_cost=4, types=None, groups=None, slots=None, keep_requirements=true, protect_defences=true, exclude=None, candidates=3, fields=None, apply=0, craft_roll=None, max_seconds=180)` | Improves passives, support gems and items together, one swap at a time, and returns the best few builds, each with one change list ready for `edit_build`. `parts` picks what it may change (default all): `passives` (spend points, or move them with `respec`, as `optimize_tree`), `gems` (replace one support in a socket group with another; groups keep their size, and a support the build already uses is not offered again), `uniques` (a unique item PoB knows in the helmet, body armour, gloves, boots, belt, amulet or ring slots; uniques above the character's level are skipped), `anoints` (an amulet anoint PoB's Anoint button offers), `spares` (an item the build stores but does not wear, in each slot PoB lets it go, weapons included; items above the character's level are skipped; the change is an `equip` by item id, so the item it replaces stays stored) and `crafts` (one more mod on a worn magic or rare item that is not corrupted: each mod group PoB's affix list allows on that base, at the best tier the item level and character level allow, stats the item already has left out; one craft per item). When PoB does not know which of an item's mods are prefixes or suffixes, a craft step says `check_open_affix`: check in game that the item has room. `craft_roll` is where a crafted mod rolls in its range, 0 (lowest) to 1 (highest); default PoB's own default affix quality setting. `groups` limits which socket groups' supports may change, `slots` which item slots get uniques, spares and crafts, `exclude` names supports and uniques never to suggest (lineage supports or uniques you cannot get). `points`, `respec`, `require`, `avoid`, `keep`, `max_path_cost` and `types` work as in `optimize_tree`; with no unspent points and no `respec` the tree is left alone. The configuration is never changed. `apply` is a result rank (1 = the best): that result is put into the open build right away, as `edit_build` would (not saved, one `undo_edit` step), and PoB's numbers before and after come back under `applied`. Default 0 changes nothing. |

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
with goals), `change` (every stat that moved, before and after), `stats`, `steps` in the
order the search took them (`part` gem with `replace` and `with`; unique, anoint, spare or
craft with `slot`, `item` and `replaces`, a spare also with `item_id`, a craft also with
`mod` and `affix`; or passive with `take`), `taken_back` and, for later candidates,
`without`. The answer also has `base`, `measured` (how many supports, uniques, anoints,
spares and crafts were tried, and all trials), `craft_roll` when crafts were tried, `points`, `notes` (a part that could not be
searched, and why) and `stopped_early` when the time ran out. A level 66 build with two
socket groups takes about 2 minutes for three candidates. Apply a result with
`edit_build`, then `get_stats` to confirm; `undo_edit` puts it back.

## Leveling plan (the open build is not touched)

| Tool | Does |
|---|---|
| `leveling_plan(metric="CombinedDPS", goals=None, checkpoints=None, gems=true, items=true, fields=None, max_seconds=180)` | The order to take the open build's passives in while leveling, the character level PoB says each step needs, and PoB's numbers at earlier levels. Class start, ascendancy, weapon-set and quest reward passives are not ordered; they stay as in the build at every checkpoint. `metric` or weighted `goals` (as in the ranking tools) decide what a passive is worth. `checkpoints` are the character levels to show (default 10, 20, ... 90; those below the build's level, plus its level). `gems=true` puts each gem at the highest of its levels (up to the build's own) the character can use at a checkpoint and switches off a gem whose level 1 needs more; `items=true` takes off items that need a higher level (without a weapon a weapon skill shows little or no damage, and the checkpoint says so); `items=false` keeps the build's gear. `fields` are the stats per checkpoint. |

How the order is found: in a hidden copy the finished tree is taken apart, each time
removing the branch that loses least per point (an end passive and the travel passives
only it needs, whole or cut short), measured with PoB's fast calculator at the build's own
level with its own gear and gems. Read backwards, that is the order to allocate: the
branch worth most per point first, each from the tree outwards, so every step keeps the
tree connected. Passives that cost a point but give the metric nothing still appear when
something worth more lies behind them. The steps are then taken in that order and, after
each, PoB's own "Required Level" for that many points is read (the one in its top bar,
with quest points per act and extra points). A checkpoint gets every step whose required
level it meets and is PoB's full calculation of a fresh copy at that level.

Returns `order` (each step: `passives`, `required_level`, `points_used` and
`gain_per_point`, or `score_per_point` with goals, as measured when the branch was taken
out), `checkpoints` (`level`, `steps`, `points_used`, `new_passives` since the last
checkpoint, `stats`, `gems_lowered`, `gems_off`, `items_off` and a `note` when the weapon
is off), `gems` (per gem: `usable_from`, the level its level 1 needs, and
`build_level_from`, the level its build level needs), `items` (each item's level
requirement), `kept` (passives not ordered), `taken_first` (passives that passives which
stay depend on, taken before step 1) and `notes`. A level 66 build takes about 30 s.

## Party play (support builds and the Party tab)

| Tool | Does |
|---|---|
| `party_export(build="open")` | What a build gives its party, as PoB exports a support character ("Export Support" in the Import/Export tab): `buffs` (each aura, curse, mark, warcry and link skill with PoB's effect as a percent), `curse_limit`, and `sections`, the text PoB writes for each part (party member stats, auras, curses, warcries, link skills, enemy conditions and enemy modifiers). `build` is "open", a path in PoB's build folder, or a build code or link. Nothing is changed. |
| `party_apply(support="", apply=false, clear=false, fields=None)` | Puts a support build into the open build's Party tab and shows PoB's numbers before and after (its full calculation, Party tab effects included). `support` is a path in PoB's build folder, or a build code or link; what it gives replaces whatever the Party tab imported before, like PoB's Party tab import with "All" and Append off. `clear=true` empties the Party tab instead. `apply=false` (default) only measures on a hidden copy; `apply=true` puts it into the open build (not saved) with one `undo_edit` step. Returns `buffs`, `party_before` and `party_after` (the Party tab's sections) and `stats`. |

## Goals and gaps (the open build is not touched)

| Tool | Does |
|---|---|
| `solve_for(metric, target, modifier, at_most=false, max_amount=10000, fields=None, config=None, verify=true)` | How much of a modifier the build needs to reach a goal: the smallest whole amount of `modifier` at which PoB's `metric` reaches `target`. `modifier` is a modifier line with `#` where the amount goes (`"+#% to Fire Resistance"`, `"+# to maximum Life"`, `"#% increased Projectile Damage"`), added like a Custom Modifier. `target` is a number, or another stat name to compare with at the same amount (`metric="Str", target="ReqStr"`). `at_most` turns the goal into "at most" (for costs). Returns `amount`, `line` (the modifier with the amount filled in), PoB's numbers there (`stats`, `change`) and at one less (`one_less`); `already_met` when nothing is needed; `reachable: false` with the numbers at `max_amount` when even that is not enough; a note when PoB's numbers fall again at larger amounts. Takes a few seconds. |
| `fix_gaps(gaps=None, max_path_cost=3, passives=3, config=None, verify=true)` | What closes the build's gaps: resistances below their cap, Strength, Dexterity or Intelligence below what its gems and items need, and Spirit, Mana or Life reserved past zero. Per gap PoB shows: `problem` in plain words, `modifier` (the smallest amount of "+#% to Fire Resistance", "+# to Strength", "+# to Spirit", ... that closes it, as `solve_for` finds it: what an item, rune or other source must add, with the other headline stats it moves), and `passives`: unallocated Normal and Notable passives within `max_path_cost` points whose whole path helps most per point (attribute nodes set to the attribute needed), how far each gets (`after`), whether it closes the gap (`closes`) and the other headline stats it moves. `together` gives "+#% to all Elemental Resistances" or "+# to all Attributes" when two or more such gaps are open. `gaps` picks any of fire, cold, lightning, chaos, strength, dexterity, intelligence, spirit, mana, life (default all). About 10 to 20 s. |

With `verify` (the default), each modifier answer and the amount one below it are
re-checked with PoB's full calculation (`verified.matches`). When the two calculations
disagree, the full one decides: `amount` is then the full calculation's answer and
`fast_amount` the fast one's. In `fix_gaps` the best passive of each gap is re-checked
too.

## Game data (read live from PoB; nothing is stored in this project)

Answers come from the game data your Path of Building has loaded, so they always match
your PoB version. Every word of a query must match (case ignored).

| Tool | Does |
|---|---|
| `find_gems(query="", support=None, in_description=false, limit=30)` | Gems by name, tags or type; `support` true/false narrows to supports or skills. |
| `gem_info(name)` | Description, tags, skill types, requirements, max level; for supports, the skill types they need and exclude. |
| `find_spectres(query="", category="", recommended=false, limit=30)` | PoB's spectre and beast library: name, category, life and damage scaling, reservation as a spectre and as a companion, where it spawns. `category` is Beast, Humanoid, Eldritch, Construct, Demon or Undead; `recommended` keeps the ones PoB's own library marks as recommended. |
| `spectre_info(name)` | One spectre or beast: resistances (as a spectre and as a companion), armour, evasion, energy shield, speed, tags and skills. Says which spectres match when the name is ambiguous. |
| `find_uniques(query="", slot="", full=false, limit=20)` | Uniques by name, base or mod text (current variant). `full` adds variants, requirements and item text usable in an `item` change. Right after PoB starts it may say the list is still loading. |
| `find_mods(query="", item_type="", affix="", kind="", limit=30)` | Item mods with tier name, prefix/suffix, level and the item types that can roll them. |
| `find_passives(query="", type="", ascendancy="", unallocated=false, limit=25)` | Passives by name or stat text. With a build open: allocated or not, points needed, nearest first. |
| `passive_path(node)` | PoB's shortest path from the open build's tree to a passive (name or id): points and each node, ready for an `allocate` change. A quest reward passive stands alone and costs 0 points. |
| `find_routes(node, via=[], avoid=[], render=false)` | A route to a passive that passes through the `via` passives in order and keeps clear of the `avoid` ones, using PoB's own walking rules. Gives the points, each node (ready for `allocate`) and how many extra points the constraints cost; says so when the avoided passives block every way in. `render=true` also saves a picture of the route (new nodes green, avoided red) and returns its file path. Changes nothing. |

## Sets (the open build's trees, item sets, skill sets, config sets)

| Tool | Does |
|---|---|
| `list_sets()` | The build's passive trees, item sets, skill sets and config sets with the active one marked, and PoB's loadouts. A tree shows its class, ascendancy, tree version and points used. |
| `switch_set(tree="", items="", skills="", config="", loadout="")` | Makes another set the active one, as PoB's own dropdowns do. Give a name (exact, or a part that matches only one set) or the id from `list_sets`; several kinds can be given at once, or one `loadout` name. Returns the lists and PoB's headline numbers for the build as it is now. Changes the open build only (`save_build` writes it); switch back the same way. |

## Checks (the open build is not touched)

| Tool | Does |
|---|---|
| `build_warnings()` | What PoB itself flags: the lines of its red "Warnings" badge (unmet Strength, Dexterity or Intelligence requirements, too many points, negative unreserved Life, Mana or Spirit, damage over the game limit, jewel and socket limits), PoB's own numbers for each resistance (value, how much is missing to the cap, how much is over it) and each reservation pool (total, unreserved, reserved), `quest_rewards` (PoB's quest reward passives, whether each is taken and, for pick-one rewards, the options and the one chosen), and `attention`: the resistances below their cap, the over-reserved pools and the quest reward passives not taken, in plain words. |
| `explain_stat(stat="", minion=false, limit=6, max_rows=40)` | How PoB arrived at a number, from its Calcs tab: the rows that show the stat (`stat` is a stat name as `get_stats` returns it, e.g. `Life`, `FireResist`, `CritChance`, `TotalDPS`; plain words such as "crit chance" match row labels), each with the value PoB displays and the breakdown PoB shows when you hover it: formula lines, per-source tables and the modifiers with their value, notes and source (item, passive, gem, base). With no match, `available` lists the Calcs tab's rows and their stat names. `minion` explains the minion. It explains the skill selected in the Calcs tab (`calcs_skill`); a note says when that differs from the sidebar's main skill. |
| `evaluate_scenarios(scenarios=None, fields=None)` | The build measured against different enemies, side by side. Default: PoB's enemy presets `mapping` (not a boss), `boss`, `pinnacle` and `uber`. A scenario can be any `{"var": value}` set of Configuration options (checked like `set_config`). Returns the stats per scenario and how each differs from the first (`vs_first`). The build and its configuration are not changed. |
| `audit_config(limit=80)` | What the Configuration tab assumes: every option that differs from PoB's default (value and default, grouped by section) and the enemy options with the value PoB applies, so a number is not read without knowing what it was measured against. |
| `analyze_build(metric="CombinedDPS", top=3, config=None)` | One-call report on the open build from `build_warnings`, `fix_gaps`, `rank_items`, `rank_allocated` and `evaluate_scenarios`, condensed, with PoB's own numbers only. `warnings`: PoB's red-badge lines and what is below its cap. `gaps`: each problem with what closes it (`fix_with_gear`: the smallest modifier an item or rune must add; `fix_with_passives`: the best unallocated path, whether it closes the gap and what else it moves) and a `why`. `weakest_items` and `wasted_passives`: the `top` equipped items and allocated passives worth least, ranked by damage (`metric`) and `TotalEHP` weighted equally (`worth` is that score), re-checked with PoB's full calculation, each with a `why` (what the build changes by without it, or that nothing PoB reports changes, so the point is wasted). `scenarios`: `metric` and TotalEHP against PoB's mapping, boss, pinnacle and uber enemies. A part PoB cannot answer is listed under `could_not_answer` with the reason. The open build is not changed; about 20 to 40 s. |

## Config (the open build's Configuration tab)

| Tool | Does |
|---|---|
| `list_config(query="", relevant_only=true, changed_only=false, limit=60)` | PoB's own option list with each option's var, label, section, current value, default, choices and short info. `changed_only` keeps the options that differ from the default. Quest rewards are passives on the tree (see `build_warnings`). |
| `set_config(settings, save=false)` | `{"var": value, ...}`; values are checked against PoB's options (lists take value or label, tick boxes true/false). Applied like `edit_build`, with PoB's numbers before and after. |

## Build codes and links

| Tool | Does |
|---|---|
| `export_build_code(path="")` | The build code PoB's Import/Export tab would make, for the open build or a saved one. |
| `import_build(code_or_link, name="Imported build", save_as="", discard_unsaved=false)` | Opens a build from a code or from a link to a site PoB knows (pobb.in, poe.ninja, Maxroll, pob.codes, poe2db, pastebin, rentry; PoB's own list decides). `save_as` also saves it. |
| `share_build(site="pobb.in", confirm=false)` | Uploads the open build to a site from PoB's list and returns the public link. Ask the user first. |

## Character import (PoB's Import tab)

Works like PoB's own Import tab, through PoB's login to the Path of Exile API.

| Tool | Does |
|---|---|
| `character_login` | Only needed when PoB is not logged in yet (PoB keeps the login): opens pathofexile.com in the browser, where **the user** logs in and allows Path of Building. |
| `list_characters` | Name, class, level and league of every character on the account. |
| `import_character(name, tree=true, items=true, new_build=true, save_as="", delete_jewels=true, delete_skills=true, delete_equipment=true, ignore_weapon_swap=false, discard_unsaved=false)` | Imports "Passive Tree and Jewels" and "Items and Skills" with the Import tab's tick boxes; the quest reward passives come in with the tree. By default into a new build named after the character, so no saved build changes; `new_build=false` imports into the open build (undoable). `save_as` saves it. When the game's API says to slow down, it waits as PoB says and retries. |

## Prompts (ready-made workflows)

Your client lists these; pick one and the assistant follows the steps with the tools above.

| Prompt | Does |
|---|---|
| `inspect_build` | Reads the open build: stats, PoB's warnings, what the settings assume, how it holds up against mapping and boss enemies, the weakest points, and the `analyze_build` report. Changes nothing. |
| `compare_idea(idea)` | Measures an idea (a gem, passive or item) on a hidden copy of the build and reports PoB's before and after, including what gets worse. Applies nothing. |
| `improve_build(goal)` | Inspect, compare, apply, verify, in that order and asking before anything is applied. Undoes the edit if the result is worse than promised. |
| `check_before_saving` | PoB's warnings, resistances and reservation for the open build, and whether it is safe to save. |
