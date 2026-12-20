# CLAUDE.md

Guide for agents working on this code. User-facing docs: `README.md` and
`docs/tools.md` with one page per group in `docs/tools/` (tools only, no internals). Open work is in `docs/todo.md`, a local
file that is never committed and never mentioned in other docs.

## Rules

1. **Path of Building is the only source of numbers.** Never add a calculation, never
   estimate a value; if PoB cannot answer, return the reason.
2. **Never change PoB's own code** beyond the hook block `control.inject()` writes into
   `Modules/Main.lua`. PoB install: `%APPDATA%\Path of Building Community (PoE2)`.
3. **The user's builds** (`Documents\Path of Building (PoE2)\Builds\`) are
   changed only through explicit library/edit tools. Tests and probes must not modify
   them: hash before and after.
4. **Test against the running PoB** (`pob2-mcp status`, then call the tools), not only
   with pytest.
5. Plain language in anything a user sees. No game data is stored in the repo.

## How it works

* **Hook.** PoB has no plugin API. `inject` adds one marked block to `Modules/Main.lua`:
  a frame-hook line in `main:OnFrame` (`if _G.Pob2McpFrame then pcall(_G.Pob2McpFrame) end`)
  and `pcall(dofile, ...)` lines for `lua/bridge.lua` and `lua/plugin/main.lua` before
  `return main`. `inject` strips and re-applies (repairs after PoB updates, refuses if
  PoB's layout changed); `detach` removes only our lines. Backups and one pristine copy
  per PoB version go to `.state/backups/`. `control.auto_reinject()` (used by
  `pob_status`, the window and the version guard) re-adds hooks a PoB update removed,
  never after a deliberate detach.
* **False update prompt.** PoB's updater hashes installed files, so the hooked
  `Main.lua` looks like an update at the same version. The bridge wraps
  `launch:OnSubFinished` in memory and hides the prompt only when the staged update is
  just `Modules/Main.lua` at the same version.
* **Bridge** (`lua/bridge.lua`, version string checked by the version guard): TCP
  `127.0.0.1:49571`, one JSON object per line, polled each frame. Commands: `ping`,
  `info`, `read`, `write`, `save`, `reload`, `calc` (hidden build object), `wi_*`
  (what-if with PoB's fast calculator), `lib_*` (build folder via `main.buildPath`, `..`
  refused, unsaved-change guard), `enable`/`disable`, `eval` (debug, CPU-limited),
  `quit`. `wi_tree` gives a what-if session's own tree (reachable paths, allocated nodes) for
  the tree search; quest reward passives (`isFreeAllocate`, free and standing alone since PoB
  0.27) are left out of it and stay fixed in `wi_links`. Session full calcs go through
  `wiFullCalc`, which re-equips charms PoB's `ReconcileCharmSlots` took off while a change
  lowered the charm limit. `wi_eval` runs as a frame-sliced job (`M.jobHandlers`, `M:runJobs`): a coroutine
  that yields between trials after `M.sliceMs` per frame, with PoB's calc caches swapped for
  its own while it runs, so PoB keeps drawing and the build on screen needs no recalc. It loads `lua/lookup.lua` (`look_*` game-data searches over PoB's loaded
  tables incl. the spectre and beast library for `find_spectres`/`spectre_info`, `look_spares`/`look_crafts` (stored items and the slots they fit, crafts from a worn item's affix list) for `optimize_build`, `look_config`, `look_quests` (quest reward passives with their pick-one options, weapon-set-only passives), `code_*` build codes and PoB's build-site list) and
  `lua/character.lua` (`char_*`: drives PoB's Import tab) and `lua/plan.lua` (`wi_links`, `wi_steps`:
  a session's allocated tree and PoB's Required Level per step via `EstimatePlayerProgress`;
  `lvl_check`: full calc at an earlier level; `party_export`: PoB's Export Support text). Result keys `id`/`ok` come
  back as `result_id`/`result_ok`. Status and log: `.state/bridge-status.txt`, `.state/bridge.log`.
* **Plugin** (`lua/plugin/main.lua`): the "pob2-mcp" button in PoB's build tab (status,
  on/off, build summary).
* **Python** (`src/pob2_mcp`): `server.py` MCP tools (`analyze_build` composes `build_warnings`, `fix_gaps`, `rank_items`, `rank_allocated` and `evaluate_scenarios`); `control.py` inject/detach/start/
  stop/restart/version; `app.py` the window (tkinter, closes to a pystray tray icon,
  settings in `.state/app-settings.json`; shows the pob2-mcp version, the installed bridge version and the one PoB runs, flagging a mismatch); `updater.py` (exe self-update from this repo's
  GitHub releases: public API, no token; verifies size, the asset's `digest` SHA-256 and the
  `MZ` header; swaps by renaming the running exe to `.old`, relaunches with
  `POB2_MCP_UPDATED_FROM`/`POB2_MCP_WAIT_PID`, the new instance waits, deletes `.old` and
  re-injects); `agents.py` the HTTP link server
  (127.0.0.1:49572) and desktop shortcut; `undo.py` edit history in `.state/undo/`;
  `live*.py` bridge client and verified push; `framepump.py` (while a reply is awaited,
  posts `WM_MOUSEMOVE` to a minimised or background PoB so its frame loop keeps polling
  the bridge; `POB2_MCP_FRAME_PUMP=0` turns it off); `pob_calc.py`, `pob_whatif.py`; `objective.py` (goals and limits for
  `evaluate_many` and `rank_*`: weighted percent score, limit checks); `tree_opt.py`
  (`optimize_tree`'s search: greedy steps and respec swaps in a what-if session, then the
  change list checked with PoB's full calculation); `build_opt.py` (`optimize_build`: supports, uniques, anoints, spares and crafts as candidates
  measured once and shortlisted, then gem and item swaps in a what-if session alternating with
  `tree_opt` passive phases, full-calc check and trim; later runs ban earlier runs' biggest swap);
  `level_plan.py` (`leveling_plan`: peel the finished tree by least loss per point, reverse it);
  `party.py` (the Party tab's `<ImportedBuffs>` text, written verbatim); the
  byte-faithful file layer `xmlio.py`, `parser.py`, `models.py`, `api.py`, `itemtext.py`,
  `validation.py`, `diff.py`, `build_diff.py` (`diff_builds`) (PoB's `"nil"` values mean "not set").

## Working here

* Python: `.venv\Scripts\python.exe` (3.14), package installed editable: `pip install -e ".[dev]"`.
* Tests: `.venv\Scripts\python -m pytest`.
* CLI: `pob2-mcp serve [--transport streamable-http] [--port N] | app | shortcut | status |
  inject | detach | start | stop | restart | version | parse | validate | diff`.
* Changes to `lua/*.lua` need a PoB restart (`pob2-mcp restart`) to load; test new Lua
  first with the bridge's `eval` (`dofile` the file into a fresh table). The MCP server
  must be restarted by its client.
* Runtime state is in `.state/` (ignored).
