# Game data

[← All tools](../tools.md) · [Setup and build library](setup.md) · [The open build](build.md) · [Compare and check](compare.md) · [Rankings](rankings.md) · [Optimise and plan](optimise.md) · **Game data**

Search gems, uniques, mods, passives, spectres and beasts in PoB's own data.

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
| `find_mods(query="", item_type="", affix="", kind="", limit=30)` | Item mods with tier name, prefix/suffix, level and the item types that can roll them. Runes, soul cores and idols come with their mod text (and `Bonded:` lines), one row per kind of item they go into, with the level needed and any `limit`. |
| `find_passives(query="", type="", ascendancy="", unallocated=false, limit=25)` | Passives by name or stat text. With a build open: allocated or not, points needed, nearest first. |
| `passive_path(node)` | PoB's shortest path from the open build's tree to a passive (name or id): points and each node, ready for an `allocate` change. A quest reward passive stands alone and costs 0 points. |
| `find_routes(node, via=[], avoid=[], render=false)` | A route to a passive that passes through the `via` passives in order and keeps clear of the `avoid` ones, using PoB's own walking rules. Gives the points, each node (ready for `allocate`) and how many extra points the constraints cost; says so when the avoided passives block every way in. `render=true` also saves a picture of the route (new nodes green, avoided red) and returns its file path. Changes nothing. |
