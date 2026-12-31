"""Ready-made workflows for the client: how to inspect, compare, apply and verify.

They are MCP prompts (the client lists them; the user picks one). They only tell the
assistant which tools to call and in what order. They contain no numbers and no game
data: every figure still comes from Path of Building.
"""

from __future__ import annotations

INSPECT = """\
Look at my build (the one open in Path of Building, or a saved one I name) and tell me where it
stands. Do not change anything. For a saved build pass its path as `build` to each tool; do not
open it.

1. get_build: class, ascendancy, level, main skill, items, passive count.
2. get_stats (defaults), then build_warnings: what PoB itself flags.
3. audit_config: what the Configuration tab assumes, so no number is read without knowing
   the enemy and the options it was measured with.
4. evaluate_scenarios: how the damage and survivability hold up against a mapping enemy,
   a boss, a pinnacle and an uber boss.
5. analyze_build: one report of the gaps and what closes them, the weakest items, the
   least valuable passives and the numbers per enemy, each with PoB's reason.

Report PoB's numbers as they are (never estimate one), say which settings they depend on,
and name the two or three weakest points: a resistance below its cap, an over-reserved pool,
unmet attribute requirements, a thin defence layer. Say when PoB could not answer."""

COMPARE = """\
Find out whether this idea is better for my build in Path of Building: {idea}
If I name a saved build, pass its path as `build` to the tools; do not open it.

1. get_build and audit_config first, so you know the baseline and its settings.
2. Turn the idea into concrete changes (find_gems, find_passives, find_uniques, find_mods
   and passive_path give names and node ids; get_item shows an item to edit).
3. For one or a few alternatives use compare_options; for many independent ones use
   evaluate_many with verify set, or rank_passives, rank_supports or rank_anoints.
   These work on a hidden copy: no build changes.
4. Report PoB's before and after for damage, life, energy shield, effective health and the
   resistances, with the change in percent. Say what got worse, not only what got better.
   Do not apply anything yet."""

IMPROVE = """\
Improve my build in Path of Building. Goal: {goal}
If I name a saved build, pass its path as `build` to the tools; do not open it.

Work in four steps and stop after each to say what you found.

1. Inspect: get_build, get_stats, build_warnings, audit_config. Note the starting numbers.
2. Compare: look for options with rank_passives, rank_supports, rank_anoints, compare_options,
   rank_items, rank_item_mods or rank_allocated (what items, item mods and passives are worth)
   or evaluate_many (use verify so the best ones are re-checked with a full calculation).
   For uncapped resistances, unmet attribute requirements or over-reserved pools use
   fix_gaps; for "how much of X do I need" use solve_for.
   Measure against the stat that matches the goal and keep an eye on the others.
3. Apply: only after I agree, make the smallest set of changes with edit_build. If
   find_routes helps reach a passive through or around certain nodes, use it. Changes to the
   open build are not written to disk yet; with `build`, edit_build writes that file at once
   (a backup is kept).
4. Verify: get_stats and build_warnings again. Report before and after side by side. If
   anything important got worse than promised, undo_edit (with the same `build`). Save the
   open build with save_build only when I say so.

Every number comes from Path of Building. If PoB cannot answer, say why."""

CHECK = """\
Check the open build in Path of Building before I save it. Change nothing. If I name a saved
build instead, pass its path as `build`; do not open it.

Run build_warnings, get_stats and audit_config. List every warning, every
resistance below its cap and every pool that is over-reserved, using PoB's wording.
Say in plain words whether the build is safe to save, and what to fix first if not."""


TOOL_GUIDE = """\
Which tool:
Read: get_build, get_stats, get_item, explain_stat (why a number), list_builds, open_build,
list_sets (trees, item, skill and config sets), list_config, get_notes.
Judge: analyze_build (all in one), build_warnings, audit_config, evaluate_scenarios
(mapping to uber boss), compare_builds, diff_builds, compare_sets.
Try on a hidden copy: compare_options (a few), evaluate_many (many).
Rank what to add: stat_sensitivity, rank_passives, rank_supports, rank_anoints, rank_runes, rank_spirit,
rank_jewel_sockets.
Rank what is there: rank_allocated (passives), rank_items, rank_item_mods, compare_power.
Look up: find_gems, find_passives, find_uniques, find_mods, find_bases, find_spectres,
find_boss_skills, find_crafting, gem_info, skill_options, passive_path, find_routes.
Reach a target: fix_gaps (resistances, requirements, reservations), solve_for.
Optimise: optimize_tree, optimize_build (gems, items, passives), leveling_plan.
Change: edit_build, set_config, set_notes, switch_set, manage_set, change_class; then
get_stats; undo_edit reverts.
Numbers the player read in game: record_ingame, ingame_results (they outrank PoB's where the
two disagree).
Support play: party_export, party_apply, rank_party.
Bring in or share: import_build, list_characters, import_character, import_planner, export_planner,
export_build_code, share_build.
After a PoB update: compare_pob_versions (remember_builds stores the numbers beforehand).
"""


def register(mcp) -> None:
    """Add the workflow prompts to the MCP server."""

    @mcp.prompt(name="inspect_build", description="Read a build: stats, warnings, settings and weak points.")
    def inspect_build() -> str:
        return INSPECT

    @mcp.prompt(name="compare_idea", description="Measure an idea (gem, passive, item) against a build without applying it.")
    def compare_idea(idea: str) -> str:
        return COMPARE.format(idea=idea)

    @mcp.prompt(name="improve_build", description="Inspect, compare, apply and verify changes toward a goal, step by step.")
    def improve_build(goal: str = "more damage without losing survivability") -> str:
        return IMPROVE.format(goal=goal)

    @mcp.prompt(name="check_before_saving", description="Final check of a build before it is saved.")
    def check_before_saving() -> str:
        return CHECK
