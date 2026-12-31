"""Path of Building's data per version, kept so two versions can be compared after an update.

PoB replaces its own files when it updates, so the files a comparison needs are copied
aside, once per version: ``.state/pob-versions/<version>.zip`` (data files, the newest
passive tree, the changelog and a hash of each code file). ``<version>.builds.json`` holds
PoB's numbers for the builds the player asked to remember, each with the build's XML, so
the same build can be calculated again by a later version.

The comparison itself is done by ``lua/versions.lua`` in the running PoB. This module only
stores, words and matches: no number is calculated here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import zipfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from . import control
from .api import Build
from .pairing import pair

#: the data files the comparison reads
DATA_GLOBS = ("Data/*.lua", "Data/Skills/*.lua", "Data/Bases/*.lua", "Data/Uniques/*.lua",
              "Data/Uniques/Special/*.lua")
#: files that say nothing about a build's numbers, or are made from the others
IGNORED = {"Data/FlavourText.lua", "Data/ModCache.lua", "Data/QueryMods.lua", "Data/TradeSiteStats.lua",
           "Data/WorldAreas.lua", "Data/Assets.lua", "Data/Skills/SkillAssets.lua", "Modules/Main.lua"}
CODE_GLOBS = ("Data/*.lua", "Modules/*.lua", "Classes/*.lua")
#: code that decides PoB's numbers
CALCULATION = re.compile(r"^Modules/(Calc(?!Breakdown|Sections)|ModParser|ModTools|ConfigOptions|Data|Item|StatDescriber)|"
                         r"^Classes/(Mod|PassiveSpec|PassiveTree\.|Item\.)")
#: data files the comparison goes through record by record
COMPARED = re.compile(r"^Data/(Gems|Minions|Spectres|SkillStatMap|ModRunes|ModItem|ModItemExclusive|ModFlask|ModCharm|"
                      r"ModJewel|ModCorrupted|ModVeiled|ModBloodmarked|ModAssassinCoin|ModIncursionLimb)\.lua$")
#: a change to how PoB reads one stat, seen in this many gems, is told once
SHARED_FROM = 10
READS = "how PoB reads "

_lock = threading.Lock()


def _dir() -> Path:
    return control.STATE_DIR / "pob-versions"


def _file(version: str, suffix: str) -> Path:
    if not re.fullmatch(r"\w[\w.+-]*", version):
        raise ValueError(f"'{version}' is not a Path of Building version such as 0.27.0")
    return _dir() / f"{version}{suffix}"


# ---------------------------------------------------------------------------
# keeping a version
# ---------------------------------------------------------------------------


def _tree_versions(root: Path) -> List[str]:
    """Passive tree versions with data, oldest first."""
    found = [p.parent.name for p in root.glob("TreeData/*/tree.lua") if re.fullmatch(r"\d+_\d+", p.parent.name)]
    return sorted(found, key=lambda name: tuple(int(n) for n in name.split("_")))


def _data_files(root: Path) -> List[str]:
    files = {p.relative_to(root).as_posix() for pattern in DATA_GLOBS for p in root.glob(pattern)}
    return sorted(files - IGNORED)


def _hashes(root: Path) -> Dict[str, str]:
    """Hash of each data and code file, the same whatever its line endings."""
    files = {p.relative_to(root).as_posix(): p for pattern in CODE_GLOBS for p in root.glob(pattern)}
    return {rel: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for rel, path in sorted(files.items()) if rel not in IGNORED}


def keep(directory: Optional[Path] = None) -> Optional[str]:
    """Copy the installed version's files aside unless they already are. Returns the version."""
    root = control.pob_dir(directory)
    version = control.installed_version(root)["version"]
    if not version or not (root / "Data" / "Gems.lua").is_file():
        return None
    target = _file(version, ".zip")
    with _lock:
        if target.exists():
            return version
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(f".{os.getpid()}.tmp")
        try:
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                files = _data_files(root) + [f"TreeData/{name}/tree.lua" for name in _tree_versions(root)[-1:]]
                for rel in files + [name for name in ("changelog.txt",) if (root / name).is_file()]:
                    archive.write(root / rel, rel)
                archive.writestr("hashes.json", json.dumps(_hashes(root)))
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return version


def kept() -> List[str]:
    """The versions kept so far, oldest first."""
    return sorted((p.name[:-4] for p in _dir().glob("*.zip")), key=control._version_key)


def previous(version: str) -> Optional[str]:
    """The newest kept version older than `version`."""
    older = [v for v in kept() if control._version_key(v) < control._version_key(version)]
    return older[-1] if older else None


# ---------------------------------------------------------------------------
# opening a version
# ---------------------------------------------------------------------------


@dataclass
class Source:
    """One version's files on disk, for as long as `source()` is open."""

    version: str
    root: Path
    hashes: Dict[str, str]
    changelog: str = ""
    trees: List[str] = field(default_factory=list)
    installed: bool = False

    def files(self, tree: Optional[str]) -> List[str]:
        return _data_files(self.root) + ([f"TreeData/{tree}/tree.lua"] if tree else [])


def _read(root: Path, version: str, installed: bool = False) -> Source:
    changelog = next((p for p in (root / "changelog.txt", root.parent / "changelog.txt") if p.is_file()), None)
    kept_hashes = root / "hashes.json"
    return Source(version, root,
                  json.loads(kept_hashes.read_text(encoding="utf-8")) if kept_hashes.is_file() else _hashes(root),
                  changelog.read_text(encoding="utf-8", errors="replace") if changelog else "",
                  _tree_versions(root), installed)


@contextmanager
def source(which: str) -> Iterator[Source]:
    """`which` is "installed", a kept version, or a folder with another PoB (an install or its source code)."""
    installed = control.installed_version()["version"]
    if which in ("installed", installed):
        root = control.pob_dir()
        if not (root / "Data" / "Gems.lua").is_file():
            raise ValueError(f"no Path of Building data in {root}")
        yield _read(root, installed or "installed", installed=True)
        return
    if re.search(r"[/\\]", which):
        folder = Path(which)
        root = next((r for r in (folder, folder / "src") if (r / "Data" / "Gems.lua").is_file()), None)
        if root is None:
            raise ValueError(f"no Path of Building data in {which} (looked for Data/Gems.lua)")
        found = _read(root, "")
        named = re.match(r"VERSION\[([^\]]+)\]", found.changelog)
        found.version = (control.installed_version(folder)["version"] or (named and named.group(1))
                         or f"folder {folder.name}")
        yield found
        return
    archive = _file(which, ".zip")
    if not archive.is_file():
        raise ValueError(f"Path of Building {which} is not kept; kept versions: {', '.join(kept()) or 'none'}. "
                         "A folder with that version also works")
    with tempfile.TemporaryDirectory(prefix="pob2-mcp-") as temporary:
        with zipfile.ZipFile(archive) as opened:
            opened.extractall(temporary)
        yield _read(Path(temporary), which)


def common_tree(old: Source, new: Source) -> Optional[str]:
    """The newest passive tree both versions have."""
    both = [name for name in new.trees if name in old.trees]
    return both[-1] if both else None


def changelog_between(text: str, old: str, new: str) -> List[Dict[str, Any]]:
    """PoB's own release notes for the versions after `old` up to `new`, newest first."""
    out: List[Dict[str, Any]] = []
    for part in re.split(r"(?m)^(?=VERSION\[)", text):
        head = re.match(r"VERSION\[([^\]]+)\]\[([^\]]*)\]", part)
        if not head:
            continue
        key = control._version_key(head.group(1))
        if key > control._version_key(new):
            continue
        if key <= control._version_key(old):
            break
        sections: Dict[str, List[str]] = {}
        lines: List[str] = []
        for line in part.splitlines()[1:]:
            title = re.match(r"-+\s*(.*?)\s*-+$", line.strip())
            if title:
                lines = sections.setdefault(title.group(1), [])
            elif line.strip():
                # the contributors' names at the end of a line are left out
                lines.append(re.sub(r"\s*\([^()]*\)\s*$", "", re.sub(r"^\s*\*\s*", "", line)).strip())
        out.append({"version": head.group(1), "date": head.group(2), **{k: v for k, v in sections.items() if v}})
    return out


def changed_files(old: Source, new: Source) -> Dict[str, List[str]]:
    """Files that differ and that the record-by-record comparison does not cover."""
    paths = [p for p in sorted(set(old.hashes) | set(new.hashes)) if old.hashes.get(p) != new.hashes.get(p)]
    return {"calculation": [p for p in paths if CALCULATION.match(p)],
            "other_data": [p for p in paths if p.startswith("Data/") and not COMPARED.match(p)]}


# ---------------------------------------------------------------------------
# wording the changes
# ---------------------------------------------------------------------------


def _short(value: Any) -> str:
    text = str(value).replace("\n", " / ")
    return text if len(text) <= 160 else text[:157] + "..."


def describe(row: Dict[str, Any]) -> str:
    """One field change in one line."""
    name = row["field"]
    if row.get("code"):
        if READS in name:
            before, stat = name.split(READS, 1)
            text = {"added": f"PoB now counts '{stat}'", "removed": f"PoB no longer counts '{stat}'",
                    "changed": f"PoB counts '{stat}' in another way"}[row["code"]]
            return before + text
        return f"{name}: PoB's own calculation for it was {row['code']}"
    if row.get("level"):
        name += f" at level {row['level']}" + (f" (and {row['levels'] - 1} other levels)" if row["levels"] > 1 else "")
    if row.get("added") or row.get("removed"):
        parts = []
        if row.get("removed"):
            parts.append("without " + "; ".join(_short(x) for x in row["removed"]))
        if row.get("added"):
            parts.append("now " + "; ".join(_short(x) for x in row["added"]))
        return f"{name}: " + ", ".join(parts)
    old, new = row.get("old"), row.get("new")
    if _bare(name) == "description" and old and new:
        return f"{name}: reworded"
    if old is None:
        return f"{name}: {_short(new)} (new)"
    if new is None:
        return f"{name}: {_short(old)} (gone)"
    return f"{name}: {_short(old)} -> {_short(new)}"


def _bare(name: str) -> str:
    """A field without the skill part or minion in front of it."""
    return name.rsplit(": ", 1)[-1]


def _label_only(row: Dict[str, Any]) -> bool:
    return _bare(row["field"]).split(".")[0] in ("baseFlags", "fromItem", "fromTree")


def _fold(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Records of one name with the same changes become one row with how many there are."""
    first: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        key = json.dumps([row["name"], row.get("kind"), row.get("changes"), row.get("gone"), row.get("slot")])
        if key in first:
            first[key]["records"] = first[key].get("records", 1) + 1
        else:
            first[key] = row
    return list(first.values())


def shared_changes(kinds: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Changes to how PoB reads one stat that touch many gems, by field name."""
    count: Counter = Counter()
    example: Dict[str, Dict[str, Any]] = {}
    for entry in kinds.get("gems", {}).get("changed", []):
        for name, row in {_bare(r["field"]): r for r in entry["fields"]}.items():
            if name.startswith(READS):
                count[name] += 1
                example[name] = {**row, "field": name}
    return {name: {"change": describe(example[name]), "gems": n} for name, n in count.most_common()
            if n >= SHARED_FROM}


def summarise(kinds: Dict[str, Any], *, kind: str = "", search: str = "", limit: int = 10,
              offset: int = 0) -> Dict[str, Any]:
    """The readable list per kind: what is new, gone and changed. Records whose only change is
    a shared one, or PoB's own labels for a skill, are counted, not listed."""
    shared = shared_changes(kinds)
    needle = search.casefold()
    out: Dict[str, Any] = {}
    for name, found in kinds.items():
        if kind and name != kind:
            continue
        rows, quiet = [], 0
        for entry in found["changed"]:
            own = [r for r in entry["fields"] if _bare(r["field"]) not in shared and not _label_only(r)]
            if needle:
                own = entry["fields"]
            if not own:
                quiet += 1
                continue
            row = {"name": entry["name"], "id": entry["id"], "changes": [describe(r) for r in own[:6]]}
            more = len(own) - 6 + entry["total"] - len(entry["fields"])
            if more > 0:
                row["more_changes"] = more
            if not needle or needle in json.dumps(row, ensure_ascii=False).casefold():
                rows.append(row)
        changed = len(rows)
        rows = _fold(rows)
        if name == "mods":  # a new text says more than a new level
            rows.sort(key=lambda r: not any(c.startswith("text") for c in r["changes"]))
        new, gone = ([x for x in found[key] if not needle or needle in f"{x['name']} {x['id']}".casefold()]
                     for key in ("added", "removed"))
        if not (rows or new or gone or quiet):
            continue
        out[name] = {"added": len(new), "removed": len(gone), "changed": changed,
                     "new": [x["name"] for x in new[offset:offset + limit]],
                     "gone": [x["name"] for x in gone[offset:offset + limit]],
                     "changes": rows[offset:offset + limit]}
        if quiet and not needle:
            out[name]["only_labels_or_shared_changes"] = quiet
        out[name] = {k: v for k, v in out[name].items() if v}
    return out


# ---------------------------------------------------------------------------
# what a build uses
# ---------------------------------------------------------------------------


def uses(xml: str, kinds: Dict[str, Any], tree: Optional[str]) -> List[Dict[str, Any]]:
    """The changed and removed records the build's active sets use, with what changed. Those
    with only a change many gems share, or PoB's own labels, are marked `minor` and come last."""
    build = Build.loads(xml)
    shared = shared_changes(kinds)
    out: List[Dict[str, Any]] = []
    seen = set()
    owns = {build.meta.class_name, build.meta.ascendancy}

    def concerns(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """A passive's choices: only those for this build's class, and none that are merely new.
        A new connection does not touch the passives already taken either."""
        if row["field"] == "links":
            return row if row.get("removed") else None
        if row["field"] != "options":
            return row
        kept = {}
        for key in ("removed", "added"):
            lines = []
            for line in row.get(key) or []:
                owner = re.match(r"([^:(]+): ", line)
                if (owner.group(1) in owns) if owner else key == "removed":
                    lines.append(line)
            if lines:
                kept[key] = lines
        return {"field": "options", **kept} if kept else None

    def index(kind: str, by: str) -> Dict[str, Dict[str, Any]]:
        table: Dict[str, Dict[str, Any]] = {}
        for entry in kinds.get(kind, {}).get("removed", []):
            table[entry[by]] = {**entry, "gone": True}
        for entry in kinds.get(kind, {}).get("changed", []):
            table[entry[by]] = entry
            if by == "id" and entry.get("old_id"):
                table[entry["old_id"]] = entry
        return table

    def add(kind: str, entry: Optional[Dict[str, Any]], **where: Any) -> None:
        if entry is None or (kind, entry["id"]) in seen:
            return
        seen.add((kind, entry["id"]))
        row: Dict[str, Any] = {"kind": kind, "name": entry["name"], **where}
        if entry.get("gone"):
            row["gone"] = True
        else:
            fields = [concerns(r) for r in entry["fields"]] if kind == "passives" else entry["fields"]
            fields = sorted((r for r in fields if r), key=_label_only)
            if not fields:
                return
            row["changes"] = [describe(r) for r in fields[:5]]
            more = len(fields) - 5 + entry["total"] - len(entry["fields"])
            if more > 0:
                row["more_changes"] = more
            if all(_label_only(r) or _bare(r["field"]) in shared for r in fields):
                row["minor"] = True
        out.append(row)

    gems, spectres = index("gems", "id"), index("spectres", "id")
    for group in build.skills.groups():
        for gem in group.gems:
            if group.enabled and gem.enabled:
                add("gems", gems.get(gem.gem_id))
                add("spectres", spectres.get(gem.element.get("skillMinion") or ""))

    bases, uniques = index("bases", "name"), index("uniques", "name")
    runes, granted = index("runes", "name"), index("other_skills", "name")
    notables = {e["name"]: e for e in kinds.get("passives", {}).get("changed", [])}
    for slot in build.items.worn():
        item = build.items.get_item(slot)
        if item is None:
            continue
        add("bases", bases.get(item.base_type), slot=slot)
        if (item.rarity or "").upper() in ("UNIQUE", "RELIC"):
            add("uniques", uniques.get(item.name), slot=slot,
                note="the item in the build keeps its own text; only a new copy from PoB has the change")
        for line in item.raw_text.splitlines():
            line = re.sub(r"\{[^}]*\}", "", line).strip()
            rune = re.match(r"Rune: (.+)$", line)
            skill = re.match(r"Grants Skill: (?:Level \S+ )?(.+)$", line)
            anoint = re.match(r"Allocates (.+)$", line)
            if rune:
                add("runes", runes.get(rune.group(1)), slot=slot)
            if skill:
                add("other_skills", granted.get(skill.group(1)), slot=slot)
            if anoint and build.tree.tree_version == tree:
                add("passives", notables.get(anoint.group(1)), slot=slot)

    if build.tree.tree_version == tree:
        passives = index("passives", "id")
        for node in build.tree.nodes():
            add("passives", passives.get(str(node)), id=node)
    return sorted(_fold(out), key=lambda row: "minor" in row)


# ---------------------------------------------------------------------------
# remembered builds
# ---------------------------------------------------------------------------


def digest(xml: str) -> str:
    return hashlib.sha256(xml.encode("utf-8")).hexdigest()


def load_builds(version: str) -> Dict[str, Dict[str, Any]]:
    """The builds remembered with `version`: path -> {sha256, xml, stats, skills}."""
    path = _file(version, ".builds.json") if re.fullmatch(r"\w[\w.+-]*", version) else None
    if path is None or not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"the remembered builds in {path} cannot be read: {exc}") from exc


def store_build(version: str, build: str, record: Dict[str, Any]) -> None:
    path = _file(version, ".builds.json")
    with _lock:
        records = load_builds(version)
        records[build] = record
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps(records), encoding="utf-8")
        os.replace(temporary, path)


def _moved(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for key in list(old) + [k for k in new if k not in old]:
        a, b = old.get(key), new.get(key)
        if a == b or not a and not b:  # PoB leaves some stats out in one version and says 0 in another
            continue
        row = {"old": a, "new": b}
        if a is not None and b is not None and abs(a) != float("inf") and abs(b) != float("inf"):
            if abs(b - a) <= 1e-6 * max(abs(a), abs(b), 1.0):  # floating-point noise
                continue
            if a:
                row["change_percent"] = round((b - a) / abs(a) * 100, 2)
        out[key] = row
    return out


def number_changes(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    """PoB's numbers for one build in two versions, only those that differ."""
    out: Dict[str, Any] = {}
    stats = _moved(old["stats"], new["stats"])
    if stats:
        out["stats"] = stats
    skills = []
    before, after = old["skills"], new["skills"]
    for i, j in pair([a.get("skill") for a in before], [b.get("skill") for b in after]):
        if i is None or j is None:  # PoB has this skill group in one version only
            key, entry = ("skills_gone", before[i]) if j is None else ("skills_added", after[j])
            out.setdefault(key, []).append({"group": entry["group"], "skill": entry.get("skill")})
            continue
        a, b = before[i], after[j]
        row = _moved(a["stats"], b["stats"])
        if row:
            skills.append({"group": a["group"], "skill": b.get("skill") or a.get("skill"), "stats": row})
    if skills:
        out["skills"] = skills
    return out
