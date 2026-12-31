# CLAUDE.md

Guide for agents working on this code. User-facing docs: `README.md`, and the tool
reference `docs/tools.md` (overview) with one page per group in `docs/tools/` (tools only,
no internals). Open work is in `docs/todo.md`, a local file that is never committed and
never mentioned in other docs.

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
6. **Never reassign `main.modes["BUILD"]` in an `eval`**, not even with a restore: PoB
   then shows the hidden copy and the open build's unsaved changes are lost. Give the
   handler a session parameter instead.
7. Keep the compatibility code for the project's old names (PoBLink, PoB MCP, PoE Builder):
   old hook markers and globals, the old `%LOCALAPPDATA%\PoBLink` state, the old `poblink`
   Claude entry, old `POBLINK_*` environment variables. Old installs still rely on it.

## How it works

Targets Path of Building for Path of Exile 2 ("Path of Building 2", 0.27+, checked with 0.28.1) and PoE2 1.0.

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
* **Bridge** (`lua/bridge.lua`): TCP `127.0.0.1:49571`, one JSON object per line, polled
  each frame. The first line of a connection must carry `key`, the text in `~/.pob2-mcp/bridge-key`
  (`live.bridge_key()` makes it; the bridge only reads it), else it is closed. Workers have no port and
  need none. Result keys `id`/`ok` come back as `result_id`/`result_ok`. Status and log:
  `.state/bridge-status.txt`, `.state/bridge.log`.
  * Commands: `ping`, `info`, `read`, `write`, `save`, `reload`, `calc` (hidden build
    object), `wi_*` (what-if with PoB's fast calculator), `lib_*` (build folder via
    `main.buildPath`, `..` refused, unsaved-change guard), `enable`/`disable`, `eval`
    (debug, CPU-limited), `quit`.
  * `main:SetMode` only queues a build switch. `write`, `reload`, `lib_open` and `lib_new`
    run as jobs that answer once the build is open (`switchBuild`); other requests wait
    meanwhile. Any command takes `expect` (build name or path); `write` takes the `open_id`
    from `read`. Tools expose it as `expected_build`. Load hidden builds with `hiddenBuild`
    only: a failed load would otherwise close the build on screen.
  * Stats one level down in PoB's output are named `MainHand.*`, `OffHand.*`, `Minion.*`
    (`statOf`). Infinity is sent as null and is `math.inf` in Python (`pob_calc.numbers`).
  * `wi_tree` gives a what-if session's own tree (reachable paths, allocated nodes) for the
    tree search. Session full calcs go through `wiFullCalc`, which re-equips charms PoB's
    `ReconcileCharmSlots` took off while a change lowered the charm limit.
  * `wi_eval` runs as a frame-sliced job (`M.jobHandlers`, `M:runJobs`): a coroutine that
    yields between trials after `M.sliceMs` per frame, with PoB's calc caches swapped for
    its own, so PoB keeps drawing and the build on screen needs no recalc. A trial's `undo`
    list always runs, also when it could not be set up. PoB's calculator mode does not write
    `supportEffect`/`displayEffect` on gems but reads them for Spirit (Blasphemy's curse count,
    spectres, companions), so `wiLinkGems` fills them from `calcs.initEnv` for changed groups.
    Trials have `FullDPS` only with `full_dps` (`WhatIf.full_dps`, set when the objective uses
    it): PoB then calculates every skill marked for it. PoB gives some minions an infinite
    DPS; `objective.py` never ranks by one.
  * It loads `lua/lookup.lua` (`look_*` game-data searches over PoB's loaded tables: gems,
    uniques, mods, passives, the spectre and beast library, `look_spares`/`look_crafts` for
    `optimize_build`, `look_config`, `look_quests`; `code_*` build codes and PoB's
    build-site list), `lua/character.lua` (`char_*`: drives PoB's Import tab; `char_download`/`char_data` download a character on a
    stand-in for the Import tab, so the screen does not change, and `apply_character` imports it into an empty
    hidden build: no `char_` prefix, those commands always go to PoB on screen) and
    `lua/plan.lua` (`wi_links`, `wi_level`: a session's allocated tree and PoB's Required
    Level for it via `EstimatePlayerProgress`; `lvl_check`: full calc at an earlier level, with
    `export` also that copy's XML;
    `party_export`: PoB's Export Support text; `banner_facts`: how strong PoB makes each banner aura) and `lua/checks.lua` (`shared.flags`: the lines
    of PoB's "Warnings" badge for a hidden build, and supports of one family in a group;
    returned by `wi_open`, `wi_apply` and `calc` with `flags`; also item lines and
    custom modifiers PoB cannot read, idle supports, item-granted groups it counts). `plan.lua` loads `lua/sets.lua`
    (`set_manage`: PoB's set services and tree list; `set_class`; `set_loadout`; `set_variant`:
    sets switched on a hidden copy, because loading XML with other sets active keeps items that
    switching takes off). `lua/character.lua` loads `lua/planner.lua` (`planner_*`: PoB's own
    `.build` export and Import tab functions), and `lua/skills.lua` (`skill_options`,
    `skill_monster`: the choices PoB offers for a skill). PoB counts gems in a global
    table (`GlobalGemAssignments`), so `countGems` runs before each such calculation.
  * `lookup.lua` loads `lua/sources.lua` (`look_sources` for `audit_config`: which switched-on buffs and debuffs a
    line of the build causes, by PoB's texts and its reading of them; no table of sources) and `lua/tabs.lua` (`power_report`: the Compare tab's `ComparePowerBuilder` on a
    hidden copy; `look_bosses`: boss skill presets and the enemy values PoB fills in;
    `look_crafting`: essences, liquid emotions, runeforging). `look_breakdown` takes `buff_mode`,
    the Calcs tab's mode, on a hidden copy.
* **PoB 0.27 specifics.** Quest rewards are tree nodes (`isQuestReward`, `isFreeAllocate`:
  free, standing alone); they are left out of `wi_tree` and stay fixed in `wi_links`. Seven
  are pick-one (`isMultipleChoiceVariant`), saved as `<Overrides><VariantOverride>` and
  set by `edit_build`'s `choose` change. Charm slots are 1 to 6.
* **PoB 0.28 specifics.** The item type Shield became Buckler, Targe, Crest Shield and Tower Shield, and
  Quarterstaff left Staff. Look kinds up by the tags of the base (`isKind` in `lookup.lua`), not by `type`.
* **One item, many users.** PoB stores an item once; item sets and trees point at it by id. Before changing
  or removing an `<Item>`, ask `items.uses(id)` (as `live_edit.set_item` and `remove_item` do).
* **Tree jewels** are saved per passive tree (`<Spec><Sockets>`), not in the item set. `api.py` offers them
  as slots `Jewel <passive id>`; use `items.worn()` for everything worn.
* **Weapon-set passives.** A spec lists them in `<WeaponSet1..3 nodes>` (they are also in
  `nodes`); PoB's calculator reads `node.allocMode`. `allocate` with `weapon_set` mirrors
  `PassiveSpec:AllocNode` (ascendancy passives, keystones, jewel sockets stay in the main
  tree; `look_weapon_set` says which). The 7 Master at Arms `isOnlyWeaponSet` passives are
  also `isFreeAllocate` and need a weapon set; one per parent and set. In `wi_eval` a
  trial's `alloc_mode` (one set, or `{nodeId: set}`) sets `allocMode` on the added nodes
  around the calculation. PoB charges the main tree plus the fullest set, so a set with fewer
  passives has free room; `wi_tree` with `weapon_sets` offers paths per set and
  `tree_opt.WeaponSets` prices them.
* **Plugin** (`lua/plugin/main.lua`): the "pob2-mcp" button in PoB's build tab (status,
  on/off, build summary).
* **Python** (`src/pob2_mcp`):
  * MCP tools: `tools/`, one module per docs page (`setup`, `build`, `compare`,
    `rankings`, `optimise`, `game_data`); `jewels` (`rank_jewel_sockets`)
    belongs to the rankings page; `planner`, `skill_options` and `character` (login, list, import through
    PoB's Import tab) belong to the build page, `party` (`rank_party`) to the
    optimise page; the compare
    group also has `solve` (`solve_for`, `fix_gaps`), `sets` (`manage_set`, `change_class`,
    notes on the build page, `compare_sets` on the compare page) and `checks` (`analyze_build`
    composes `build_warnings`, `fix_gaps`,
    `rank_items`, `rank_allocated` and `evaluate_scenarios`). Shared parts: `common` (the
    `mcp` object, instructions, bridge request, `_safe`), `changes` (applying `edit_build`
    changes; `edit_saved` for a saved build), `evaluate` (trials with the fast calculator). Call another module's function
    through the module (`common._request`, `rankings_tools.rank_items`), and use
    `common.Bridge` / `common.WhatIf`, so tests can replace them in one place.
  * Server and app: `server.py` starts the MCP server; `prompts.py` MCP prompts; `cli.py` + `core_cli.py` the command line; `app.py` the window (tkinter, closes
    to a pystray tray icon, settings in `.state/app-settings.json`, shows the pob2-mcp,
    installed bridge and running bridge versions); `importer.py` the window's "Import a
    build" box (`import_code` is shared with `import_build`, which passes `check`: PoB calculates the
    document before it is written); `agents.py` the HTTP link server (127.0.0.1:49572), "Add to Claude" and the
    desktop shortcut.
  * PoB control: `control.py` inject/detach/start/stop/restart/version and the version
    guard (bridge version on disk vs the one PoB runs); `live*.py` bridge client and
    verified push; `framepump.py` (while a reply is awaited, posts `WM_MOUSEMOVE` to a
    minimised or background PoB so its frame loop keeps polling; `POB2_MCP_FRAME_PUMP=0`
    turns it off); `undo.py` edit history in `.state/undo/`, for saved files apart in `.state/undo/files/`.
  * `updater.py`: exe self-update from GitHub releases of `pfrancug/pob2-mcp` (public API,
    no token; verifies size, the asset's `digest` SHA-256 and the `MZ` header; renames the
    running exe to `.old`, relaunches with `POB2_MCP_UPDATED_FROM`/`POB2_MCP_WAIT_PID`; the
    new instance waits, deletes `.old` and re-injects).
  * Measuring and searching: `pob_calc.py`, `pob_whatif.py`; `objective.py` (goals and
    limits for `evaluate_many` and `rank_*`: weighted percent score, limit checks);
    `legality.py` (compares those flags with the build's own: a search step that adds or
    worsens a problem is refused); `tree_opt.py` (`optimize_tree`: greedy steps and respec swaps in a what-if session,
    once with paths of up to 4 points and once with up to 8, then
    the change list checked with PoB's full calculation); `build_opt.py` (`optimize_build`:
    supports, uniques, anoints, spares and crafts measured once and shortlisted, then gem
    and item swaps alternating with `tree_opt` passive phases, full-calc check and trim;
    later runs ban earlier runs' biggest swap); `level_plan.py` (`leveling_plan`: peel the
    finished tree by least loss per point, reverse it; from the highest checkpoint down, each in a
    session at its own level, so trees nest and nothing is refunded); `item_labels.py` (puts `{tags:}`/`{range:}` that item text lost back, for `edit_build`
    items and `evaluate_many` trials only: texts from PoB itself stay as they are);
    `ingame.py` (numbers the player read in game, one JSON file per test in `.state/ingame/` with
    each option's build XML; compares winners; its tools are in `tools/ingame.py`, compare group);
    `party.py` (the Party tab's
    `<ImportedBuffs>` text, written verbatim).
  * `pob_versions.py` (`remember_builds`, `compare_pob_versions`; tools in `tools/versions.py`,
    compare group): `inject` keeps each PoB version's data files in `.state/pob-versions/<version>.zip`,
    because an update overwrites them; `<version>.builds.json` holds remembered builds (XML and PoB's
    numbers). `lua/versions.lua` (`ver_diff`, a frame-sliced job) runs both versions' data files in an
    empty environment with stand-ins for `mod`, `flag`, `skill`, `SkillType`, ... and compares record by
    record. A data file that uses a new global lands in `could_not_compare`: add a stand-in to `newSide`.
  * `engine.py` (`Sessions`, `Pool`, `ParallelWhatIf`; extra workers for `optimize_tree` and `optimize_build` only): worker
    processes (`engine_worker.py`, the exe's hidden `engine-worker` command) load PoB's `lua51.dll` with ctypes and run
    PoB's own files without a window through `lua/headless.lua`, which stands in for SimpleGraphic, refuses every file
    write and hands `bridge.lua` its requests over stdin/stdout. Trials are shared out, changes made in every worker. The
    first session must equal that of the PoB they are checked against (the hidden PoB of `background.py`, else the one
    on screen; `_same`), else, or when workers fail, the search runs in that PoB (`slower_because`). Workers never read `Settings.xml` (sign-in data): options that change numbers come from the
    running PoB (`_OPTIONS`); add one there when PoB gets a new one. `tests/conftest.py` sets `POB2_MCP_WORKERS=0`.
  * `background.py`: tool calls in one hidden PoB (an `engine.Worker`) that stays open for 15 idle minutes. A tool passes
    `build` to `common._safe` ("": a snapshot of the open build, else a path in the build folder); inside,
    `common.Bridge`, `_request`, `calculate` and `WhatIf` reach the hidden PoB, and `LiveSession`, `common.LiveBridge`,
    `lib_*`, `code_*` and `char_*` always PoB on screen. `headless.lua`'s `worker_load` makes the build the worker's own
    open one. When the worker dies the body runs again on screen, so it must have no side effects;
    `optimise._Work` keeps a finished search and the clock for that run, and the snapshot `apply` is compared with.
    `changes.edit_saved` changes a saved build's file: the hidden PoB makes and measures the change inside
    `background.run`, and Python writes the file once afterwards (backup, comparison with the bytes read, replace,
    undo step). It keeps the file's own text and takes only the sections PoB changed.
    `tests/live/background.py` (`--tools all`) compares the answers of both; run it after a change to either.
  * `new_problems` (`edit_build`, `compare_changes`, `compare_options`): `common._checked` has PoB calculate with
    `flags`, `legality.new_problems` compares before and after by content, as group numbers move. `calc`'s flags also
    have `idle_gems` and `skills_off` (PoB's `disableReason`).
  * `diagnostics.py`: text notes, never numbers. `EFFECTS` is the table of what PoB does not
    count, each row with its source, checked with PoB `CHECKED_WITH`: re-check it after a PoB
    update. `notes(xml, result)` gives a tool's `not_modelled` and `damage_notes` (`get_stats`
    has them through `common._calc(skills=True)`); `party=True` adds the party-only rows.
  * `pairing.py` (`pair`): which skill group is which when a change or a PoB version adds or drops some (`legality.py`
    from `flags.groups`, `pob_versions.py`). Never match groups by number.
  * `banners.py`: the one place where PoB's number is not the last word. `in_game_copy` writes a hidden copy whose
    banners are as strong as in game (custom modifiers and `bannerPlanted`), PoB calculates it, and `get_stats`,
    `evaluate_scenarios`, `analyze_build` and `rank_party` show both. PoB 0.28 applies
    Enduring Legacy's penalty itself (`banner_facts` then gives `legacy_more` 0), 0.27 does not. Re-check after a PoB
    update: once PoB adds the two increases, that part of the correction must go.
  * Byte-faithful file layer: `xmlio.py`, `parser.py`, `models.py`, `api.py`,
    `itemtext.py`, `validation.py`, `diff.py`, `build_diff.py` (`diff_builds`),
    `constants.py`. PoB's `"nil"` values mean "not set".

## Working here

* Python: `.venv\Scripts\python.exe` (3.14; the release build uses 3.13;
  `requires-python >=3.10`), package installed editable: `pip install -e ".[dev]"`.
* Tests: `.venv\Scripts\python -m pytest`. The tests of `lua/*.lua` use the installed PoB's `lua51.dll`;
  on GitHub they use `runtime/` from PoB's public repository (`test.yml`, `POB2_MCP_TEST_RUNTIME`).
* Reference builds: `.venv\Scripts\python tests/live/reference.py` has the running PoB calculate the
  made-up builds in `tests/live/builds/` and compares them with PoB's stored numbers
  (`tests/live/expected.json`). Run it after a PoB update or a bridge change; `--update` stores new
  numbers once the differences are understood. Never add a real character's build there.
* CLI: `pob2-mcp serve [--transport streamable-http] [--port N] | app | shortcut | status |
  inject | detach | start | stop | restart | version | parse | validate | diff`.
* Changes to `lua/*.lua` need a PoB restart (`pob2-mcp restart`) to load; test new Lua
  first with the bridge's `eval` (`dofile` the file into a fresh table). Bump `version` in
  `lua/bridge.lua` when the bridge changes, so the version guard notices. The MCP server
  must be restarted by its client.
* **If an installed `pob2-mcp.exe` is running**, it owns the hooks: they point at its copy
  in `%LOCALAPPDATA%\pob2-mcp\lua`, and it rewrites hooks that point at the repo. Don't
  stop the user's exe. To test repo Lua, swap the bridge in PoB's memory through `eval`
  (`_G.Pob2McpBridge.stopped = true`, close its `server`, `dofile` the repo's
  `lua/bridge.lua`); it lasts until PoB restarts. Edit tools refuse while the exe owns
  the hooks.
* Runtime state is in `.state/` (ignored): the repo's in development, the exe's in
  `%LOCALAPPDATA%\pob2-mcp\.state`.
* **Adding or changing a tool**: put it in its group's module in `tools/`, document it on its group page in `docs/tools/`, add it to
  the overview table in `docs/tools.md`, keep the tool count in the README's MCP shield
  right, and add a line under `[Unreleased]` in `CHANGELOG.md`.
* **Releasing**: set the version in `pyproject.toml` and `src/pob2_mcp/__init__.py`, turn
  `[Unreleased]` into a dated `[x.y.z]` section, then push tag `vx.y.z`. The release
  workflow checks the tag against `pyproject.toml` and the changelog, runs the tests,
  builds `pob2-mcp.exe` and publishes it with that changelog section as the notes.
