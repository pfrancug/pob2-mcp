"""Structural and semantic validation for PoB2 builds."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from lxml import etree

from .constants import SECTION_ORDER, STANDARD_RUNE_SLOTS, STANDARD_SLOTS
from .exceptions import ValidationError

__all__ = ["Issue", "ValidationReport", "validate_build", "validate_file"]

_KNOWN_VIEW_MODES = {
    "TREE", "ITEMS", "SKILLS", "CALCS", "CONFIG", "NOTES", "PARTY", "COMPARE", "IMPORT",
}
_KNOWN_RARITIES = {"NORMAL", "MAGIC", "RARE", "UNIQUE", "RELIC", "CURRENCY", "DIVINATION"}
_SECTION_ORDER = {name: index for index, name in enumerate(SECTION_ORDER)}


def _unset(value: Optional[str]) -> bool:
    """PoB writes ``tostring(nil)`` -> ``"nil"`` for a field it never set."""
    return value is None or value.strip() in ("", "nil")


@dataclass(frozen=True)
class Issue:
    severity: str  # "error" | "warning" | "info"
    code: str
    message: str
    path: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "path": self.path,
        }

    def __str__(self) -> str:
        location = f" [{self.path}]" if self.path else ""
        return f"{self.severity.upper():7} {self.code}: {self.message}{location}"


@dataclass
class ValidationReport:
    issues: List[Issue] = field(default_factory=list)

    @property
    def errors(self) -> List[Issue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> List[Issue]:
        return [issue for issue in self.issues if issue.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def add(self, severity: str, code: str, message: str, path: str = "") -> None:
        self.issues.append(Issue(severity, code, message, path))

    def raise_if_invalid(self) -> None:
        if self.errors:
            raise ValidationError(
                f"build failed validation with {len(self.errors)} error(s)", self.errors
            )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": [issue.to_dict() for issue in self.errors],
            "warnings": [issue.to_dict() for issue in self.warnings],
        }

    def __bool__(self) -> bool:
        return self.ok

    def __len__(self) -> int:
        return len(self.issues)

    def __iter__(self):  # pragma: no cover - trivial
        return iter(self.issues)

    def __str__(self) -> str:
        if not self.issues:
            return "OK: no issues found"
        return "\n".join(str(issue) for issue in self.issues)


def validate_build(build: Any) -> ValidationReport:
    """Validate a :class:`pob2_mcp.api.Build` and return a report (never raises)."""
    report = ValidationReport()
    document = build.document if hasattr(build, "document") else build
    root = document.root
    if root.tag not in ("PathOfBuilding2", "PathOfBuilding"):
        report.add("error", "E_ROOT", f"unexpected root element <{root.tag}>", "/")
        return report

    if root.tag == "PathOfBuilding":
        report.add("warning", "W001", "PoE1 build file (legacy root element)")

    seen = set()
    last_rank = -1
    for child in document.iter_sections():
        if child.tag in seen:
            report.add("error", "E_DUPLICATE_SECTION", f"duplicate <{child.tag}> section", f"/{child.tag}")
        seen.add(child.tag)
        if child.tag not in _SECTION_ORDER:
            report.add("warning", "W002", f"unknown section <{child.tag}> (preserved)", f"/{child.tag}")
        else:
            rank = _SECTION_ORDER[child.tag]
            if rank < last_rank:
                report.add("warning", "W003", f"section <{child.tag}> is out of canonical order")
            last_rank = max(last_rank, rank)

    _validate_build_section(document, report)
    _validate_items(document, report)
    _validate_skills(document, report)
    _validate_tree(document, report)
    _validate_config(document, report)
    return report


def _attr(element: Optional[etree._Element], name: str) -> Optional[str]:
    return None if element is None else element.get(name)


def _validate_build_section(document: Any, report: ValidationReport) -> None:
    build = document.section("Build")
    if build is None:
        report.add("error", "E_NO_BUILD", "missing required <Build> section", "/Build")
        return

    class_name = build.get("className", "")
    if not class_name:
        report.add("error", "E_CLASS", "Build has no className", "/Build@className")

    level = build.get("level", "")
    if level.strip() == "nil":
        level = "1"
    try:
        level_value = int(level)
        if not 1 <= level_value <= 100:
            report.add("error", "E_LEVEL", f"character level out of range: {level_value}", "/Build@level")
    except (TypeError, ValueError):
        report.add("error", "E_LEVEL", f"character level is not an integer: {level!r}", "/Build@level")

    view_mode = build.get("viewMode", "")
    if view_mode and view_mode not in _KNOWN_VIEW_MODES:
        report.add("warning", "W004", f"unknown viewMode {view_mode!r}", "/Build@viewMode")

    target_version = build.get("targetVersion", "")
    if target_version and target_version not in ("0_1", "1_0", "legacy"):
        report.add("warning", "W005", f"unrecognised targetVersion {target_version!r}", "/Build@targetVersion")

    main_group = build.get("mainSocketGroup", "1")
    if main_group.strip() == "nil":
        main_group = "1"
    try:
        if int(main_group) < 1:
            report.add("warning", "W006", f"mainSocketGroup must be >= 1, got {main_group}", "/Build@mainSocketGroup")
    except (TypeError, ValueError):
        report.add("error", "E_MAIN_GROUP", f"mainSocketGroup is not an integer: {main_group!r}")

    for stat in build.findall("PlayerStat"):
        value = stat.get("value", "")
        try:
            float(value)
        except ValueError:
            report.add("warning", "W007", f"non-numeric PlayerStat value {value!r}",
                       f"/Build/PlayerStat[@stat='{stat.get('stat', '')}']")


def _validate_items(document: Any, report: ValidationReport) -> None:
    items_section = document.section("Items")
    if items_section is None:
        report.add("warning", "W010", "build has no <Items> section", "/Items")
        return

    # PoB keeps the items beside the item sets; older files of this library have them inside
    item_sets = items_section.findall("ItemSet")
    item_ids = [item.get("id", "") for holder in (items_section, *item_sets) for item in holder.findall("Item")]
    for duplicate in sorted({item_id for item_id in item_ids if item_ids.count(item_id) > 1}):
        report.add("error", "E_DUPLICATE_ITEM", f"duplicate item id {duplicate!r}", "/Items")
    _validate_item_texts(items_section, "/Items", report)

    for item_set in item_sets:
        set_path = f"/Items/ItemSet[@id='{item_set.get('id', '')}']"

        slot_names = set()
        for slot in item_set.findall("Slot"):
            name = slot.get("name", "")
            slot_names.add(name)
            if name not in STANDARD_SLOTS and name:
                report.add("warning", "W011", f"unknown equipment slot {name!r}", f"{set_path}/Slot")
            item_id = slot.get("itemId", "0")
            if item_id not in ("0", "") and item_id not in item_ids:
                report.add(
                    "error",
                    "E_DANGLING_SLOT",
                    f"slot {name!r} references missing item id {item_id!r}",
                    f"{set_path}/Slot",
                )

        for rune in item_set.findall("RuneSlot"):
            slot_name = rune.get("slotName", "")
            if slot_name not in STANDARD_RUNE_SLOTS and slot_name:
                report.add("warning", "W012", f"unknown rune slot {slot_name!r}", f"{set_path}/RuneSlot")

        _validate_item_texts(item_set, set_path, report)


def _validate_item_texts(holder: etree._Element, path: str, report: ValidationReport) -> None:
    for item in holder.findall("Item"):
        text = "".join(item.itertext()).strip()
        if not text:
            report.add("warning", "W013", "empty <Item> element", f"{path}/Item")
            continue
        first_line = text.splitlines()[0].strip()
        if not first_line.lower().startswith("rarity:"):
            report.add("error", "E_ITEM_TEXT", "item text does not start with 'Rarity:'",
                       f"{path}/Item[@id='{item.get('id', '')}']")
            continue
        rarity = first_line.split(":", 1)[1].strip().upper()
        if rarity not in _KNOWN_RARITIES:
            report.add("warning", "W014", f"unknown item rarity {rarity!r}",
                       f"{path}/Item[@id='{item.get('id', '')}']")


def _validate_skills(document: Any, report: ValidationReport) -> None:
    skills_section = document.section("Skills")
    if skills_section is None:
        report.add("warning", "W020", "build has no <Skills> section", "/Skills")
        return

    for skill_set in skills_section.findall("SkillSet"):
        for skill in skill_set.findall("Skill"):
            gems = skill.findall("Gem")
            group_count = skill.get("groupCount")
            if group_count is not None and group_count.isdigit() and int(group_count) > 6:
                report.add("warning", "W021", f"socket group has {group_count} sockets (max 6)", "/Skills/Skill")
            if len(gems) > 6:
                report.add("warning", "W022", f"socket group contains {len(gems)} gems (max 6)", "/Skills/Skill")

            enabled = [gem for gem in gems if gem.get("enabled", "true").lower() != "false"]
            if enabled and not any(gem.get("skillId") or gem.get("nameSpec") for gem in enabled):
                report.add("error", "E_GEM_NO_NAME", "enabled gem has neither skillId nor nameSpec", "/Skills/Skill/Gem")

            for gem in gems:
                level = gem.get("level", "20")
                if not _unset(level) and not level.isdigit():
                    report.add("warning", "W023", f"gem level is not an integer: {level!r}", "/Skills/Skill/Gem")
                quality = gem.get("quality", "0")
                if not _unset(quality) and not quality.isdigit():
                    report.add("warning", "W024", f"gem quality is not an integer: {quality!r}", "/Skills/Skill/Gem")

    build = document.section("Build")
    if build is not None:
        try:
            main_group = int(build.get("mainSocketGroup", "1"))
        except ValueError:
            main_group = 1
        active_set_id = skills_section.get("activeSkillSet", "1")
        active_set = next(
            (s for s in skills_section.findall("SkillSet") if s.get("id") == active_set_id), None
        )
        if active_set is not None and main_group > len(active_set.findall("Skill")):
            report.add("warning", "W025",
                       f"mainSocketGroup {main_group} exceeds socket group count "
                       f"{len(active_set.findall('Skill'))}", "/Build@mainSocketGroup")


def _validate_tree(document: Any, report: ValidationReport) -> None:
    tree = document.section("Tree")
    if tree is None:
        report.add("warning", "W030", "build has no <Tree> section", "/Tree")
        return

    specs = tree.findall("Spec")
    if not specs:
        report.add("warning", "W031", "tree has no <Spec>", "/Tree")
        return

    active = tree.get("activeSpec", "1")
    if active.isdigit() and not 1 <= int(active) <= len(specs):
        report.add("warning", "W032", f"activeSpec {active} out of range", "/Tree@activeSpec")

    for index, spec in enumerate(specs, start=1):
        path = f"/Tree/Spec[{index}]"
        nodes = spec.get("nodes", "")
        for node in (part.strip() for part in nodes.split(",")):
            if not _unset(node) and not node.isdigit():
                report.add("error", "E_NODE", f"invalid passive node id {node!r}", f"{path}@nodes")
        if spec.get("classId") is None and spec.get("classInternalId") is None:
            report.add("warning", "W033", "tree spec has no class id", path)

        mastery = spec.get("masteryEffects", "").strip()
        if mastery and mastery != "nil":
            pairs = re.findall(r"\{(\d+),(\d+)\}", mastery)
            remainder = re.sub(r"\{(\d+),(\d+)\}", "", mastery).replace(",", "").strip()
            if remainder or not pairs:
                report.add("warning", "W034", f"malformed mastery effects {mastery!r}",
                           f"{path}@masteryEffects")

        tree_version = spec.get("treeVersion", "")
        if not tree_version:
            report.add("warning", "W035", "tree spec has no treeVersion", path)


def _validate_config(document: Any, report: ValidationReport) -> None:
    config = document.section("Config")
    if config is None:
        return
    for config_set in config.findall("ConfigSet"):
        for placeholder in config_set.findall("Placeholder"):
            name = placeholder.get("name", "")
            if not name:
                report.add("error", "E_PLACEHOLDER", "placeholder without a name",
                           "/Config/ConfigSet/Placeholder")
                continue
            number = placeholder.get("number")
            if number is not None:
                try:
                    float(number)
                except ValueError:
                    report.add("error", "E_PLACEHOLDER_VALUE",
                               f"placeholder {name!r} has non-numeric value {number!r}",
                               "/Config/ConfigSet/Placeholder")


def validate_file(path: str) -> ValidationReport:
    """Parse *path* and validate it, converting parse errors into issues."""
    from .api import Build

    report = ValidationReport()
    try:
        build = Build.load(path)
    except Exception as exc:  # noqa: BLE001 - parse errors become issues
        report.add("error", "E_PARSE", str(exc), str(path))
        return report
    return validate_build(build)
