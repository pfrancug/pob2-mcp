"""Ready-made workflows for the client: how to inspect, compare, apply and verify.

They are MCP prompts (the client lists them; the user picks one). They only tell the
assistant which tools to call and in what order. They contain no numbers and no game
data: every figure still comes from Path of Building.
"""

from __future__ import annotations

INSPECT = """\
Look at the build open in Path of Building and tell me where it stands. Do not change anything.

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
Find out whether this idea is better for the open build in Path of Building: {idea}

1. get_build and audit_config first, so you know the baseline and its settings.
2. Turn the idea into concrete changes (find_gems, find_passives, find_uniques, find_mods
   and passive_path give names and node ids; get_item shows an item to edit).
3. For one or a few alternatives use compare_options; for many independent ones use
   evaluate_many with verify set, or rank_passives, rank_supports or rank_anoints.
   These work on a hidden copy: the open build does not change.
4. Report PoB's before and after for damage, life, energy shield, effective health and the
   resistances, with the change in percent. Say what got worse, not only what got better.
   Do not apply anything yet."""

IMPROVE = """\
Improve the open build in Path of Building. Goal: {goal}

Work in four steps and stop after each to say what you found.

1. Inspect: get_build, get_stats, build_warnings, audit_config. Note the starting numbers.
2. Compare: look for options with rank_passives, rank_supports, rank_anoints, compare_options,
   rank_items, rank_item_mods or rank_allocated (what items, item mods and passives are worth)
   or evaluate_many (use verify so the best ones are re-checked with a full calculation).
   For uncapped resistances, unmet attribute requirements or over-reserved pools use
   fix_gaps; for "how much of X do I need" use solve_for.
   Measure against the stat that matches the goal and keep an eye on the others.
3. Apply: only after I agree, make the smallest set of changes with edit_build. If
   find_routes helps reach a passive through or around certain nodes, use it. Nothing is
   written to disk yet.
4. Verify: get_stats and build_warnings again. Report before and after side by side. If
   anything important got worse than promised, undo_edit. Save with save_build only when I
   say so.

Every number comes from Path of Building. If PoB cannot answer, say why."""

CHECK = """\
Check the open build in Path of Building before I save it. Change nothing.

Run build_warnings, get_stats and audit_config. List every warning, every
resistance below its cap and every pool that is over-reserved, using PoB's wording.
Say in plain words whether the build is safe to save, and what to fix first if not."""


def register(mcp) -> None:
    """Add the workflow prompts to the MCP server."""

    @mcp.prompt(name="inspect_build", description="Read the open build: stats, warnings, settings and weak points.")
    def inspect_build() -> str:
        return INSPECT

    @mcp.prompt(name="compare_idea", description="Measure an idea (gem, passive, item) against the open build without applying it.")
    def compare_idea(idea: str) -> str:
        return COMPARE.format(idea=idea)

    @mcp.prompt(name="improve_build", description="Inspect, compare, apply and verify changes toward a goal, step by step.")
    def improve_build(goal: str = "more damage without losing survivability") -> str:
        return IMPROVE.format(goal=goal)

    @mcp.prompt(name="check_before_saving", description="Final check of the open build before it is saved.")
    def check_before_saving() -> str:
        return CHECK
