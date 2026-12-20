# The open build

[← All tools](../tools.md) · [Setup and build library](setup.md) · **The open build** · [Compare and check](compare.md) · [Rankings](rankings.md) · [Optimise and plan](optimise.md) · [Game data](game-data.md)

Read and edit the build open in PoB, its sets and config, build codes and character import.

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

## Sets (the open build's trees, item sets, skill sets, config sets)

| Tool | Does |
|---|---|
| `list_sets()` | The build's passive trees, item sets, skill sets and config sets with the active one marked, and PoB's loadouts. A tree shows its class, ascendancy, tree version and points used. |
| `switch_set(tree="", items="", skills="", config="", loadout="")` | Makes another set the active one, as PoB's own dropdowns do. Give a name (exact, or a part that matches only one set) or the id from `list_sets`; several kinds can be given at once, or one `loadout` name. Returns the lists and PoB's headline numbers for the build as it is now. Changes the open build only (`save_build` writes it); switch back the same way. |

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
