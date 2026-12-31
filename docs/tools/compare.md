# Compare and check

[← All tools](../tools.md) · [Setup and build library](setup.md) · [The open build](build.md) · **Compare and check** · [Rankings](rankings.md) · [Optimise and plan](optimise.md) · [Game data](game-data.md)

Try changes side by side on a hidden copy, find what closes your gaps, and check the build.
These run in a hidden PoB; `build` names a saved build to work on without opening it.

## Compare (no build is changed)

| Tool | Does |
|---|---|
| `compare_changes(changes, fields=None, expected_build="", build="")` | PoB calculates a hidden copy of the build with the changes applied ([change shapes](build.md#change-shapes-for-edit_build-and-compare_changes)); returns before, after, change and change in percent per stat. `not_modelled` lists what the change brings in or takes out (`removed`) that PoB does not count. `new_problems` says what the change breaks ([below](#what-a-change-breaks)). |
| `compare_options(options, fields=None, sort_by="", expected_build="", build="")` | Several alternatives at once, `{"name": [changes], ...}`; each calculated on a hidden copy, best first by `sort_by`. Each has `not_modelled` and `new_problems` as `compare_changes`. |
| `compare_builds(a, b="open", fields=None, differences=true, expected_build="")` | Two builds side by side; each is a library path or `"open"`. PoB's numbers per stat, plus what differs between them (the `diff_builds` answer; `differences=false` leaves it out). `notes` says per build what it uses that PoB does not (fully) count. |
| `compare_power(other, stat="CombinedDPS", categories=None, limit=30, offset=0, expected_build="", build="")` | PoB's Compare tab "Power Report": what each passive, item, jewel, skill group, support and Configuration option of another build (a library path) would be worth on the open build (or `build`), one change at a time, best first. `stat` is one PoB ranks by there; `categories` picks from `tree`, `items`, `skill_gems`, `support_gems`, `config`. Changes worth nothing, ascendancy passives and same-named items are left out, as in PoB. Neither build changes. |
| `compare_sets(options, fields=None, expected_build="", build="")` | Other combinations of a build's own sets side by side, without switching the build, e.g. `[{"name": "planted", "config": "Planted"}, {"items": "Boss gear", "tree": 2}]`. Each option takes any of `tree`, `items`, `skills`, `config` (name or id from `list_sets`), a `loadout`, and `main_group`; what it leaves out stays as it is now. PoB switches and calculates a hidden copy per option, so the numbers are what `switch_set` would give. Returns the active sets, the current numbers and, per option, the sets used and before, after and change per stat. |
| `diff_builds(a, b="open", expected_build="")` | What differs between two builds in plain terms, without calculating: class, level and main skill, items per slot (name, base and modifier lines only in one of them), allocated passives only in `a` or only in `b` (with names), pick-one quest rewards with another option chosen (PoB's effect ids), gem differences per socket group (groups are paired by the gems they share; added, removed, level, quality, enabled), and Configuration differences. Empty sections are left out; `identical` says when nothing differs. Nothing is changed. Also compared: jewels on the passive tree, item quality and runes, flasks and charms switched on, weapon-set passives, attribute choices, every choice made for a gem or skill group, the Party tab, all custom modifiers and the notes. `config` has the options chosen, `config_filled_in_by_pob` the values PoB works out itself. Only what each build has active is described; `other_differences` says when the rest of the saved builds differs. |
| `evaluate_many(trials, fields=None, config=None, sort_by="", limit=0, verify=0, goals=None, limits=None, expected_build="", build="")` | Many independent changes to a build in one call, using PoB's fast calculator (about 5 ms per passive, 9 ms per gem swap). Each trial is measured on its own against the build as it is; nothing is changed or saved. Up to 1000 trials. `not_counted_by_pob` names gems in the trials whose effect PoB leaves out; `item_text` says which lines of an item PoB cannot read. |

`evaluate_many` trials. Each needs at least one change:

| Key | Meaning |
|---|---|
| `name` | Label echoed back with the result. |
| `allocate`, `deallocate` | Passive node ids to add or remove (ids from `find_passives` or `passive_path`). Removing a passive also removes every passive that would lose its connection to the tree, as PoB does when you click it off; those are listed in the trial's `orphaned` (id and name). A passive that is not allocated cannot be removed: that trial fails with the reason. |
| `weapon_set` | `1`, `2` or `3`: the trial's `allocate` passives go into that weapon set, as PoB's tree puts them (ascendancy passives, keystones and jewel sockets stay in the main tree). They count only while that weapon set is in use. |
| `attributes` | `{"node id": "Strength" \| "Dexterity" \| "Intelligence"}` for an added Attribute node; without it PoB's own default (Strength) applies. |
| `gems` | `[{"group": 1, "slot": 2, "gem": "Spark", "level": 18, "quality": 20}]`: put that gem in the socket group slot (1-based; one past the end adds; `"gem": null` removes). `level` and `quality` are optional: a swapped-in gem keeps the quality of the gem it replaces, an added one has 0. Leave `gem` out to change only the level or quality of the gem that is there. |
| `new_groups` | `[["Spark", "Added Cold Damage"]]`: add socket groups made of these gems; `gems` in the same trial can address them as the next group numbers. |
| `item` | `{"slot": "Helmet", "text": "<item text>"}`: replace the item in that slot. Lost labels and rolls are put back as in `edit_build`; the result's `item_text` says which ([details](build.md#item-text-labels-and-rolls)). |
| `remove_item` | A slot name such as `"Helmet"` or `"Ring 1"`: measure the build with that slot empty (equipment or jewel socket). The slot must hold an item. Not together with `item` or `anoint`. |
| `anoint` | A notable's name or node id, or `{"node": ..., "slot": "Amulet"}`: anoint the item in that slot (default Amulet) with that notable, replacing its current anoint, the way PoB's Anoint button does. Not together with `item`. |
| `mods` | `["+100 to maximum Life", "20% increased Spell Damage"]`: add these modifier lines, the way PoB's Configuration tab "Custom Modifiers" adds them. A line PoB does not understand is refused with the reason. Each such trial rebuilds PoB's calculator (about 25 ms). |
| `config` | `{"conditionMoving": true}`: Configuration options for this trial only, checked like `set_config`. The trial is still compared with the build as it is, so the option's own effect is part of its `change`; add a trial with only the `config` to see that effect by itself. To measure every trial under the same options, use the tool's own `config`. |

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
re-checked trial gets `verified` with the full numbers' `change`, always, so both are side
by side: `matches: true` when they agree with the fast ones, otherwise `matches: false` and
the stats that differ (`differences`, fast and full). The answer's `verification` says how many were
checked and how many differ, whether the build's own numbers agree (`base_matches`), and
a plain-language `note`. When they disagree, trust the full numbers.

`goals` and `limits` rank by more than one stat; see [Goals and limits](rankings.md#goals-and-limits)
below. With `goals`, trials come best first by `score` (give `sort_by` or `goals`, not
both).

A freshly loaded build can settle on PoB's second calculation. Every figure uses that
second calculation as the baseline; if the first one differed, the answer carries
`baseline_gap` with the first and second value of each field that moved.

### What a change breaks

`compare_changes`, `compare_options` and `edit_build` compare what PoB flags before and after the
change. `new_problems` lists only what is new or worse, in plain words; an empty list means PoB
flags nothing new:

* a support that does nothing for its skill, or two supports of one kind on a skill
* a skill PoB switches off, for example because the weapon does not fit it
* Strength, Dexterity or Intelligence too low, Spirit, Mana or Life reserved past zero, a cost
  you cannot pay, too many points, gem groups or jewels
* a resistance that falls below its cap

`compare_changes` and `compare_options` change nothing, so they use the group numbers `get_build`
shows now, and mark a group the change adds as `(new)`. `edit_build` uses the numbers after the edit.

It says what PoB sees, not that a combination works in game. `edit_build` makes the change either
way; `undo_edit` takes it back.

## Goals and gaps (no build is changed)

| Tool | Does |
|---|---|
| `solve_for(metric, target, modifier, at_most=false, max_amount=10000, fields=None, config=None, verify=true, expected_build="", build="")` | How much of a modifier the build needs to reach a goal: the smallest whole amount of `modifier` at which PoB's `metric` reaches `target`. `modifier` is a modifier line with `#` where the amount goes (`"+#% to Fire Resistance"`, `"+# to maximum Life"`, `"#% increased Projectile Damage"`), added like a Custom Modifier. `target` is a number, or another stat name to compare with at the same amount (`metric="Str", target="ReqStr"`). `at_most` turns the goal into "at most" (for costs). Returns `amount`, `line` (the modifier with the amount filled in), PoB's numbers there (`stats`, `change`) and at one less (`one_less`); `already_met` when nothing is needed; `reachable: false` with the numbers at `max_amount` when even that is not enough; a note when PoB's numbers fall again at larger amounts. Takes a few seconds. |
| `fix_gaps(gaps=None, max_path_cost=3, passives=3, config=None, verify=true, spirit_free=None, expected_build="", build="")` | What closes the build's gaps: resistances below their cap, Strength, Dexterity or Intelligence below what its gems and items need, and Spirit, Mana or Life reserved past zero. Per gap PoB shows: `problem` in plain words, `modifier` (the smallest amount of "+#% to Fire Resistance", "+# to Strength", "+# to Spirit", ... that closes it, as `solve_for` finds it: what an item, rune or other source must add, with the other headline stats it moves), and `passives`: unallocated Normal and Notable passives within `max_path_cost` points whose whole path helps most per point (attribute nodes set to the attribute needed), how far each gets (`after`), whether it closes the gap (`closes`) and the other headline stats it moves. `together` gives "+#% to all Elemental Resistances" or "+# to all Attributes" when two or more such gaps are open. A Spirit gap also lists the gem groups to switch off (`drop_groups`: what each `frees` and `loses`, whether it `closes` the gap; `drop_together` when no single one is enough). More gem groups than PoB allows is a gap of its own (`gem_groups`): `count`, `allowed` and `drop`, the groups that cost least damage and TotalEHP; when PoB cannot tell some apart, `drop_any` lists them and how many to pick. What a group gives a party is not weighed. PoB charges too little Spirit for banners in Enduring Legacy and says so in `spirit_warning`; `spirit_free` is the free Spirit the game shows (negative: how much you are short), and the Spirit gap is then judged by it. `gaps` picks any of fire, cold, lightning, chaos, strength, dexterity, intelligence, spirit, mana, life, gem_groups (default all). About 10 to 30 s. |

With `verify` (the default), each modifier answer and the amount one below it are
re-checked with PoB's full calculation (`verified.matches`). When the two calculations
disagree, the full one decides: `amount` is then the full calculation's answer and
`fast_amount` the fast one's. In `fix_gaps` the best passive of each gap is re-checked
too.

## Checks (no build is changed)

| Tool | Does |
|---|---|
| `build_warnings(config=None, build="")` | What PoB itself flags: the lines of its red "Warnings" badge (unmet Strength, Dexterity or Intelligence requirements, too many points, negative unreserved Life, Mana or Spirit, damage over the game limit, jewel and socket limits), PoB's own numbers for each resistance (value, how much is missing to the cap, how much is over it) and each reservation pool (total, unreserved, reserved), `quest_rewards` (PoB's quest reward passives, whether each is taken and, for pick-one rewards, the options and the one chosen), and `attention`: the resistances below their cap, the over-reserved pools, two supports of the same family on one skill (PoB silently counts only one) and the quest reward passives not taken, in plain words. It also names item lines and custom modifiers PoB cannot read (`unread_item_lines`, `custom_modifiers`), supports that do nothing, and, next to PoB's gem group limit, groups granted by an item that may make it a false alarm. `config` checks with other Configuration options, such as `{"bannerPlanted": true}`, on a hidden copy. |
| `explain_stat(stat="", skill="", group=0, minion=false, limit=6, max_rows=40, buff_mode="", build="")` | How PoB arrived at a number: the rows of its Calcs tab that show the stat (`stat` is a stat name as `get_stats` returns it, e.g. `Life`, `FireResist`, `CritChance`, `TotalDPS`; other words such as "cooldown" match row labels), each with the value PoB displays and the breakdown PoB shows when you hover it: formula lines, per-source tables and the modifiers with their value, notes and source (item, passive, gem, base). `skill` picks the skill by name or part of one, `group` by its skill group number; without either it is the sidebar's main skill, whatever the Calcs tab has selected. Another skill is calculated on a hidden copy, so the build does not change. Each row's `match` says why it is listed, best first: `shows` (the row shows the stat, or one hand's share of it), `breakdown`, `modifiers`, `enemy modifiers` or `label`; `exact` is false when no row shows the stat itself. With no match, `available` lists the rows and their stat names. `minion` explains the minion. `buff_mode` is the Calcs tab's "Mode" (`unbuffed`, `buffed`, `combat`, `effective`): the answer explains that mode's numbers; `all` adds `by_buff_mode`, the stat in all four. The sidebar and `get_stats` are always `effective`. A buff or curse row with `for_skill` was calculated for that skill, the one picked in the Calcs tab. |
| `evaluate_scenarios(scenarios=None, fields=None, expected_build="", build="")` | The build measured against different enemies, side by side. Default: PoB's enemy presets `mapping` (not a boss), `boss`, `pinnacle` and `uber`. A scenario can be any `{"var": value}` set of Configuration options (checked like `set_config`). Returns the stats per scenario and how each differs from the first (`vs_first`). `banners_in_game` is there when PoB gets the build's banners wrong (see [Banners](#banners)). The build and its configuration are not changed. |
| `audit_config(limit=80, build="")` | What the Configuration tab assumes: every option that differs from PoB's default (value and default, grouped by section) and the enemy options with the value PoB applies, so a number is not read without knowing what it was measured against. `filled_in_by_pob` marks the values PoB works out itself; `custom_modifiers` has the typed-in modifiers and the lines PoB cannot read. `sources` looks at the buffs, charges and enemy debuffs that are switched on (Onslaught, Power Charges, enemy Shocked, ...): `no_source` lists those that no item, passive, gem or custom modifier of the build causes, with what PoB's numbers become without each (`without`) and without all of them (`without_all`). `only_used_by` are lines that need the buff but do not give it. `found` shows the line or skill that causes the others, and `depends_on_play` what only you can know (killed recently, enemy moving). It goes by PoB's own texts, so a buff from a party member, or one a text does not name, is listed as having no source. |
| `analyze_build(metric="CombinedDPS", top=3, config=None, expected_build="", build="")` | One-call report on a build from `build_warnings`, `fix_gaps`, `rank_items`, `rank_allocated` and `evaluate_scenarios`, condensed, with PoB's own numbers only. `warnings`: PoB's red-badge lines and what is below its cap. `gaps`: each problem with what closes it (`fix_with_gear`: the smallest modifier an item or rune must add; `fix_with_passives`: the best unallocated path, whether it closes the gap and what else it moves) and a `why`. `weakest_damage_type`: the largest hit the build survives per damage type, as PoB shows it (`null`: no limit), and the type with the smallest (`weakest`). `weakest_items` and `wasted_passives`: the `top` equipped items and allocated passives worth least, ranked by damage (`metric`) and `TotalEHP` weighted equally (`worth` is that score), re-checked with PoB's full calculation, each with a `why` (what the build changes by without it, or that nothing PoB reports changes, so the point may be wasted); an item's lines PoB cannot read are in `not_counted`. A build without `metric` of its own, such as a support, is ranked by `TotalEHP` alone, with a `note`. `helps_party`: items and passives worth little to the build itself that change what it gives allies or puts on enemies (`gives`); measure those with `rank_party`. `scenarios`: `metric` and TotalEHP against PoB's mapping, boss, pinnacle and uber enemies. `banners_in_game`: how the scenarios change with the banners as in game. `config` applies to every part. A part PoB cannot answer is listed under `could_not_answer` with the reason. No build is changed; about 20 to 80 s. |

## In-game results (no build is touched)

Numbers you read in the game, stored beside PoB's for the same choice, so a change PoB likes
but the game does not is not recommended twice. They are kept on your computer, in
pob2-mcp's own state folder.

| Tool | Does |
|---|---|
| `record_ingame(test, options, stat="", skill="", note="", less_is_better=None, expected_build="")` | Stores what you read in game for each option of a choice, with PoB's full calculation of the same build (in a hidden copy) beside it, and says whether both pick the same winner. `test` names the choice (`"sceptre rune"`); calling again with that name adds options, and an option of the same name is replaced. `stat` is the PoB stat to put beside your number (default `CombinedDPS`), `skill` the skill it belongs to when it is not the main skill; both stay the same for the whole test. `less_is_better` is for costs and the like. If PoB cannot calculate an option, nothing is stored. |
| `ingame_results(test="", only_disagreements=false, recalculate=false, tolerance_percent=1)` | The stored tests, latest first, or one by name. `disagreements` lists those where PoB picks another winner than the game or sees no difference. `recalculate` has a hidden PoB calculate each option again from the build kept with it, for example after a PoB update; `pob_before` shows a number that moved. Options within `tolerance_percent` of the best count as equal. |
| `delete_ingame(test, option="", confirm=false)` | Deletes a stored test, or one option of it. Cannot be undone, so it needs `confirm=true`. |

`options` is `{"option name": {...}}`; the first one recorded is what the others are compared with:

| Key | Meaning |
|---|---|
| `in_game` | The number you read in game, such as `514000`. Required. |
| `build` | The build you read it on: `"open"` (default) or a path in PoB's build folder. |
| `changes` | What the option changes on that build ([change shapes](build.md#change-shapes-for-edit_build-and-compare_changes)). Leave it out when the build already is that option. |
| `support` | A support build's path in PoB's build folder. Its party effects go into the Party tab first, as `party_apply` does, for a number read on a carry playing with that support. |
| `note` | Anything worth keeping, such as `"hideout, banners planted"`. |

Each test comes back with the `in_game` and `pob` number per option, the percent change of each
from the first option, `best_in_game`, `best_in_pob`, a `summary` in plain words and a `verdict`:

| Verdict | Meaning |
|---|---|
| `agree` | PoB and the game pick the same option. |
| `disagree` | They pick different options. |
| `pob_sees_no_difference` | The game has a winner, PoB's numbers are equal: PoB may not count the effect. |
| `no_difference_in_game` | The in-game numbers are equal. |
| `not_enough` | Fewer than two options have both numbers. |

The two numbers of one option need not match in size, because PoB counts the enemy and the
game's tooltip does not. Compare the percent changes.

## After a Path of Building update (no build is touched)

What an update changed, and what it does to your builds. pob2-mcp keeps a copy of each PoB
version's data in its own state folder (about 2 MB per version) when it sets up its hooks, so
comparisons start with the first version it has seen.

| Tool | Does |
|---|---|
| `remember_builds(folder="", paths=None)` | Stores PoB's numbers for your saved builds, so the next update can be compared with them. Call it before you update PoB. `folder` takes only that folder of PoB's build folder, `paths` only those builds. A build already stored with this PoB version and not changed since is skipped. The build files are only read. A hidden PoB calculates, about a second per build, and PoB on screen does not pause; after 45 seconds the call ends and `remaining` says how many builds are left: call it again to go on. |
| `compare_pob_versions(old="", new="", builds="", check_builds=true, kind="", search="", limit=10, offset=0, changelog=true)` | What changed between two PoB versions, and which saved builds it affects. Default: the last version before the installed one, against the installed one. `old` and `new` also take a version pob2-mcp has kept (`kept_versions` lists them) or a folder with another PoB, such as an older copy or its source code. `kind` and `search` narrow the lists, `limit` and `offset` page them. A hidden PoB does the work; PoB on screen does not pause. |

What `compare_pob_versions` returns:

| Key | Meaning |
|---|---|
| `changelog` | PoB's own release notes for the versions in between. |
| `data` | Per kind (`gems`, `spectres`, `other_skills`, `bases`, `uniques`, `runes`, `mods`, `passives`): how many are new, gone and changed, their names, and what changed in each (old value -> new value). `records` says how many of the same name changed the same way. |
| `shared_changes` | Changes in how PoB counts one stat that touch ten or more gems, told once with the number of gems. Gems with nothing else changed are counted in `only_labels_or_shared_changes`; find them with `search`. |
| `calculation_code_changed` | PoB's calculation files that differ. A build's numbers can move because of these alone. |
| `builds` | `changed`: builds stored by `remember_builds` whose numbers moved, biggest change first, with PoB's old and new number per stat and skill and what they use that changed (`uses`). `same`: stored builds whose numbers did not move. `uses_something_changed` and `uses_nothing_changed`: builds without stored numbers, so whether their numbers moved is unknown. `uses_changed` counts what changed in what the build uses; `minor` marks a gem with only a shared change or a new label of PoB's for the skill, counted apart in `minor_changes`. `remaining`: stored builds still to calculate; call again. |

A stored build is calculated again exactly as it was stored, also when you have edited it since, so
only PoB makes the difference. A unique in a build keeps its own text: a changed roll in PoB's
data reaches the build only with a new copy of the item. The lists leave out uniques that PoB
puts together itself from other data.

## Banners

PoB and the game differ on War Banner, Defiance Banner and Dread Banner:

* PoB multiplies "Banner Skills have increased Aura Magnitudes" with "Aura Skills have
  increased Magnitudes"; the game adds them, so planted banners are weaker than PoB shows.
* Banners in Enduring Legacy are always on in game, but weaker. PoB counts them only with
  "Is Banner Planted?" on (PoB 0.27 then also gave them full strength).

`get_stats`, `evaluate_scenarios`, `analyze_build` and `rank_party` therefore have PoB
calculate such a build twice and return both numbers: `pob`, as PoB shows them, and
`in_game`, with the banners as strong as in game (`strength` lists each one). The second
calculation is PoB's too, on a hidden copy with a custom modifier that corrects the
strength. It was checked in game with resistances, in December 2026; that a banner's other
effects follow the same strength is assumed.
