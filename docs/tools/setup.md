# Setup and build library

[← All tools](../tools.md) · **Setup and build library** · [The open build](build.md) · [Compare and check](compare.md) · [Rankings](rankings.md) · [Optimise and plan](optimise.md) · [Game data](game-data.md)

Connect PoB, start and stop it, and manage the builds in its build list.

## Control

| Tool | Does |
|---|---|
| `pob_status` | Hooks injected? PoB running? Bridge answering, switched on, clients, last command. Which build is open (`open_build`), with a warning if PoB shows a hidden copy instead of one of your builds. Whether the hidden PoB is running, which build it holds and how much memory it uses (`hidden_pob`). Says what to do when something is missing. If a PoB update replaced `Main.lua`, it puts the hooks back by itself (never after a deliberate detach) and says PoB needs a restart. |
| `pob_inject` | Adds or repairs the hook block in PoB's `Modules/Main.lua` (a backup copy is kept). Needs a PoB restart. Closes the hidden PoB. |
| `pob_detach` | Removes only our lines. Needs a PoB restart. |
| `pob_start` | Starts PoB if it is closed and waits for the bridge. |
| `pob_stop(force=false)` | Closes PoB like its close button. If PoB stays open (it asks about unsaved work), it is left open unless `force=true`, which kills it and loses unsaved work. Closes the hidden PoB. |
| `pob_restart(force=false)` | Stop, then start. Closes the hidden PoB. |
| `pob_version(check_latest=true)` | Installed version, version the hooks were applied to, latest GitHub release, whether a staged update is real or only our hook. |
| `bridge_switch(on)` | Off: PoB stays open, the bridge refuses everything but status and the switch. Same as the switch in the pob2-mcp window. |

## Library (PoB's build folder)

Paths are relative to PoB's build folder (`Documents/Path of Building (PoE2)/Builds/`
by default), with or without `.xml`; `..` is refused. PoB does the work, the same way
its own build list does.

| Tool | Does |
|---|---|
| `list_builds(folder="", recursive=true)` | Builds and folders with modification times, each build's level, class and ascendancy, and which file is open (`open`; its entry has `open: true`). |
| `open_build(path, discard_unsaved=false)` | Opens a saved build and answers once it is open, with its name, file, level and class. An error means it did not open (PoB's reason is given), so later edits have no build to go to. Refuses when the open build has unsaved changes. Use it to show a build; other tools take a saved build as `build`, without opening it. |
| `new_build(name, xml="", discard_unsaved=false)` | Opens a new empty build, or one from build XML, and answers once it is open. Unsaved until `save_build_as`. |
| `save_build_as(path, overwrite=false, expected_build="")` | Saves the open build under a new path; creates folders; refuses to overwrite another build unless `overwrite=true`, which copies the old file to the backups first. |
| `move_build(path, to)` | Renames or moves a saved build. |
| `delete_build(path, confirm=false)` | Deletes a build file after copying it to the backups (`~/.pob2-mcp/backups`). Ask the user, then `confirm=true`. |
| `create_folder(path)` / `delete_folder(path, confirm=false)` | Folder delete only works on empty folders. |
