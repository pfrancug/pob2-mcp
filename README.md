<div align="center">

# pob2-mcp

**Path of Building 2 for your AI agent.**<br>
Ask in plain words. Get answers in Path of Building's own numbers.

[![Release](https://img.shields.io/github/v/release/pfrancug/pob2-mcp?style=flat-square&color=2ea44f)](https://github.com/pfrancug/pob2-mcp/releases/latest)
[![Build](https://img.shields.io/github/actions/workflow/status/pfrancug/pob2-mcp/release.yml?style=flat-square&label=build)](https://github.com/pfrancug/pob2-mcp/actions/workflows/release.yml)
[![PoE 2: 1.0.1](https://img.shields.io/badge/PoE_2-1.0.1-a8282a?style=flat-square)](https://pathofexile2.com)
[![PoB 2: 0.28.1](https://img.shields.io/badge/PoB_2-0.28.1-c97a28?style=flat-square)](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2)
[![MCP](https://img.shields.io/badge/MCP-87_tools-8a5cf6?style=flat-square)](docs/tools.md)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078d4?style=flat-square&logo=windows&logoColor=white)](#quick-start)
[![Licence: GPL-3.0](https://img.shields.io/badge/licence-GPL--3.0-blue?style=flat-square)](LICENSE)

[Quick start](#quick-start) · [Features](#features) · [All tools](docs/tools.md) · [Changelog](CHANGELOG.md)

</div>

---

```text
> import my character and find me 300 more life
> is Rapid Attacks or Fork better against Uber bosses?
> optimise my tree for EHP, then plan my leveling order
```

Your agent works with the Path of Building you already use: it tries the change in a hidden
copy, so your screen stays yours, and answers with **PoB's own calculation**. The AI never
estimates a number.

> [!IMPORTANT]
> Made for **Path of Exile 2 version 1.0** and **Path of Building 2** (Path of Building Community for PoE2, 0.27 or newer).
> It is not for Path of Exile 1, the original Path of Building, or earlier Path of Exile 2 versions.

## Features

| Feature | What your agent can do |
|---|---|
| 📥 **Import** | Your character straight from your PoE account, or any build code or link (poe.ninja, pobb.in, Maxroll), saved to your build list. |
| ⚖️ **Compare** | Gear, gems, passives and levels side by side, or two whole builds diffed. |
| 📊 **Rank** | Every reachable passive, support gem or anoint, measured by PoB in seconds. |
| 🌳 **Optimise** | The passive tree or the whole build (gems, uniques, anoints, spare items, crafts), applied in one step. |
| 🩺 **Report** | PoB's warnings, resistance and attribute gaps and what closes them, and how the build holds up against bosses. |
| 🪜 **Plan** | The order to take passives in while leveling, with PoB's numbers at each checkpoint. |
| ✏️ **Edit** | Items, gems, passives (weapon sets too), quest rewards and config, with undo. The open build is not saved until you say so; a saved build can be changed without opening it, with a backup. |
| 🗂️ **Organise** | Open, save, rename and move builds in PoB's own build list. |

## Quick start

> Needs Windows and [Path of Building 2](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2) (Path of Building Community for PoE2).

1. Download **`pob2-mcp.exe`** from the [latest release](https://github.com/pfrancug/pob2-mcp/releases/latest) and run it.
2. Click **Inject** to connect Path of Building. PoB restarts once.
3. Click **Add to Claude** for Claude Code or Claude Desktop. For any other agent, click **Copy** and add the link as an MCP server. The link is local, so it works with agents on your computer, not with claude.ai in the browser.

The dot turns green when PoB is connected. pob2-mcp keeps running in the tray and updates itself.

## How it works

```mermaid
flowchart LR
    A[Your AI agent] -- MCP --> B[pob2-mcp]
    B -- local link --> C[Path of Building]
    C -- PoB's numbers --> B
```

Everything runs on your computer. Your builds never leave it unless you ask your agent to share one.

## Licence

[GPL-3.0](LICENSE) © 2026 Piotr Francug.<br>
<sub>Not affiliated with or endorsed by Grinding Gear Games or the Path of Building Community.</sub>
