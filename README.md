# pob2-mcp

[![Latest release](https://img.shields.io/github/v/release/pfrancug/pob2-mcp?label=release)](https://github.com/pfrancug/pob2-mcp/releases/latest)
[![Release build](https://img.shields.io/github/actions/workflow/status/pfrancug/pob2-mcp/release.yml?label=release%20build)](https://github.com/pfrancug/pob2-mcp/actions/workflows/release.yml)
[![Downloads](https://img.shields.io/github/downloads/pfrancug/pob2-mcp/total)](https://github.com/pfrancug/pob2-mcp/releases)
[![Licence: GPL-3.0](https://img.shields.io/badge/licence-GPL--3.0-blue)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Windows](https://img.shields.io/badge/platform-Windows-0078D6)](#get-started)
[![Path of Building PoE2 0.27](https://img.shields.io/badge/Path%20of%20Building%20PoE2-0.27-orange)](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2)
[![MCP server](https://img.shields.io/badge/MCP-server-8A2BE2)](https://modelcontextprotocol.io)

**Give your AI agent the keys to Path of Building.**

Ask your agent "import my character and find me 300 more life", "which of these two
helmets is better for me?", or "is my DPS against Uber bosses better with Martial
Tempo or Fork?". It opens the build in the Path of Building you already use, tries the change and answers
with **Path of Building's own numbers**. Nothing is guessed, and nothing is estimated
by the AI.

## What your agent can do

* **Import your character from the game** in one step: passive tree, jewels, items,
  skills and quest rewards, straight from your Path of Exile account.
* **Read any build**: skills, gems, items, passives and every stat PoB calculates, including each skill's own damage and speed.
* **Try before you change**: compare gear swaps, gem choices, passives or levels side
  by side, see exactly what differs between two builds, or ten options at once ranked by DPS, life or anything else.
* **Rank hundreds of options in seconds**: every reachable passive, every support gem,
  every anoint, or up to 1000 custom trials, measured by PoB and sorted by DPS, life or
  any stat. Top picks are re-checked with PoB's full calculation.
* **Find out what things are worth**: what each equipped item, each mod on an item and
  each allocated passive adds to your build, ranked by DPS, life or a weighted goal, with
  limits such as "resistances capped" or "EHP drops at most 5%".
* **Optimise your passive tree**: spend unspent points or move points elsewhere, and get
  the best few trees back, each checked with PoB's full calculation and ready to apply.
* **Optimise the whole build**: passives, support gems, unique items and the amulet
  anoint searched together, with the best few builds returned, each checked with PoB's
  full calculation and ready to apply.
* **Apply the winner in one step**: the optimisers can put the result you pick straight
  into the open build, with PoB's numbers before and after and one undo.
* **Plan your leveling**: the order to take your passives in, the character level each
  step needs, and PoB's numbers at earlier levels with only the gems and items you can
  use there.
* **Play support**: see what a support build gives its party, and put it into your
  Party tab with the numbers before and after.
* **Use what you already have**: the build optimiser also tries the spare items stored in
  your build and one crafted mod on your magic and rare items.
* **Look up spectres and beasts**: PoB's own library with resistances, reservation and skills.
* **Get a one-call report**: PoB's warnings, your gaps and what closes them, your weakest
  items and least valuable passives, and how the build fares against mapping, boss and
  pinnacle enemies, all from PoB's own numbers.
* **Answer "what do I need?"**: how much resistance, life or damage a goal takes, what
  closes your resistance and attribute gaps, and how PoB arrived at any number.
* **See how it holds up**: your build against mapping, boss, pinnacle and uber enemies side
  by side, PoB's own warnings, and what your Configuration tab assumes.
* **Edit for real**, with undo: swap items, change gems, allocate passives, set the
  level, take quest reward passives, flip config options such as boss type or
  "always moving".
* **Find things**: gems, uniques, item mods with tiers, passives near your tree and the
  exact path to reach them, through or around passives you choose.
* **Switch sets**: passive trees, item sets, skill sets, config sets and loadouts.
* **Keep your builds tidy**: open, create, save, rename, move and delete builds and
  folders in PoB's own build list, with backup copies before anything is overwritten.
* **Share and import**: build codes and links from pobb.in, poe.ninja, Maxroll and the
  other sites PoB supports.

All of it runs on your own computer, next to Path of Building. Your builds never leave
your machine unless you ask your agent to share one.

## Get started

You need Windows and [Path of Building Community (PoE2)](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2).

1. Download **pob2-mcp.exe** from the [latest release](../../releases/latest) and run it.
   In the window, click **Inject** to connect Path of Building (PoB restarts once).
2. Using Claude Code or the Claude Desktop app? Click **Add to Claude** and you're done
   (reopen Claude Desktop once).
3. Any other agent: click **Copy** next to the MCP link and paste it into your agent as
   an MCP server. The link is local, so it works with agents running on your computer,
   not with web connectors such as claude.ai in the browser.

That's it. The dot in the window turns green when Path of Building is connected. The
link works while pob2-mcp is running: closing the window keeps it in the tray, and
right-clicking the tray icon lets you exit.

To save a build someone shared, paste its code or link (poe.ninja, pobb.in, Maxroll...)
into the **Import a build** box, pick a folder of PoB's build list or type a new name, and
click **Import**. pob2-mcp saves it there (never over an existing file) and clears the box;
the folder stays selected for the next one. Path of Building must be connected. The build
you have open in PoB is not touched.

pob2-mcp checks for new versions on its own. When one is out, the window shows it: click
**Update** and pob2-mcp downloads it, checks it and restarts, with Path of Building still
connected. You can switch off the check, or let updates install without a click.

## Tools

65 tools in groups: control, build library, open build, compare, rankings, tree and build optimisers, build report, leveling
plan, party play, goals and gaps, checks, sets, config, character import, build codes and game data, plus ready-made
workflow prompts. The full list: [docs/tools.md](docs/tools.md).

## Licence

[GNU General Public License v3.0](LICENSE). Copyright (c) 2026 Piotr Francug. Not
affiliated with or endorsed by Grinding Gear Games or the Path of Building Community.

pob2-mcp was called PoBLink up to version 0.7.0.
