# The open build

[← All tools](../tools.md) · [Setup and build library](setup.md) · **The open build** · [Compare and check](compare.md) · [Rankings](rankings.md) · [Optimise and plan](optimise.md) · [Game data](game-data.md)

Read and edit the build open in PoB or a saved one, its sets and config, build codes, planner files and
character import.

## The right build

Edits without `build` go to the build that is open in PoB at that moment. `expected_build` (the build's
name, or its path in PoB's build folder) makes a tool refuse, and change nothing, when
another build is open. These tools take it: `get_stats`, `skill_options`, `edit_build`, `undo_edit`,
`save_build`, `save_build_as`, `switch_set`, `set_config`, `import_character`,
`party_export`, `party_apply`, `optimize_tree`, `optimize_build`, `manage_set`, `change_class`,
`set_notes`, `export_planner` and `import_planner`. An edit is also
refused when another build was opened while it was being prepared, and when PoB shows one
of pob2-mcp's hidden copies instead of a build of yours.

`get_build`, `get_build_xml`, `get_item`, `get_stats`, `skill_options`, `list_sets`, `list_config` and
`get_notes` take `build`, a path in PoB's build folder, to read a saved build without opening it. The
editing tools take it to change that saved build ([In the background](../tools.md#in-the-background)).
Leave `expected_build` out then.

## The open build

| Tool | Does |
|---|---|
| `get_build(stored_items=false, build="")` | `stored_items=true` adds the items kept but not worn, with the item sets that wear them (`stored_items`: `id`, `item`, `in_item_sets`). Otherwise: File, name, class, ascendancy, level, unsaved flag, skill groups with gems, item per slot, which flasks and charms count as in use (`flasks_on`), passive count, the weapon set in use (`weapon_set`), and the passives in each weapon set (`weapon_set_passives`). `passives` names the keystones, notables, ascendancy passives, jewel sockets, free quest rewards with the option chosen and passives granted by items, counts the small ones and gives the points used. Jewels on the tree are listed under `Jewel <passive id>`; `jewels_in_sockets_not_taken` lists those that do nothing. |
| `skill_options(group=0, expected_build="", build="")` | What can be chosen for the skills of a build, as in PoB's sidebar, per skill group (`group` picks one): which of the group's skills is shown (`selected`), a skill's `parts` (such as projectile or explosion), its `stages` with the most PoB counts (`max_stages`), the `minions` it can use, the `minion_skills` and the `minion_parts` (stat sets) of the chosen one, each with what is chosen now (`part`, `minion`, `minion_skill`). `gem` is the index `set_gem` takes to change it. A switched-off gem has no entry. |
| `get_build_xml(build="")` | The XML PoB would save. |
| `get_item(slot, build="")` | Full item text in a slot, ready to edit and pass back. A jewel on the passive tree is in slot `Jewel <passive id>`; `item <id>` reads a stored item that is not worn (ids from `get_build`). `not_read_by_pob` lists lines PoB does not understand and leaves out of every number. `pob` is what PoB works out about the item: weapon DPS or defences, flask and charm values with what a charm does while active, the final requirements, the rolled value of each `(min-max)` range and, for Pragmatism, the empowerments from your charms. |
| `get_stats(fields=None, xml="", skills=true, expected_build="", build="")` | PoB's output for a build or for the XML given, calculated in the hidden PoB. Give `xml` or a build, not both. Default is what PoB's sidebar shows (damage with ailments, crit, costs, life, energy shield, effective health and the largest hit taken per damage type, recovery, resistances, attributes, ...), leaving out side stats that are 0. Each weapon's own numbers and the main skill's minion are named like `MainHand.AverageHit`, `OffHand.Speed`, `Minion.Life`; `MinionDPS` is one minion's combined damage. `"Minion.*"` returns every key with that start, `["*"]` every key; `null` means no limit. `skills` adds `skills`: one entry per skill group with its main skill, whether it is enabled and the main one, and PoB's own numbers for that skill (damage, combined damage, hit, speed, crit, hit chance, costs; `fields` picks other keys). A minion skill also has `minion`: the minion's name and one minion's damage, speed and life, with its poison, bleed and ignite damage when it has any; `Minion.*` fields add more, for every minion. A skill PoB switched off has its `disabled_reason`. With `skills` the answer also has, when there is something to say, `not_modelled` (what the build uses and PoB does not fully count: `effect`, `where`, what `pob` does with it, and the `source` of that) and `damage_notes` (why damage is 0, and what `TotalDPS`, `CombinedDPS` and `FullDPS` each cover). `not_in_pobs_output` names asked stats PoB has no value for, with similar names. A skill group also says which supports do nothing and why (`does_nothing`) and which gems PoB calculates at another level than the gem's own (`gem_levels`). `spirit_reserved_by` lists every skill that reserves Spirit: what PoB reserves for it, its `base`, the factors PoB shows (`support_multiplier`, `more_or_less`, `increased`, `efficiency`) and the `supports` that change reservation. `full_dps_parts` is PoB's list behind `FullDPS` (name, DPS, count), a skill's `pob_notes` are the lines PoB writes under its numbers (such as a trigger or "assuming Self-Cast"), and a mine skill has `ActiveMineLimit`. `banners_in_game` is there when PoB gets the build's banners wrong (see [Banners](compare.md#banners)): the stats that differ, as PoB shows them and as in game. |
| `edit_build(changes, save=false, expected_build="", build="")` | Applies changes to the open build in PoB (which must have a file: `save_build_as` a new one first), or with `build` to a saved one (written at once, with a backup and an undo step; refused while it is open in PoB). Returns the build's name (`build`), what changed, PoB's numbers before and after, and `new_problems`, what the edit breaks ([what is checked](compare.md#what-a-change-breaks)). Changes to the open build are not written to disk unless `save=true`. |
| `undo_edit(expected_build="", build="")` | Puts the open build back as it was before the last `edit_build` / `set_config` (20 steps, shared by every agent). Refuses if another build is open. An edit PoB does not take is rolled back automatically. With `build`, it undoes the last edit made to that saved build and its file gets back exactly what it had; refused while it is open in PoB or when the file was changed since. Edits of files and of the open build are undone apart from each other. |
| `save_build(expected_build="")` | PoB saves the open build to its file; a copy of the old file goes to `~/.pob2-mcp/backups`. |

### Change shapes (for `edit_build` and `compare_changes`)

```json
{"type": "item", "slot": "Helmet", "text": "<item text as PoB shows it>"}
{"type": "equip", "slot": "Ring 2", "item_id": 7}
{"type": "remove_item", "slot": "Ring 2"}
{"type": "level", "value": 90}
{"type": "allocate", "nodes": [12345]}        {"type": "deallocate", "nodes": [12345]}
{"type": "allocate", "nodes": [12345], "weapon_set": 1}
{"type": "weapon_set", "nodes": [12345], "weapon_set": 2}
{"type": "attributes", "nodes": {"12345": "Dexterity"}}
{"type": "quest_rewards"}
{"type": "choose", "nodes": {"22820": "Kabala Clan Relic"}}
{"type": "config", "name": "enemyLevel", "value": 84}
{"type": "config", "name": "customMods", "value": "+50 to maximum Life\n10% increased Attack Speed"}
{"type": "add_gem", "group": 1, "name": "Rapid Attacks I", "level": 1, "quality": 0}
{"type": "replace_gem", "group": 1, "index": 2, "name": "Lightning Arrow", "level": 20}
{"type": "remove_gem", "group": 1, "index": 3}
{"type": "set_gem", "group": 1, "index": 3, "enabled": false}
{"type": "add_group", "label": "Boss", "gems": ["Spark", {"name": "Rapid Attacks I", "level": 1}]}
{"type": "set_group", "group": 2, "label": "Clear", "enabled": false}
{"type": "remove_group", "group": 2}
{"type": "add_gem", "group": 1, "name": "Spectre: Bloodrite Priest", "level": 18}
{"type": "set_gem", "group": 1, "index": 1, "minion": "Bloodrite Priest", "minion_skill": 2}
{"type": "set_gem", "group": 1, "index": 1, "part": "Explosion", "stages": 5, "count": 2}
{"type": "set_group", "group": 2, "full_dps": true, "skill": 2}
{"type": "flask", "slot": "Charm 1", "active": true}
{"type": "main_group", "group": 2}
```

Groups and gem indexes are 1-based, as `get_build` lists them. Gem names are resolved
by PoB's own gem data.
`customMods` holds custom modifiers, one per line, in a block of its own named `pob2-mcp`: the next
such change replaces that block, `null` removes it, and the blocks you typed yourself stay.
`item` and `remove_item` change only the slot you name: when another slot, item set or passive tree
uses the old item too, it stays there, and the answer says so in `note`.
`set_gem` switches a gem on or off or changes its `level` or `quality`. `add_group` puts a
new skill group at the end of the list, empty or with `gems` (names, or objects with `name`,
`level`, `quality` and `enabled`); `"main": true` makes it the main group, `"enabled": false`
adds it switched off, and `added` in the answer is its number. `set_group` renames a group and
switches it on or off; PoB still calculates the main group when it is off, and the answer says
so. `remove_group` deletes a group: the groups after it move up by one, also for the changes
that follow in the same list, and the main group stays the same skill. A group that comes from
an item, a passive or the weapon's default attack (`source` in `get_build`) can only be switched
off, and PoB itself sets the level and quality of its skill.
`quest_rewards` takes every quest reward passive that gives a single reward (they are free
and stand alone on the tree); the pick-one rewards (Clan Relics, the Tattoos, Venom
Draught, ...) come back in `choose_next` with their options. `choose` takes a pick-one
passive with one option, named by the option's name, effect id or a word of its stats.
`allocate` with `weapon_set` (1, 2, or 3 when the build has a third weapon set) takes
the passives into that weapon set, as PoB's tree does in weapon-set mode: they use
weapon-set points and count only while that weapon set is in use. PoB keeps ascendancy
passives, keystones and jewel sockets in the main tree, so those in the list go there
(`main_tree`). The Master at Arms passives that only work in a weapon set need
`weapon_set`, and taking one replaces its sibling in the same set (`replaced`).
`weapon_set` moves passives that are already allocated into another weapon set, or back
to the main tree with `0`. `deallocate` takes weapon-set passives off too.

What a skill does in PoB's numbers can be chosen as in its sidebar. These keys work in
`set_gem`, `add_gem`, `replace_gem` and the gems of `add_group`; `skill_options` lists what PoB
offers, and each takes a name or its number:

- `minion`: the spectre or companion, by name or id (`find_spectres`). It is put in the build's
  library too. Several monsters can share a name; the answer then lists their ids to pick from.
  Without a choice PoB uses the first monster in the library. For other skills it picks from
  the skill's own list of minions.
- `minion_skill`: which of the minion's skills its damage is shown for.
- `part`: the part of the skill PoB calculates, such as projectile or explosion.
- `stages`: the stage count; a `note` says when PoB counts fewer.
- `count`: how many of the skill PoB counts.

In `set_group`, `full_dps` counts the group in `FullDPS`, `skill` picks which of the group's
skills PoB shows, and `count` is for groups an item or passive grants. `flask` counts a worn
flask or charm as in use or not, like the tick box next to it in PoB. A charm counts only while the
belt or a passive gives a slot for it.

`equip` wears an item the build already stores, by its id (`optimize_build` gives it);
the item that was in the slot stays stored. `item` replaces the item in the slot.
`attributes` chooses what an Attribute passive gives (Strength, Dexterity or
Intelligence); an allocated Attribute passive without a choice gives nothing in PoB.

### Item text: labels and rolls

PoB's item text carries hidden notes in front of modifier lines: `{tags:aura}` is the
modifier's label, which affinities count and catalysts look for, and `{range:0.8}` says
where a `(10-20)` roll sits. Text that was retyped or copied from the game often lacks
them, and PoB then counts less without saying so. An `item` change puts them back:

- labels and rolls from the same item (same name and base) in the build;
- otherwise labels from PoB's own item data, only those that are certain.

The result's `item_text` lists the lines that got something back (`restored`) and
`warnings` for what is still missing: a label PoB's data does not settle, or a range with
no roll, for which PoB uses its default. Labels are left out of a plain in-game copy
(Ctrl+C) of an item with a catalyst, because PoB would add the catalyst's bonus twice; copy
it with Ctrl+Alt+C instead.

## Sets (trees, item sets, skill sets, config sets)

The tools that change something work on the open build, not written to disk until `save_build`. With
`build` they change that saved build's file instead: written at once, with a backup and an undo step;
refused while it is open in PoB.

| Tool | Does |
|---|---|
| `list_sets(build="")` | The build's passive trees, item sets, skill sets and config sets with the active one marked, and PoB's loadouts. A tree shows its class, ascendancy, tree version and points used. |
| `switch_set(tree="", items="", skills="", config="", loadout="", expected_build="", build="")` | Makes another set the active one, as PoB's own dropdowns do. Give a name (exact, or a part that matches only one set) or the id from `list_sets`; several kinds can be given at once, or one `loadout` name. Returns the lists and PoB's headline numbers for the build as it is now. Switch back the same way. |
| `manage_set(kind, action, which="", name="", activate=false, expected_build="", build="")` | Creates (empty; a new tree keeps the class and ascendancy), copies, renames or deletes a set, as PoB's own set lists do. `kind` is `tree`, `items`, `skills` or `config`; `action` is `create`, `copy`, `rename` or `delete`; `which` is the set (name or id from `list_sets`). A new or copied set stays inactive unless `activate=true`. Switching to an empty tree or item set makes PoB take off what no longer fits (a charm, an off-hand, supports of item skills), as its dropdowns do, and deleting the active set switches to the one before it. The last set of a kind cannot be deleted. Returns the lists and PoB's headline numbers. `undo_edit` reverts it. |
| `change_class(class_name="", ascendancy="", reset_tree=false, connect=false, expected_build="", build="")` | Changes the class and/or ascendancy of the active tree, as PoB's dropdowns do; an ascendancy alone also picks its class, `"None"` removes it. The old ascendancy's passives are removed. When the new class would reset the tree, nothing changes unless `reset_tree=true` or `connect=true` (PoB's "Connect Path" to the new class's start). Returns class and points before and after, and PoB's numbers. |
| `get_notes(build="")` | The build's notes (PoB's Notes tab), with PoB's colour codes. |
| `set_notes(text, append=false, expected_build="", build="")` | Replaces the notes, or adds to the end. `undo_edit` reverts it. |

To measure other sets without switching, use `compare_sets` ([Compare and check](compare.md)).

## Config (the Configuration tab)

| Tool | Does |
|---|---|
| `list_config(query="", relevant_only=true, changed_only=false, limit=60, offset=0, build="")` | PoB's own option list with each option's var, label, section, current value, default, choices and short info. `changed_only` keeps the options that differ from the default. Quest rewards are passives on the tree (see `build_warnings`). `applied` is the value PoB calculates with, `filled_in_by_pob` marks the ones it works out itself (enemy level, resistances, damage, ...). `custom_modifiers` lists the typed-in modifiers, with the lines PoB cannot read in `not_read`. |
| `set_config(settings, save=false, expected_build="", build="")` | `{"var": value, ...}`; values are checked against PoB's options (lists take value or label, tick boxes true/false, `null` goes back to PoB's own value). Applied like `edit_build`, with PoB's numbers before and after. |

## Build codes and links

| Tool | Does |
|---|---|
| `export_build_code(path="")` | The build code PoB's Import/Export tab would make, for the open build or a saved one (`path`). |
| `import_build(code_or_link, name="", save_as="", open=false, discard_unsaved=false)` | Saves a build from a code or from a link to a site PoB knows (pobb.in, poe.ninja, Maxroll, pob.codes, poe2db, pastebin, rentry; PoB's own list decides) into PoB's build folder; the open build stays as it is. It goes into the folder `imports` as `name`, or under its ascendancy and level, with a number added when the name is taken. `save_as` gives the whole path instead and is refused when that file exists. PoB checks the build first; one it cannot load is not saved. Returns `path` (usable as `build`, or as `a`/`b` of `compare_builds`), class, ascendancy and level. `open=true` opens it in PoB as a new build instead and saves it only with `save_as`; `discard_unsaved` is for that case. |
| `share_build(site="pobb.in", confirm=false)` | Uploads the open build to a site from PoB's list and returns the public link. Ask the user first. |

## In-game build planner files (.build)

PoB reads and writes the files of the game's build planner itself
(`Documents\My Games\Path of Exile 2\BuildPlanner`); these tools call its own export and
import.

The format does not hold everything, so a file made from a build and imported back can give
different numbers:

- jewels socketed in the tree and the option taken on a pick-one passive (quest rewards) are
  not in it; `not_in_file` (export) and `lost` (import) name them;
- gem level and quality are only note text, so imported gems come at PoB's default level and
  quality, without Full DPS marks;
- items are only notes, and an Attribute passive that has its own note loses its attribute.

Attribute passives keep their Strength, Dexterity or Intelligence: PoB's own import button
gives them all Strength, and `import_planner` sets what the file names afterwards.

| Tool | Does |
|---|---|
| `list_planner_files(folder="")` | The `.build` files there, with their full paths. |
| `export_planner(name="", tree="", skills="", items="", all_loadouts=false, author="", description="", item_text=true, overwrite=false, folder="", expected_build="", build="")` | Writes a build (the open one, or `build`) as a `.build` file: the active passive tree, skill set and item set, or the ones named (see `list_sets`); `all_loadouts` writes one file per loadout. An existing file is only replaced with `overwrite`. The answer counts the passives, skills and items in each file. The build is not changed. |
| `import_planner(file, tree=true, skills=false, folder="", expected_build="")` | Adds the file's passive tree as a new tree, and with `skills` its skills as a new skill set, and makes them active. PoB takes no items from these files. `warnings` lists what PoB skipped, and the answer has the numbers before and after. Not written to disk; `undo_edit` takes it back. |

## Character import (PoB's Import tab)

Works like PoB's own Import tab, through PoB's login to the Path of Exile API.

| Tool | Does |
|---|---|
| `character_login` | Only needed when PoB is not logged in, or its saved login ran out and cannot be renewed (PoB keeps the login): opens pathofexile.com in the browser, where **the user** logs in and allows Path of Building. |
| `list_characters` | Name, class, level and league of every character on the account. |
| `import_character(name, tree=true, items=true, new_build=true, save_as="", delete_jewels=true, delete_skills=true, delete_equipment=true, ignore_weapon_swap=false, discard_unsaved=false, expected_build="", open=false)` | Saves a character from the game in PoB's build folder without opening it: PoB on screen downloads it with its login, a hidden PoB imports "Passive Tree and Jewels" and "Items and Skills" with the Import tab's tick boxes. The quest reward passives come in with the tree. The file is `imports/<character>`, with a number when that is taken, or `save_as`, which is refused when it exists. Returns `path`, PoB's numbers and what PoB said. PoB needs a build open, because its Import tab does the download. `open=true` opens it as a new build instead; `new_build=false` imports into the open build (undoable). When the game's API says to slow down, it waits as PoB says and retries. |
