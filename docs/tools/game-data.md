# Game data

[← All tools](../tools.md) · [Setup and build library](setup.md) · [The open build](build.md) · [Compare and check](compare.md) · [Rankings](rankings.md) · [Optimise and plan](optimise.md) · **Game data**

Search gems, uniques, item bases, mods, passives, spectres and beasts in PoB's own data.

## Game data (read live from PoB; nothing is stored in this project)

Answers come from the game data your Path of Building has loaded, so they always match
your PoB version. Every word of a query must match (case ignored).

The `find_` tools return at most 200 matches at a time. `total` counts them all and
`offset` skips the ones you have seen.

`find_passives`, `passive_path` and `find_routes` take `build`, a path in PoB's build folder, to work on
a saved build without opening it.

| Tool | Does |
|---|---|
| `find_gems(query="", support=None, in_description=false, limit=30, offset=0)` | Gems by name, tags or type; `support` true/false narrows to supports or skills. |
| `gem_info(name, level=0, quality=0)` | With a level, `at_level.also_grants` says what the gem's other skills do. Description, tags, skill types, weapons it needs, max level; for supports, the skill types they need and exclude. `attribute_percent` is the gem's share of each attribute requirement, not points. With `level`, `at_level` gives the cost, cooldown, level and attribute requirements at that level and what PoB's gem tooltip says the skill does (`quality` applies to that text). `not_counted` lists the lines PoB's gem tooltip shows as unsupported: PoB calculates nothing from them. A cost named `...PerMinute` is per minute. |
| `find_spectres(query="", category="", recommended=false, limit=30, offset=0, summoned=false)` | PoB's spectre and beast library (with `summoned=true`, the minions skills summon instead): name, category, life and damage scaling, reservation as a spectre and as a companion, where it spawns. `category` is Beast, Humanoid, Eldritch, Construct, Demon or Undead; `recommended` keeps the ones PoB's own library marks as recommended. |
| `spectre_info(name, level=0)` | One spectre, beast or summoned minion: resistances (as a spectre and as a companion), armour, evasion, energy shield, speed, tags and skills. `skill_details` says what each skill does (description, types, weapons, cast time and PoB's stat text) at monster level `level` (default 80). Says which spectres match when the name is ambiguous. `others_with_this_name` lists monsters that share the name (ask for one by its id), `skills_without_data` the skills PoB has no data for. |
| `find_uniques(query="", slot="", full=false, limit=20, offset=0)` | Uniques by name, base or mod text (the lines of the current version and variant). `full` adds variants, requirements and item text usable in an `item` change. Right after PoB starts it may say the list is still loading. |
| `find_bases(query="", type="", limit=30, offset=0)` | Item bases by name or implicit: type, requirements, their own armour, evasion, energy shield or weapon damage, implicit, Spirit and socket limit. `type` is an item type or armour sub type (`"Body Armour"`, `"Bow"`, `"Evasion"`). |
| `find_mods(query="", item_type="", affix="", kind="", limit=30, offset=0)` | Item mods with tier name, prefix/suffix, level and the item types that can roll them. Runes, soul cores and idols come with their mod text (and `Bonded:` lines), one row per kind of item they go into, with the level needed and any `limit`. Hand-wrap mods are listed for Fists of Stone. PoB records no item type for alloy mods, so with `item_type` they are left out and counted in `alloy_mods_left_out`. `item_type` is an item type, sub type, base or PoB tag (`helmet`, `quarterstaff`, `ruby`, `dex_armour`); an unknown one is refused with the list of types. `only_some_bases` says when a mod spawns on part of the type only, `not_on` which tags rule it out. |
| `find_crafting(query="", item_type="", kind="", limit=20, offset=0)` | Essences (the modifier each gives per item type), liquid emotions (jewel modifiers) and runeforged bases, from PoB's data. `kind` is `essence`, `liquid_emotion` or `runeforge`. No drop rates or chances. |
| `find_boss_skills(query="", tier="", limit=10, offset=0)` | PoB's "Boss Skill Preset" list: damage type and PoB's notes per boss hit. With a build open, also what PoB makes the enemy hit for (damage per type, penetration, attack time, crit) for `tier` `boss`, `pinnacle` or `uber`. Measure against one with `evaluate_scenarios` and `{"presetBossSkills": name}`. |
| `find_passives(query="", type="", ascendancy="", unallocated=false, taken=false, limit=25, offset=0, build="")` | Passives by name or stat text. With a build (the open one, or `build`): allocated or not, points needed, nearest first. `taken=true` lists only that build's passives, with the option chosen for attribute and quest reward passives and their weapon set. |
| `passive_path(node, build="")` | PoB's shortest path from the build's tree to a passive (name or id): points and each node, ready for an `allocate` change. A quest reward passive stands alone and costs 0 points. |
| `find_routes(node, via=[], avoid=[], render=false, build="")` | A route to a passive that passes through the `via` passives in order and keeps clear of the `avoid` ones, using PoB's own walking rules. Gives the points, each node (ready for `allocate`) and how many extra points the constraints cost; says so when the avoided passives block every way in. `render=true` also saves a picture of the route (new nodes green, avoided red) and returns its file path. Changes nothing. |
