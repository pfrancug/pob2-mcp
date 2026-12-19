"""Semantic diff between two builds.

The diff walks the XML trees (not raw text), so reordered attributes or
reformatted whitespace do not show up as changes; only real build data does.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from lxml import etree

from .api import Build

__all__ = ["Change", "diff_builds", "diff_files", "DiffResult"]

#: First attribute that identifies an element in a diff path.
_ID_ATTRS = (
    "stat",
    "name",
    "id",
    "stat",
    "slotName",
    "nodeId",
    "skillId",
    "gemId",
)


@dataclass(frozen=True)
class Change:
    path: str
    kind: str  # added | removed | modified
    old: Optional[str] = None
    new: Optional[str] = None

    def to_dict(self) -> Dict[str, Optional[str]]:
        return {"path": self.path, "kind": self.kind, "old": self.old, "new": self.new}

    def __str__(self) -> str:
        if self.kind == "modified":
            return f"~ {self.path}: {self.old!r} -> {self.new!r}"
        if self.kind == "added":
            return f"+ {self.path}: {self.new!r}"
        return f"- {self.path}: {self.old!r}"


class DiffResult(List[Change]):
    """List of changes with convenience helpers."""

    @property
    def changed(self) -> bool:
        return bool(self)

    def to_dict(self) -> List[Dict[str, Optional[str]]]:
        return [change.to_dict() for change in self]

    def __str__(self) -> str:
        return "\n".join(str(change) for change in self)

    def summary(self) -> str:
        added = sum(1 for c in self if c.kind == "added")
        removed = sum(1 for c in self if c.kind == "removed")
        modified = sum(1 for c in self if c.kind == "modified")
        return f"{len(self)} change(s): {added} added, {removed} removed, {modified} modified"


def _label(element: etree._Element) -> str:
    if not isinstance(element.tag, str):
        return "comment"
    for attr in _ID_ATTRS:
        value = element.get(attr)
        if value:
            return f"{element.tag}[{attr}='{value}']"
    return str(element.tag)


def _text_of(element: etree._Element) -> str:
    return "".join(element.itertext()).strip()


def _has_children(element: etree._Element) -> bool:
    return any(isinstance(child.tag, str) for child in element)


def _group_children(element: etree._Element) -> Dict[str, List[etree._Element]]:
    grouped: Dict[str, List[etree._Element]] = {}
    counts: Dict[str, int] = {}
    for child in element:
        if not isinstance(child.tag, str):
            continue
        label = _label(child)
        index = counts.get(label, 0) + 1
        counts[label] = index
        key = label if index == 1 else f"{label}#{index}"
        grouped.setdefault(key, []).append(child)
    return grouped


def _compare_elements(
    old: Optional[etree._Element],
    new: Optional[etree._Element],
    path: str,
    changes: DiffResult,
) -> None:
    if old is None and new is None:
        return
    if old is None:
        changes.append(Change(path, "added", None, _short(new)))
        return
    if new is None:
        changes.append(Change(path, "removed", _short(old), None))
        return

    old_attrs = {str(k): v for k, v in old.attrib.items()}
    new_attrs = {str(k): v for k, v in new.attrib.items()}
    for key in sorted(set(old_attrs) | set(new_attrs)):
        old_value = old_attrs.get(key)
        new_value = new_attrs.get(key)
        if old_value != new_value:
            changes.append(Change(f"{path}@{key}", "modified", old_value, new_value))

    if not _has_children(old) and not _has_children(new):
        old_text = _text_of(old)
        new_text = _text_of(new)
        if old_text != new_text:
            changes.append(Change(f"{path}/text()", "modified", old_text, new_text))
        return

    old_children = _group_children(old)
    new_children = _group_children(new)
    for key in list(old_children) + [k for k in new_children if k not in old_children]:
        old_child = old_children.get(key, [None])[0] if key in old_children else None
        new_child = new_children.get(key, [None])[0] if key in new_children else None
        _compare_elements(old_child, new_child, f"{path}/{key}", changes)


def _short(element: Optional[etree._Element]) -> Optional[str]:
    if element is None:
        return None
    attrs = " ".join(f'{k}="{v}"' for k, v in element.attrib.items())
    text = _text_of(element)
    if text and not _has_children(element):
        return f"<{element.tag} {attrs}>{text}</{element.tag}>" if attrs else f"<{element.tag}>{text}</{element.tag}>"
    return f"<{element.tag} {attrs}>" if attrs else f"<{element.tag}>"


def diff_builds(left: Build, right: Build) -> DiffResult:
    """Return the semantic changes needed to turn *left* into *right*."""
    changes = DiffResult()

    left_sections = {child.tag: child for child in left.document.iter_sections()}
    right_sections = {child.tag: child for child in right.document.iter_sections()}

    for tag in list(left_sections) + [t for t in right_sections if t not in left_sections]:
        _compare_elements(left_sections.get(tag), right_sections.get(tag), f"/{tag}", changes)
    return changes


def diff_files(left_path: str, right_path: str) -> DiffResult:
    return diff_builds(Build.load(left_path), Build.load(right_path))
