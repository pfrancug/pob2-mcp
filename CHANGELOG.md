# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.14.0] - 2026-12-31

### Added

- `edit_build`, `compare_changes` and `compare_options` say what a change breaks (`new_problems`): supports that do nothing, skills PoB switches off (such as a weapon that does not fit), unmet requirements, negative Spirit, resistances below their cap. Needs a PoB restart (bridge 1.45).
- `stat_sensitivity` ranks which stats help a build most, for damage and for survivability.
- `analyze_build` names the damage type the build survives least (`weakest_damage_type`).
- `edit_build`, `compare_changes` and `set_config` take custom modifiers: the option `customMods`.
- `audit_config` says which buffs, charges and enemy debuffs are switched on although nothing in the build causes them, and what the numbers become without them (`sources`). Needs a PoB restart (bridge 1.46).
- `rank_jewel_sockets` finds the best socket on the passive tree for a jewel. Needs a PoB restart (bridge 1.46).

### Security

- The connection to Path of Building needs a key, kept in a file in your user folder (`.pob2-mcp/bridge-key`). Before, any program or web page on this PC could send it commands. After the update restart PoB and the app that uses pob2-mcp: an older pob2-mcp cannot connect to the new bridge. Needs a PoB restart (bridge 1.46).

### Fixed

- Removing or changing an item no longer removes or changes it in other item sets, and a jewel stays in other passive trees that use it.
- An edit PoB did not keep no longer says that PoB is not reachable, and a config option PoB does not know is refused instead of ignored.
- `compare_changes` and `compare_options` name skill groups in `new_problems` by the numbers `get_build` shows.
- A change without a field it needs says which one is missing.
- The bridge no longer runs twice in every frame, which made PoB slower during long searches and in the background. Needs a PoB restart (bridge 1.45).
- `compare_pob_versions` compares each skill with itself when a PoB version adds or drops skill groups, and lists those (`skills_added`, `skills_gone`).
- `pob2-mcp validate` no longer calls builds saved by PoB invalid, and `pob2-mcp parse` counts each item once.
- The desktop shortcut works when a folder name contains an apostrophe.

## [0.13.1] - 2026-12-25

### Fixed

- Edits that change passives no longer return a long note that PoB "reports" other passives when only their order differs.

## [0.13.0] - 2026-12-25

### Changed

- Breaking: `import_build` and `import_character` no longer open the build. They save it in PoB's build folder (`imports`, or `save_as`) and leave the open build alone; `open=true` opens it as before. A build PoB cannot load is not saved. Needs a PoB restart (bridge 1.42).
- `get_build`, `get_build_xml`, `get_item`, `get_stats`, `skill_options`, `list_sets`, `list_config`, `get_notes`, `find_passives`, `passive_path`, `find_routes`, `compare_sets` and `export_planner` take `build`, a saved build's path, and read it without opening it.
- `edit_build`, `set_config`, `switch_set`, `manage_set`, `change_class`, `set_notes` and `undo_edit` can change a saved build without opening it (`build`), with a backup and undo steps of its own.
- `optimize_tree`, `optimize_build`, `leveling_plan`, `party_export` and `party_apply` work in the hidden PoB and take a saved build as `build`; `apply` can change that build's file. `apply` refuses when the open build changed since it was measured. `leveling_plan` is about 2 to 3 times faster.
- `get_stats`, `skill_options`, `compare_sets`, party ranking, in-game results and the version comparison calculate in the hidden PoB.
- `list_builds` marks the open build, and `pob_status` shows the hidden PoB. `pob_inject`, `pob_stop`, `pob_restart` and the exe's self-update close it.

### Fixed

- Importing a build whose class or ascendancy text contains a path can no longer write outside the chosen folder.

## [0.12.0] - 2026-12-24

### Changed

- Rankings (`rank_*`), comparisons (`compare_changes`, `compare_options`, `compare_builds`, `compare_power`, `diff_builds`, `evaluate_many`), checks (`analyze_build`, `build_warnings`, `explain_stat`, `evaluate_scenarios`, `audit_config`) and solvers (`fix_gaps`, `solve_for`) work in one hidden copy of PoB that stays running. PoB on screen only gives a copy of the open build, so you can go on using it. The hidden copy closes after 15 idle minutes; when it cannot be used, PoB on screen does the work as before (`slower_because`).
- These tools take `build`, a path in PoB's build folder, to work on a saved build without opening it. `compare_builds` and `diff_builds` no longer need the open build when neither side is "open".

### Fixed

- `gem_info` describes the normal gem when PoB has two gems with one name (Spark, Unleash, Parry and others), not one of them at random. Needs bridge 1.41.

## [0.11.1] - 2026-12-24

### Changed

- Checked with Path of Building 0.28.1: the list of what PoB does not count, the reference numbers and the tests. Needs bridge 1.40.

### Fixed

- PoB 0.28 weakens the banners in Enduring Legacy itself; `in_game` no longer weakens them a second time.
- `in_game` keeps the Spirit cost of banners that are not planted (their quality counts).
- The Spirit warning for Enduring Legacy gives PoB 0.28's cost: about 30 per banner, where the game took 36 on the character it was checked on.
- `find_bases`, `find_uniques` and `find_crafting` find all shields for "shield" and quarterstaves for "quarterstaff" again: PoB 0.28 split its shields into four types and quarterstaves from staves.
- `get_stats` no longer warns about Sword Slash's Sand Disk part, which PoB 0.28 calculates right.
- `compare_pob_versions` does not call a build changed when a stat that was 0 is now left out.

## [0.11.0] - 2026-12-24

### Changed

- `optimize_tree` and `optimize_build` are about four to eight times faster (measured on an 8-core PC): they try changes in up to six hidden copies of Path of Building at once, without a window. The copies run your installed PoB's own files, only read them, and are used only when they give the same numbers as the PoB you have open; results are still checked in the open PoB. `hidden_copies` in the answer says how many were used. `POB2_MCP_WORKERS=0` turns them off.

## [0.10.0] - 2026-12-24

### Added

- `gem_info` lists under `not_counted` the lines PoB's gem tooltip shows as unsupported.
- Minions of every skill group show poison, bleed and ignite damage and take `Minion.*` fields; a minion skill's stat set can be read (`skill_options`) and chosen (`edit_build` `minion_part`); `spectre_info` and `find_spectres(summoned=true)` cover summoned minions.
- `get_item` shows what PoB works out about the item: weapon DPS, defences, flask and charm values, what a charm does while active, final requirements, rolled values and Pragmatism's charm empowerments.
- `optimize_tree` and `optimize_build` give the level and quest points they counted as numbers, and list recorded in-game results that disagree with PoB.
- The server instructions also name `list_sets`, `list_config`, `change_class`, the notes, in-game results and `list_characters`; the rankings mention the `mapping` goal.
- `get_build(stored_items=true)` lists the items kept but not worn, with the item sets that wear them; `get_item("item <id>")` reads one.
- `get_stats` shows what each skill reserves of Spirit and why (`spirit_reserved_by`), PoB's parts of Full DPS (`full_dps_parts`), its notes under a skill (`pob_notes`) and the mine limit. Needs bridge 1.39.
- The measuring tools (`rank_*`, `evaluate_many`, `compare_*`, `diff_builds`, `solve_for`, `fix_gaps`, `leveling_plan`, `evaluate_scenarios`, `analyze_build`) take `expected_build` and refuse when another build is open.

### Fixed

- `list_builds` gives each build's level and class, `get_build` the weapon set in use, `gem_info` a gem's other skills, and `get_stats` the units of multipliers.
- `set_config` can set an option back to PoB's own value (`null`), `edit_build` says it needs a saved build, and PoB's banner copy is on the list of hidden copies an edit refuses.
- `get_stats` and `analyze_build` warn when a skill is at the one gem level where PoB 0.27's data gets the attack damage of one of its parts wrong (11 skills, among them Whirling Slash at level 7).

## [0.9.0] - 2026-12-24

### Added

- The server instructions say which tool answers which question (reading, judging, trying a change, searching, reaching a target, applying and saving), with the names checked against the registered tools.
- `leveling_plan` takes `item_sets` (leveling gear from the build's item sets) and `trials` (the levels of the ascendancy trials, two points each). Needs bridge 1.36.
- `compare_power` runs PoB's Power Report against a saved build; `explain_stat` takes the Calcs tab's `buff_mode`; `find_boss_skills` and `find_crafting` look up boss hits, essences, liquid emotions and runeforging.
- `remember_builds` stores PoB's numbers for your saved builds, and `compare_pob_versions` lists what a PoB update changed and which of those builds it affects.
- `edit_build` adds, removes, renames and switches skill groups, switches single gems, picks the spectre or companion, skill part, stages and count, includes a group in Full DPS, and switches flasks and charms. `skill_options` lists what PoB offers for each skill.
- `rank_party` ranks changes to a support build by what they do for the carry, can leave out each effect in turn, and takes the number of curses the enemy can have.
- `export_planner`, `import_planner` and `list_planner_files`: the `.build` files of the in-game build planner, written and read by PoB itself.
- `{"mapping": 1}` is a ready-made goal in rankings, `evaluate_many` and the optimisers: damage, area, projectiles, chains and movement speed.
- `manage_set` creates, copies, renames and deletes passive trees, item sets, skill sets and config sets; `change_class` changes class and ascendancy; `get_notes` and `set_notes` read and write the build's notes.
- `compare_sets` measures other combinations of the build's sets side by side without switching the open build.
- Edit, save, set, party and optimise tools take `expected_build`, a build name or path, and refuse when another build is open in PoB.
- `optimize_tree` and `optimize_build` take `quest_points`, the passive points from quests the character really has, and say in `points.assumed` what they counted. `quest_points` needs the newer bridge.
- `fix_gaps` names the gem groups to switch off when Spirit is over-reserved or there are more gem groups than PoB allows, takes the game's free Spirit as `spirit_free`, and warns that PoB charges too little Spirit for banners in Enduring Legacy. The gem group limit needs the newer bridge.
- `get_stats` says what the build uses that PoB does not count (`not_modelled`) and why a damage number is 0 (`damage_notes`); `party_export`, `party_apply` and `compare_builds` say what is not counted too.
- `record_ingame`, `ingame_results` and `delete_ingame` keep the numbers you read in game beside PoB's and flag when the two pick different winners.
- `optimize_tree` and `optimize_build` spend weapon-set points; `points.weapon_sets` shows the free room.
- `optimize_tree` has `keep_requirements`; `build_warnings` and the optimisers flag two supports of the same family on one skill.
- `find_bases` searches item bases with their requirements and their own armour, evasion, energy shield or weapon damage.
- `gem_info` takes `level` and `quality` and shows the cost, requirements and effect text at that level.
- `spectre_info` says what each of a spectre's skills does.
- The `find_` tools and `list_config` take `offset`, to page past 200 results.
- `evaluate_many` trials take `config` (Configuration options for that trial only) and gem `quality`; a gem's level or quality can change without naming the gem. Needs the newer bridge.
- `rank_spirit` shows what each skill that reserves Spirit gives per Spirit, in the build and new; `rank_supports` shows `per_spirit` and can rank by it.
- `find_mods` lists hand-wrap mods under Fists of Stone and says which alloy mods have no item type in PoB.
- `rank_runes` ranks every rune, soul core and idol PoB offers for an item in one of its sockets.
- `get_stats`, `evaluate_scenarios`, `analyze_build` and `rank_party` have PoB calculate a build with banners twice where PoB and the game differ: as PoB shows it, and with the banners as strong as in game (`banners_in_game`). Needs bridge 1.38.
- `build_warnings` takes `config`, to check with other Configuration options.
- Per-weapon numbers (`MainHand.*`, `OffHand.*`), `MinionDPS` and `Minion.*`; `get_stats` fields reach each skill group.

### Changed

- `optimize_tree` and `optimize_build` return only builds Path of Building allows (`already_flagged`, `not_allowed`).
- `optimize_tree` searches a second time with longer paths (up to 8 points) when `max_path_cost` is not given, and puts the better tree first. It still stops at `max_seconds`.
- `leveling_plan` gives each checkpoint level its own passive order, measured with that level's gear and gems; every checkpoint is part of the next, so nothing is refunded, and no points are left unspent. Needs bridge 1.36.
- Rankings always show the full number next to the fast one; the optimisers show `fast_gain`.
- `open_build`, `new_build` and `import_build` answer once the build is open, or with PoB's reason when it did not open.
- The default stats of `get_stats` and before/after answers follow PoB's sidebar, with `AverageDamage`.
- `explain_stat` explains the sidebar's main skill, or the one you pick with `skill` or `group`, instead of the Calcs tab's selection. Rows that show the stat come first, and each row says why it is listed. The answer has `skill` and `group` in place of `calcs_skill`.

### Fixed

- Wrong or misleading answers, corrected. Restart PoB after updating (bridge 1.38).
  - `diff_builds` no longer calls different builds identical: it compares chosen Configuration options, tree jewels, item quality and runes, weapon-set passives, attribute choices and every gem setting.
  - `get_build` lists the passives taken and the jewels on the tree; passives show the attribute and quest reward chosen; `get_item`, `rank_items` and `edit_build` take the slot `Jewel <passive id>`.
  - Item lines and custom modifiers PoB cannot read are named in `get_item`, `edit_build`, `evaluate_many` and `build_warnings` instead of being dropped in silence.
  - `optimize_build` keeps to `max_seconds`, and neither optimiser says "no change helps" when the time was up first.
  - `optimize_tree`, `optimize_build`, `rank_supports` and `rank_spirit` take `spirit_free` and warn that PoB charges too little Spirit for banners in Enduring Legacy; `not_modelled` says PoB shows those banners too strong.
  - `analyze_build` uses `config` in every part, and lists items and passives that help the party under `helps_party` instead of calling them weak.
  - An expired game login is renewed or asked for again; `character_login` no longer says "already logged in" while the import fails.
  - The banner notes say what the game does: a planted banner replaces its copy in Enduring Legacy, they do not add up.
  - `find_mods` finds every mod an item type can have, `increased Armour` on a helmet for example, and refuses an unknown type.
  - `audit_config` and `list_config` show the enemy values PoB fills in and the custom modifiers.
  - `get_stats` names supports that do nothing, gems PoB calculates at another level, and stat names it does not know.
  - Rankings and comparisons name gems whose effect PoB does not count, and say when the measured stat is 0 or per use.
  - Set, class and notes edits keep their undo step when the new numbers cannot be read.
  - A rune line without its label no longer stays on the item as a second modifier when the rune is changed through the item text.
  - `find_uniques` shows one version of a unique, `spectre_info` lists monsters that share a name, `explain_stat` names the skill its buff and curse rows are for, `rank_item_mods` leaves out "Corrupted" and other versions' lines, and `party_apply` says which curses count.
- Planner files: `export_planner` and `import_planner` name what a `.build` file cannot hold, such as pick-one quest rewards and jewels in the tree.
- `import_planner` keeps the attribute the file names on Attribute passives; PoB's own import turns them all into Strength.
- `find_gems` and `gem_info` call the gem's attribute shares `attribute_percent`, not `requires`: they are not requirement points.
- `find_mods` returns the text of runes, soul cores and idols, not only their names, and searches it.
- Removing a passive in a trial now also takes, and names, the weapon-set passives that hang on it. Needs bridge 1.36.
- Searching or ranking by `FullDPS` never found a gain; it is measured now.
- A change with infinite damage is no longer ranked first.
- PoB's gem warnings on the open build could use a hidden copy's gem counts.
- The tree search could start a main-tree path at a weapon-set passive.
- An edit could land in another build than the one it was read from. Such edits are now refused, as are edits and saves while PoB shows one of pob2-mcp's hidden copies.
- An edit PoB could not load closed the build; it is now put back. A hidden copy that fails to load no longer closes the build on screen.
- Minion skills showed 0 damage, and attacks showed no damage per hit.
- Numbers without a limit were missing from answers; they are now `null`.
- Item text that was retyped or pasted without PoB's hidden labels and rolls made affinities and catalysts count less. They are now put back, with a warning for what is still missing.
- `optimize_tree` and `optimize_build` counted unspent passive points against level 100, so a level 94 character seemed to have 6 more points than it does. They now count the points at the build's character level. Needs bridge 1.35.
- Fast results kept charging Spirit for a curse taken out of Blasphemy, and charged none for one put in.
- A trial PoB could not set up completely could leave part of its change in the trials after it.
- `gem_info` showed a skill's types as "true" instead of their names.
- Normal and magic items showed "Unique ID: …" as their base.
- `diff_builds` called two builds identical when only their pick-one quest rewards differed.

## [0.8.2] - 2026-12-20

### Changed

- The README's licence shield is fixed to GPL-3.0 instead of read from GitHub.

## [0.8.1] - 2026-12-20

### Fixed

- Windows Defender flagged the downloaded `pob2-mcp.exe` as a trojan (a machine-learning false positive common to programs built with PyInstaller). The exe now has its own build of PyInstaller's launcher and proper Windows file details (product, version, publisher).

## [0.8.0] - 2026-12-20

### Changed

- **PoBLink is now pob2-mcp.** The exe is `pob2-mcp.exe`, the command `pob2-mcp`, the Python package `pob2_mcp`, the MCP server name `pob2-mcp` and the button in PoB "pob2-mcp". The GitHub project moved to `pfrancug/pob2-mcp`, so PoBLink 0.7.0 cannot update itself to this release: download `pob2-mcp.exe` once from the release page and close the old PoBLink.exe; updates work on their own again from then on. Hooks written under the old name are replaced on the next inject, and the window's settings and install state are carried over from the old `PoBLink` folder. Click **Add to Claude** once more to register it under the new name (the old `poblink` entry is removed).
- The licence is now the GNU General Public License v3.0 (was MIT).
- Path of Building 0.27 support: quest rewards are passives on the tree now, so the tree search, `leveling_plan`, `passive_path` and `find_routes` treat them as free and fixed; charm slots 4 to 6 are known. Needs bridge 1.29.

### Added

- Weapon-set passives: `edit_build` and `compare_changes` take `"weapon_set": 1` (or 2, 3) on an `allocate` change, as PoB's tree does in weapon-set mode, including the Master at Arms passives that only work in a weapon set; a new `weapon_set` change moves allocated passives between sets or back to the main tree. `evaluate_many` trials and `rank_passives` take `weapon_set` too, and `get_build` lists the passives in each weapon set. Needs bridge 1.29.
- `build_warnings` lists PoB's quest reward passives and flags the ones not taken; `edit_build` takes them with `{"type": "quest_rewards"}` and picks the option of a pick-one reward with `{"type": "choose", ...}`.

### Fixed

- What-if sessions put back charms PoB took off while a change lowered the charm limit (a belt or passive tried out), so later measurements in the same session still have them.

## [0.7.0] - 2026-12-20

### Added

- The PoBLink window has an **Import a build** box: paste a build code or a link (poe.ninja, pobb.in, Maxroll...), pick a folder of PoB's build list or type a new one, and **Import** saves the build there under a name from its class and level, never over an existing file. The code box clears, the folder stays. The build open in PoB is not touched.

## [0.6.0] - 2026-12-19

### Added

- `optimize_build` also searches spare items stored in the build (worn by id through the new `equip` change, so the replaced item stays stored) and crafted mods (one mod from PoB's affix list for the item's base, at the best tier the item and character level allow; `craft_roll` sets the roll). Needs bridge 1.27.

## [0.5.0] - 2026-12-19

### Added

- `find_spectres` and `spectre_info`: search PoB's own spectre and beast library (category, area, skill, recommended ones) and read one entry with its resistances, reservation costs and skills.
- `leveling_plan`: the order to take the open build's passives in while leveling (the branch worth most per point first, every step connected), the character level PoB's top bar asks for each step, PoB's full numbers at checkpoint levels with gems and items limited to what the character can use there, and when each gem and item becomes usable.
- `party_export` and `party_apply`: what a support build gives its party, as PoB's "Export Support" writes it (auras with their effect, curses, warcries, link skills, enemy conditions and modifiers), and that support put into the open build's Party tab with PoB's numbers before and after (measured on a hidden copy, or applied with one `undo_edit` step).
- `optimize_tree` and `optimize_build` take `apply` (a result rank, 1 = the best): that result goes into the open build at once, as `edit_build` would, with PoB's numbers before and after and one `undo_edit` step; nothing is saved.

## [0.4.0] - 2026-12-19

### Added

- The PoBLink window shows the bridge version next to the PoBLink version: the one installed and, when PoB is connected, the one it is running, with a plain warning and a Restart PoB hint when they differ.
- `analyze_build`: one-call report on the open build from PoB's numbers only: warnings, gaps with what closes them, the weakest items, the least valuable passives and the numbers against mapping, boss, pinnacle and uber enemies, each finding with PoB's reason. The `inspect_build` prompt now includes it.
- `optimize_build`: improves passives, support gems, unique items and the amulet anoint together on hidden copies, one swap at a time, and returns the best few builds (each later one without the earlier ones' biggest swap), each checked with PoB's full calculation and with one change list ready for `edit_build`. By default it keeps attribute requirements met, Spirit not over-reserved, resistances capped and EHP within 10% of now.

## [0.3.1] - 2026-12-19

### Added

- PoBLink.exe updates itself: it checks GitHub for a new release on launch and every few hours, shows it in the window, and on **Update** downloads it, checks its size and checksum, restarts into it and re-applies the hooks. Checking can be switched off; installing without a click is a separate opt-in.

## [0.3.0] - 2026-12-19

### Added

- `get_stats` returns each skill group's own numbers (damage, speed, hit chance, costs) under `skills`.
- `diff_builds`: what differs between two builds in plain terms (items, passives with names, gems per socket group, configuration). `compare_builds` now includes it next to the numbers.
- `rank_items` (what each equipped item is worth), `rank_item_mods` (what each mod on one item is worth) and `rank_allocated` (what each allocated passive is worth, least valuable first), each re-checked with PoB's full calculation.
- `evaluate_many` trials can empty an item slot (`remove_item`). A `deallocate` trial now also removes the passives that would lose their connection to the tree, the way PoB does, lists them in `orphaned`, and refuses a passive that is not allocated.
- Goals and limits for `evaluate_many` and every `rank_*` tool: rank by a weighted score over several stats (`goals`, e.g. damage and EHP together) and keep conditions such as resistances capped, life above a value or EHP dropping at most 5% (`limits`).
- `optimize_tree`: finds a better passive tree (spend unspent points, or move points with `respec`; with `require`, `avoid`, `keep`, goals and limits) on hidden copies and returns the best few trees, each checked with PoB's full calculation and with a change list ready for `edit_build`. `edit_build` takes a new `attributes` change that chooses what an Attribute passive gives.

## [0.2.0] - 2026-12-19

### Added

- `evaluate_many`: up to 1000 independent changes (passives, gems, items, anoints, modifier
  lines) measured against the open build with PoB's fast calculator, ranked by any stat.
  PoB works through them a few milliseconds per frame, so it never freezes.
- `rank_passives`, `rank_supports` and `rank_anoints`: the best unallocated passives (with
  their whole path), support gems for a socket group, and anoints, ranked by a stat.
- Ranked results are re-checked with PoB's full calculation (`verify`) and the gap to the
  fast estimate is reported.
- Frame pump: a minimised or background PoB keeps answering while a reply is awaited.
- `solve_for` (how much of a modifier a goal needs, e.g. how much fire resistance to reach
  the cap or how much increased damage for a DPS target) and `fix_gaps` (what closes
  uncapped resistances, unmet attribute requirements and over-reserved pools: modifier
  amounts and nearby passives). `evaluate_many` trials can add modifier lines (`mods`).
- `explain_stat`: how PoB arrived at a number, from its Calcs tab (the formula, the
  per-source tables and every modifier with where it comes from).
- Ready-made workflow prompts (`inspect_build`, `compare_idea`, `improve_build`,
  `check_before_saving`) that walk an assistant through inspect, compare, apply and verify.
- `find_routes`: a route to a passive that passes through chosen passives and avoids others,
  with the extra points that costs and an optional picture of the route.
- `list_sets` and `switch_set`: see and switch the open build's passive trees, item sets,
  skill sets, config sets and loadouts.
- `build_warnings`: PoB's own warnings (unmet requirements, too many points, over-reserved
  pools, resistances below their cap).
- `evaluate_scenarios` (mapping, boss, pinnacle, uber or your own settings, side by side) and
  `audit_config` (what the Configuration tab assumes).

## [0.1.1] - 2026-12-19

### Added

- "Add to Claude" button under the MCP link: registers PoBLink with Claude Code and the
  Claude Desktop app on this computer (claude.ai in the browser cannot reach local links).

## [0.1.0] - 2026-12-19

### Added

- MCP server that drives the Path of Building (PoE2) installed on your computer; every
  number comes from Path of Building's own calculation.
- Window with the connection status, the MCP link to paste into an agent, and Path of
  Building controls (start, restart, bridge on/off, inject, detach, version check).
  Closing it minimises to the tray (can be turned off); the link works while the app runs.
- "PoBLink" button inside Path of Building with the same status and an on/off switch.
- Build library tools: list, open, create, save as, move and delete builds and folders,
  with backup copies before a delete or overwrite.
- Open-build tools: read skills, items, passives and stats; edit items, gems, level,
  passives and config; undo; save.
- Compare tools: before/after for a set of changes, many options at once ranked by a
  stat, two builds side by side.
- Config tools: Path of Building's configuration options, including quest rewards.
- Character import from the game through Path of Building's Import tab.
- Build codes and links: export, import from the sites Path of Building supports, share.
- Game-data lookups read live from Path of Building: gems, uniques, item mods,
  passives and the path to a passive.
- Version guard and automatic re-injection after a Path of Building update.
- Release workflow building a standalone Windows executable.

[Unreleased]: https://github.com/pfrancug/pob2-mcp/compare/v0.14.0...HEAD
[0.14.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.13.1...v0.14.0
[0.13.1]: https://github.com/pfrancug/pob2-mcp/compare/v0.13.0...v0.13.1
[0.13.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.11.1...v0.12.0
[0.11.1]: https://github.com/pfrancug/pob2-mcp/compare/v0.11.0...v0.11.1
[0.11.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.8.2...v0.9.0
[0.8.2]: https://github.com/pfrancug/pob2-mcp/compare/v0.8.1...v0.8.2
[0.8.1]: https://github.com/pfrancug/pob2-mcp/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/pfrancug/pob2-mcp/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/pfrancug/pob2-mcp/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/pfrancug/pob2-mcp/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/pfrancug/pob2-mcp/releases/tag/v0.1.0
