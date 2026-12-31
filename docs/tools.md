# MCP tools

Every tool returns a JSON object. A failure is `{"error": "..."}` with the reason in
plain words, never an exception and never an estimated number.

**Version guard:** tools that change a build or a file refuse (and change nothing) when
PoB was updated since the hooks were set up, or when PoB still runs an older bridge than
the one installed; the message says to call `pob_inject` / `pob_restart`. Numbers come from
Path of Building (`"source": "Path of Building"`); PoB's "no limit" (infinity) comes
back as `null`.

| Group | Tools |
|---|---|
| **[Setup and build library](tools/setup.md)**<br>Connect PoB, start and stop it, and manage the builds in its build list. | `pob_status`, `pob_inject`, `pob_detach`, `pob_start`, `pob_stop`, `pob_restart`, `pob_version`, `bridge_switch`, `list_builds`, `open_build`, `new_build`, `save_build_as`, `move_build`, `delete_build`, `create_folder`, `delete_folder` |
| **[The open build](tools/build.md)**<br>Read and edit the open build or a saved one, its sets and config, build codes, in-game planner files and character import. | `get_build`, `get_build_xml`, `get_item`, `get_stats`, `edit_build`, `undo_edit`, `save_build`, `list_sets`, `switch_set`, `manage_set`, `change_class`, `get_notes`, `set_notes`, `list_config`, `set_config`, `export_build_code`, `import_build`, `share_build`, `character_login`, `list_characters`, `import_character`, `skill_options`, `export_planner`, `import_planner`, `list_planner_files` |
| **[Compare and check](tools/compare.md)**<br>Try changes side by side in a hidden PoB, find what closes your gaps, and check the build. | `compare_changes`, `compare_options`, `compare_builds`, `compare_sets`, `diff_builds`, `evaluate_many`, `solve_for`, `fix_gaps`, `build_warnings`, `explain_stat`, `evaluate_scenarios`, `audit_config`, `analyze_build`, `record_ingame`, `ingame_results`, `delete_ingame`, `compare_power`, `remember_builds`, `compare_pob_versions` |
| **[Rankings](tools/rankings.md)**<br>Rank passives, supports, anoints, runes, Spirit skills, items and mods by DPS, life or a weighted goal. | `rank_passives`, `rank_supports`, `rank_spirit`, `rank_anoints`, `rank_runes`, `rank_items`, `rank_item_mods`, `rank_allocated`, `rank_jewel_sockets`, `stat_sensitivity` |
| **[Optimise and plan](tools/optimise.md)**<br>Optimise the tree or the whole build, plan leveling, and play support. | `optimize_tree`, `optimize_build`, `leveling_plan`, `party_export`, `party_apply`, `rank_party` |
| **[Game data](tools/game-data.md)**<br>Search gems, uniques, item bases, mods, passives, spectres and beasts in PoB's own data. | `find_gems`, `gem_info`, `find_spectres`, `spectre_info`, `find_uniques`, `find_bases`, `find_mods`, `find_passives`, `passive_path`, `find_routes`, `find_crafting`, `find_boss_skills` |

The tools that measure the open build take `expected_build` too, and refuse the same way: the
rankings, `evaluate_many`, the `compare_*` tools and `diff_builds`, `solve_for`, `fix_gaps`, the
optimisers, `leveling_plan`, the party tools, `record_ingame`, `evaluate_scenarios` and
`analyze_build`.

## In the background

Checks, comparisons, rankings and searches run in a hidden copy of PoB. They never stop the PoB on
your screen, so you can go on using it. They start with a copy of the open build, unsaved changes
included.

`build` names a saved build instead: a path in PoB's build folder, such as `build="guides/Ice Shot"`.
With it a tool reads, checks or changes that build without opening it. `compare_builds` and
`diff_builds` take such paths as `a` and `b`. The answer's `build` names the build it is about.
`import_build` and `import_character` save a build without opening it (`open=true` opens it).
`open_build` is for showing a build.

Edits without `build` go to the open build and are unsaved until `save_build`. Edits with `build`
write that build's file at once, with a backup and an undo step, and are refused while it is open in
PoB.

The hidden copy starts at the first call that needs it (about 5 seconds), stays for 15 minutes after
the last one and needs up to about 800 MB of memory. PoB must be open. When the hidden copy cannot be
used, a call about the open build runs in your PoB and the answer says why (`slower_because`); a call
about a saved build returns the reason. The optimisers' searches use more hidden copies of their own.
Reading the open build (such as `get_build`), editing and saving it and the other tools use the PoB on
your screen.

## Prompts (ready-made workflows)

Your client lists these; pick one and the assistant follows the steps with the tools above.

| Prompt | Does |
|---|---|
| `inspect_build` | Reads the open build or a saved one: stats, PoB's warnings, what the settings assume, how it holds up against mapping and boss enemies, the weakest points, and the `analyze_build` report. Changes nothing. |
| `compare_idea(idea)` | Measures an idea (a gem, passive or item) on a hidden copy of the build and reports PoB's before and after, including what gets worse. Applies nothing. |
| `improve_build(goal)` | Inspect, compare, apply, verify, in that order and asking before anything is applied. Undoes the edit if the result is worse than promised. |
| `check_before_saving` | PoB's warnings, resistances and reservation for the build, and whether it is safe to save. |
