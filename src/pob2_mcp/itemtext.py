"""Parsing and editing of the raw item text stored inside ``<Item>`` elements.

PoB stores items as the text produced by Ctrl+C in game.  The text is a
sequence of blocks separated by ``--------`` lines.  The first block holds the
rarity/name/base header, later blocks hold properties (quality, armour, ...),
requirements and modifiers.

The :class:`ItemText` class keeps the original line structure so that edits
only touch the affected block.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from .exceptions import EditError

SEPARATOR = "--------"
MOD_KINDS = ("implicit", "explicit", "crafted", "fractured", "enchant", "rune")
_IMPLICIT_RE = re.compile(r"^Implicits:\s*(\d+)\s*$")
_PROPERTY_KEYS = {
    "quality",
    "armour",
    "evasion",
    "energy shield",
    "ward",
    "physical damage",
    "elemental damage",
    "critical strike chance",
    "attack speed",
    "chance to block",
    "spirit",
    "sockets",
    "item level",
    "levelreq",
    "stack size",
    "radius",
    "requires",
    "requirements",
    "level",
    "str",
    "dex",
    "int",
    "rarity",
    "limited to",
    "map tier",
    "area level",
}
_SUFFIX_KINDS = {
    "(implicit)": "implicit",
    "(crafted)": "crafted",
    "(fractured)": "fractured",
    "(enchant)": "enchant",
    "(rune)": "rune",
    "(scourge)": "scourge",
}


def _is_separator(line: str) -> bool:
    return line.strip() == SEPARATOR


def _is_property_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if ":" not in stripped:
        return False
    key = stripped.split(":", 1)[0].strip().lower()
    if key in _PROPERTY_KEYS:
        return True
    return key.startswith("quality") or key.endswith("damage")


def _kind_from_line(line: str) -> Optional[str]:
    lowered = line.strip().lower()
    for suffix, kind in _SUFFIX_KINDS.items():
        if lowered.endswith(suffix):
            return kind
    if lowered.startswith("rune:"):
        return "rune"
    return None


def _strip_kind_marker(line: str) -> str:
    lowered = line.strip()
    for suffix in _SUFFIX_KINDS:
        if lowered.lower().endswith(suffix):
            return line[: len(line) - len(suffix)].rstrip()
    if lowered.lower().startswith("rune:"):
        return line.split(":", 1)[1].strip()
    return line


@dataclass
class ItemBlock:
    """A block of item text (header, properties, requirements or mods)."""

    kind: str  # "header" | "properties" | "requirements" | "sockets" | mod kind
    lines: list[str] = field(default_factory=list)

    def non_empty(self) -> list[str]:
        return [line for line in self.lines if line.strip()]


class ItemText:
    """Mutable representation of raw PoB item text."""

    def __init__(self, raw: str = "") -> None:
        self.raw = raw or ""
        self.trailing_newline = self.raw.endswith("\n")
        self.blocks: list[ItemBlock] = []
        self._parse()

    # ------------------------------------------------------------------ parse
    def _parse(self) -> None:
        text = self.raw[:-1] if self.trailing_newline else self.raw
        lines = text.split("\n") if text else []
        raw_blocks: list[list[str]] = [[]]
        for line in lines:
            if _is_separator(line):
                raw_blocks.append([])
            else:
                raw_blocks[-1].append(line)

        if not raw_blocks or not raw_blocks[0]:
            self.blocks = [ItemBlock("header", [])]
            return

        self.blocks = [ItemBlock("header", raw_blocks[0])]
        explicit_index = 0
        seen_mods = False
        for block_lines in raw_blocks[1:]:
            kind = self._classify(block_lines, seen_mods, explicit_index)
            if kind in MOD_KINDS or kind == "scourge":
                seen_mods = True
                if kind != "implicit":
                    explicit_index += 1
            self.blocks.append(ItemBlock(kind, block_lines))

    def _classify(self, lines: list[str], seen_mods: bool, explicit_index: int) -> str:
        meaningful = [line for line in lines if line.strip()]
        if not meaningful:
            return "blank"
        first = meaningful[0].strip()
        if first.startswith("Requirements") or first.startswith("Requires:"):
            return "requirements"
        if _IMPLICIT_RE.match(first):
            return "implicit"
        if all(_is_property_line(line) or line.strip().startswith("(") for line in meaningful) and not seen_mods:
            if any(line.strip().lower().startswith("sockets") for line in meaningful):
                return "sockets"
            if any(line.strip().lower().startswith(("level", "str", "dex", "int")) for line in meaningful):
                return "requirements"
            return "properties"
        marker_kind = _kind_from_line(first)
        if marker_kind:
            return marker_kind
        # No marker: PoB export order is explicit, crafted, fractured, enchant, rune.
        order = ("explicit", "crafted", "fractured", "enchant", "rune")
        return order[min(max(explicit_index, 0), len(order) - 1)]

    # -------------------------------------------------------------- accessors
    @property
    def header(self) -> list[str]:
        return self.blocks[0].lines if self.blocks else []

    @property
    def rarity(self) -> str:
        for line in self.header:
            if line.strip().lower().startswith("rarity:"):
                return line.split(":", 1)[1].strip().upper()
        return "NORMAL"

    @property
    def name(self) -> str:
        lines = [l for l in self.header if l.strip()]
        if self.rarity in ("NORMAL", "MAGIC") or len(lines) < 3:
            return ""
        return lines[1].strip()

    @property
    def base_type(self) -> str:
        """The base: the second name line of a named item. A normal or magic item has
        one name line (its base, with any affix names), followed at once by properties."""
        names = self._name_lines()
        return names[-1] if names else ""

    def _name_lines(self) -> list[str]:
        lines = [l.strip() for l in self.header if l.strip()]
        start = next((i + 1 for i, l in enumerate(lines) if l.lower().startswith("rarity:")), 1)
        names: list[str] = []
        for line in lines[start:start + 2]:
            if ":" in line:
                break
            names.append(line)
        return names

    def property(self, key: str) -> Optional[str]:
        for block in self.blocks:
            for line in block.lines:
                stripped = line.strip()
                if not stripped or ":" not in stripped:
                    continue
                name, _, value = stripped.partition(":")
                if name.strip().lower() == key.lower():
                    return value.strip()
        return None

    def mods(self, kind: Optional[str] = None) -> list[str]:
        result: list[str] = []
        for block in self.blocks:
            if block.kind in ("header", "properties", "requirements", "sockets", "blank"):
                continue
            if kind is not None and block.kind != kind:
                continue
            result.extend(
                _strip_kind_marker(line)
                for line in block.lines
                if line.strip() and not _IMPLICIT_RE.match(line.strip())
            )
        return result

    def all_mods(self) -> list[tuple[str, str]]:
        return [
            (block.kind, _strip_kind_marker(line))
            for block in self.blocks
            if block.kind in MOD_KINDS
            for line in block.lines
            if line.strip() and not _IMPLICIT_RE.match(line.strip())
        ]

    # ------------------------------------------------------------------ edits
    def add_mod(self, text: str, kind: str = "explicit") -> None:
        if kind not in MOD_KINDS:
            raise EditError(f"unknown mod kind: {kind}")
        clean = text.strip("\r\n")
        if not clean.strip():
            raise EditError("mod text must not be empty")
        if any(existing == clean for _, existing in self.all_mods()):
            raise EditError(f"mod already present: {clean}")

        block = self._find_block(kind)
        if block is None:
            block = self._create_block(kind)
        insert_at = len(block.lines)
        while insert_at > 0 and not block.lines[insert_at - 1].strip():
            insert_at -= 1
        block.lines.insert(insert_at, clean)
        if kind == "implicit" and any(
            _IMPLICIT_RE.match(line.strip()) for existing in self.blocks for line in existing.lines
        ):
            self._set_implicit_count(self._implicit_count() + 1)

    def remove_mod(self, text: str, kind: Optional[str] = None) -> bool:
        target = text.strip()
        for block in self.blocks:
            if block.kind not in MOD_KINDS:
                continue
            if kind is not None and block.kind != kind:
                continue
            for index, line in enumerate(block.lines):
                if _strip_kind_marker(line).strip() == target or line.strip() == target:
                    del block.lines[index]
                    if block.kind == "implicit":
                        self._set_implicit_count(self._implicit_count() - 1)
                    return True
        return False

    def set_mods(self, lines: Iterable[str], kind: str = "explicit") -> None:
        block = self._find_block(kind)
        if block is None:
            block = self._create_block(kind)
        block.lines = list(lines)
        if kind == "implicit":
            if any(_IMPLICIT_RE.match(line.strip()) for line in block.lines):
                mods = [l for l in block.lines if l.strip() and not _IMPLICIT_RE.match(l.strip())]
                block.lines = [f"Implicits: {len(mods)}", *mods]
            else:
                block.lines.insert(0, f"Implicits: {len(block.lines)}")

    def _implicit_count(self) -> int:
        for block in self.blocks:
            for line in block.lines:
                match = _IMPLICIT_RE.match(line.strip())
                if match:
                    return int(match.group(1))
        return len(self.mods("implicit"))

    def _set_implicit_count(self, count: int) -> None:
        for block in self.blocks:
            for index, line in enumerate(block.lines):
                if _IMPLICIT_RE.match(line.strip()):
                    block.lines[index] = f"Implicits: {max(0, count)}"
                    return

    def _find_block(self, kind: str) -> Optional[ItemBlock]:
        for block in self.blocks:
            if block.kind == kind:
                return block
        return None

    def _create_block(self, kind: str) -> ItemBlock:
        block = ItemBlock(kind, [])
        if kind == "implicit":
            block.lines.append("Implicits: 0")
        insert_at = len(self.blocks)
        if kind == "properties":
            insert_at = 1
        # keep PoB's canonical mod order
        order = {k: i for i, k in enumerate(MOD_KINDS)}
        for index, existing in enumerate(self.blocks):
            if existing.kind in order and order[existing.kind] > order.get(kind, 99):
                insert_at = index
                break
        self.blocks.insert(insert_at, block)
        return block

    # ----------------------------------------------------------------- render
    def to_text(self) -> str:
        rendered: list[str] = []
        for block in self.blocks:
            rendered.append("\n".join(block.lines))
        text = ("\n" + SEPARATOR + "\n").join(rendered)
        if self.trailing_newline:
            text += "\n"
        return text

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.to_text()


# ---------------------------------------------------------------------------
# PoB's own item text: one block of lines, "Implicits: N", then the N implicit lines
# and the explicit lines (no separator lines)
# ---------------------------------------------------------------------------
_TAG_RE = re.compile(r"^(\{[^}]*\})+")


def pob_item_mods(raw: str) -> list[tuple[str, int, str]]:
    """The modifier lines of an item in PoB's own text, as ``(kind, line index, shown text)``;
    kind is "implicit" or "explicit". PoB's `{tags}` prefixes are left out of the text."""
    lines = (raw or "").split("\n")
    start = next((i for i, line in enumerate(lines) if _IMPLICIT_RE.match(line.strip())), None)
    if start is None:
        return []
    implicit = int(_IMPLICIT_RE.match(lines[start].strip()).group(1))  # type: ignore[union-attr]
    out: list[tuple[str, int, str]] = []
    for position, index in enumerate(range(start + 1, len(lines))):
        text = lines[index].strip()
        if text:
            out.append(("implicit" if position < implicit else "explicit", index, _TAG_RE.sub("", text).strip()))
    return out


def pob_item_without(raw: str, index: int) -> str:
    """The item's text with the modifier line at `index` taken off (`Implicits: N` follows)."""
    lines = (raw or "").split("\n")
    kind = next((k for k, i, _ in pob_item_mods(raw) if i == index), None)
    if kind is None:
        raise ValueError(f"line {index} is not a modifier line")
    del lines[index]
    if kind == "implicit":
        for i, line in enumerate(lines):
            match = _IMPLICIT_RE.match(line.strip())
            if match:
                lines[i] = f"Implicits: {max(0, int(match.group(1)) - 1)}"
                break
    return "\n".join(lines)


def pob_item_title(raw: str) -> str:
    """The item's name lines in PoB's own text ("Name / Base"; just the base for a plain item)."""
    lines = (raw or "").split("\n")
    names: list[str] = []
    for line in lines[1:]:
        text = line.strip()
        if not text or ":" in text or _IMPLICIT_RE.match(text):
            break
        names.append(text)
    return " / ".join(dict.fromkeys(names))
