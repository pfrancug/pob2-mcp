"""Put back what item text loses when it is retyped or pasted without PoB's `{...}` prefixes.

PoB writes two things in front of a modifier line that nobody sees in the game:

* ``{tags:aura}``: the modifier's labels. Affinities count the equipped items that have a
  label, and catalysts raise only the lines with the right one. Without it PoB still reads
  the line, but those bonuses silently shrink.
* ``{range:0.8}``: where a ``(10-20)`` roll sits. Without it PoB takes its default roll.

:func:`complete` restores them from the same item in the build, then (labels only) from
PoB's own item data through :func:`pob_lookup`, and says what it added and what is missing.
No label or roll is ever guessed.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .itemtext import pob_item_title

#: text -> {"mods": [{"line": first text line, "tags": [...], "known": bool}]}: the item's
#: unlabelled modifiers, with the labels PoB's data gives them (known: all of them are certain)
Lookup = Callable[[str], Dict[str, Any]]

_PREFIX = re.compile(r"^((?:\{[^}]*\})+)")
_TAGS = re.compile(r"\{tags:[^}]*\}")
_RANGE = re.compile(r"\{range:[^}]*\}")
_ROLL = re.compile(r"\(-?\d+(?:\.\d+)?--?\d+(?:\.\d+)?\)")
_NUMBER = re.compile(r"[+-]?(?:\(-?\d+(?:\.\d+)?--?\d+(?:\.\d+)?\)|\d+(?:\.\d+)?)")
_SUFFIX = re.compile(r"(?: \([a-z]+\))+$")
#: lines whose bonus PoB adds on top of labelled modifiers
_SCALES = re.compile(r"^(?:Catalyst:|Quality \([^)]* Modifiers\):)|modifier magnitudes|effect of (?:pre|suf)fixes",
                     re.IGNORECASE | re.MULTILINE)
#: header lines of PoB's text that hold rolls of their own
_HEADER = re.compile(r"^(?:Prefix|Suffix|Implicits|Rune|Variant|Selected Variant):")


def _split(line: str) -> Tuple[str, str]:
    """A line's `{...}` prefixes and its text."""
    match = _PREFIX.match(line)
    return (match.group(1), line[match.end():]) if match else ("", line)


def _key(text: str) -> str:
    """A modifier without its numbers, so another roll of it still matches."""
    return _NUMBER.sub("#", _SUFFIX.sub("", _split(text.strip())[1])).lower()


def _title(text: str) -> str:
    lines = [line.strip() for line in text.strip().split("--------", 1)[0].splitlines()]
    start = next((i for i, line in enumerate(lines) if line.lower().startswith("rarity:")), 0)
    return pob_item_title("\n".join(lines[start:])).replace("’", "'").lower()


def _agreed(found: Dict[str, Any], key: str, value: Any) -> None:
    """Remember `value` for `key`; two different values cancel out."""
    found[key] = value if found.get(key, value) == value else None


def _remember(found: Dict[str, Any], body: str, value: Any) -> None:
    """Remember a line's `value` under its exact text and under its wording without numbers."""
    _agreed(found, body, value)
    _agreed(found, _key(body), value)


def _recall(found: Dict[str, Any], body: str) -> Any:
    """The exact line's value, else that of its wording (two lines of an item may share one)."""
    return found[body] if body in found else found.get(_key(body))


#: PoB's marks in front of a line that say what kind of modifier it is
_KIND = re.compile(r"\{(?:enchant|rune|implicit|prefix|suffix|crafted|fractured|desecrated|corrupted|mutated)\}")
_IMPLICITS = re.compile(r"^(\s*Implicits:\s*)(\d+)\s*$")


def _implicits(lines: List[str]) -> Optional[Tuple[int, int]]:
    """Where the "Implicits: N" line is, and N."""
    for i, line in enumerate(lines):
        match = _IMPLICITS.match(line)
        if match:
            return i, int(match.group(2))
    return None


def _restore_kinds(lines: List[str], source: str) -> List[str]:
    """Mark the lines again that lost what kind of modifier they are, from the same item.

    PoB makes a rune's lines itself from "Rune: <name>". A rune line without its {rune} mark is
    a modifier of its own to PoB, so the old rune would stay on the item next to the new one,
    and with it "Implicits: N" would count other lines. Returns the lines marked."""
    original = source.splitlines()
    kinds: Dict[str, Optional[str]] = {}
    for line in original:
        prefix, body = _split(line.strip())
        if body and not _HEADER.match(line.strip()):
            _remember(kinds, body, "".join(_KIND.findall(prefix)))
    marked = []
    for i, line in enumerate(lines):
        prefix, body = _split(line.strip())
        if not body or _HEADER.match(line.strip()) or _KIND.search(prefix):
            continue
        # a rune's line only when it is the very line of the old item
        kind = kinds.get(body) or ""
        if not kind and "{rune}" not in (_recall(kinds, body) or ""):
            kind = _recall(kinds, body) or ""
        if kind:
            lines[i] = kind + line.strip()
            marked.append(body)
    # "Implicits: N" also counts the rune and enchant lines: follow the ones taken out or added
    was, now = _implicits(original), _implicits(lines)
    if was and now and was[1] == now[1]:
        def counted(rows: List[str]) -> int:
            return sum("{rune}" in _split(r.strip())[0] or "{enchant}" in _split(r.strip())[0] for r in rows)
        count = now[1] + counted(lines) - counted(original)
        if count != now[1] and count >= 0:
            lines[now[0]] = f"Implicits: {count}"
    return marked


def complete(text: str, originals: Iterable[str] = (), lookup: Optional[Lookup] = None) -> Tuple[str, Dict[str, Any]]:
    """`text` with lost labels and rolls restored, and what was done (empty when nothing).

    `originals` are the texts of the build's items, the most likely source first; only an
    item with the same name and base is used. `restored` lists the lines that got a label or
    roll back; `warnings` says what PoB will count differently.
    """
    lines = text.split("\n")
    if any(line.strip().startswith("{ ") for line in lines):
        return text, {}  # the game's advanced copy: PoB reads labels and rolls from it
    own_format = any(line.strip().startswith("Implicits:") for line in lines)
    had_tags, had_range = bool(_TAGS.search(text)), bool(_RANGE.search(text))
    # A plain in-game copy has no base values to go with a catalyst or magnitude bonus, so
    # labels would make PoB add that bonus to the numbers again.
    may_label = own_format or not _SCALES.search(text)
    title = _title(text)
    same = [o for o in originals if title and _title(o) == title]
    source = next((o for o in same if _TAGS.search(o) or _RANGE.search(o)), None)
    marked = next((o for o in same if _KIND.search(o)), None)

    restored: List[str] = []
    if marked is not None and own_format:
        restored += _restore_kinds(lines, marked)
    if source is not None:
        tags: Dict[str, Optional[str]] = {}
        rolls: Dict[str, Optional[str]] = {}
        for line in source.splitlines():
            prefix, body = _split(line.strip())
            if _HEADER.match(line.strip()) or not body:
                continue
            tag, roll = _TAGS.search(prefix), _RANGE.search(prefix)
            _remember(tags, body, tag.group(0) if tag else "")
            if _ROLL.search(body):
                _agreed(rolls, body, roll.group(0) if roll else "")
        # PoB's own text for a unique at its default rolls has labels but no rolls: leave that alone
        fill_rolls = own_format and (had_range or not had_tags)
        for i, line in enumerate(lines):
            prefix, body = _split(line.strip())
            if _HEADER.match(line.strip()):
                continue
            added = ""
            if may_label and not _TAGS.search(prefix):
                added += _recall(tags, body) or ""
            if fill_rolls and not _RANGE.search(prefix):
                added += rolls.get(body) or ""
            if added:
                lines[i] = added + line.strip()
                if body not in restored:
                    restored.append(body)

    unknown: List[str] = []
    blocked: List[str] = []
    lookup_error = None
    if lookup is not None and not had_tags:
        reply = lookup("\n".join(lines))
        lookup_error = reply.get("error")
        found: Dict[str, Any] = {}
        for m in reply.get("mods") or []:
            _remember(found, m["line"], {"known": m.get("known"), "tags": m.get("tags") or []})
        for i, line in enumerate(lines):
            prefix, body = _split(line.strip())
            mod = _recall(found, body) if body and not _HEADER.match(line.strip()) else None
            if mod is None or _TAGS.search(prefix) or "{rune}" in prefix:
                continue
            if not mod.get("known"):
                unknown.append(body)
            if mod.get("tags"):
                if may_label:
                    lines[i] = "{tags:" + ",".join(mod["tags"]) + "}" + line.strip()
                    if body not in restored:
                        restored.append(body)
                else:
                    blocked.append(body)

    notes: Dict[str, Any] = {}
    warnings: List[str] = []
    if restored:
        notes["restored"] = restored
    if lookup_error:
        warnings.append(f"PoB's modifier labels could not be looked up, so affinities and catalysts may miss "
                        f"modifiers of this item: {lookup_error}")
    if blocked:
        warnings.append("This text is a plain in-game copy of an item with a catalyst or modifier-magnitude bonus. "
                        "PoB would add that bonus a second time to labelled modifiers, so their labels were left "
                        "out and affinities do not count them. Copy the item with Ctrl+Alt+C to give PoB both.")
    if unknown:
        warnings.append("PoB's data does not settle all labels of these modifiers (only certain ones are filled "
                        "in), so affinities and catalysts may miss them: " + "; ".join(unknown))
    middle = [body for prefix, body in (_split(line.strip()) for line in lines)
              if _ROLL.search(body) and not re.search(r"\d\(", body) and not _RANGE.search(prefix)
              and not _HEADER.match(body)]
    if middle:
        warnings.append("No roll is given for these modifiers, so PoB uses its default roll (the middle, unless "
                        "changed in PoB's options); write the exact number to fix it: " + "; ".join(middle))
    if warnings:
        notes["warnings"] = warnings
    return "\n".join(lines), notes


# PoB parses the text, then each unlabelled implicit or explicit modifier is looked up by
# its wording: a unique in PoB's unique list, else the base's implicits and affix pool (the
# affixes that can roll on this base with this value, when there are any). Where several
# modifiers fit, only the labels they all share are certain.
_LOOKUP = r"""
return (function()
  local item = new("Item")
  local ok, err = pcall(item.ParseRaw, item, %s)
  if not ok or not item.base then return { mods = {} } end
  local function key(line)
    line = line:gsub("{[^}]*}", ""):gsub("[+-]?%%(%%-?[%%d%%.]+%%-%%-?[%%d%%.]+%%)", "#")
    return (line:gsub("[+-]?%%d+%%.?%%d*", "#"):lower())
  end
  local known, corrupted = {}, {}
  -- the first text line of a modifier holds its labels, further lines have none
  local function learn(text, tags, rolls, into)
    into = into or known
    local first = true
    for line in (text .. "\n"):gmatch("([^\n]*)\n") do
      local k = key(line)
      into[k] = into[k] or {}
      table.insert(into[k], { tags = first and tags or {}, line = line, rolls = rolls })
      first = false
    end
  end
  -- does the text's value (or roll range) fit the affix's line?
  local function fits(text, affix)
    if text == affix then return true end
    local values = {}
    for v in text:gmatch("%%d+%%.?%%d*") do values[#values + 1] = tonumber(v) end
    local n, bounds = 0, affix:gsub("%%((%%d+%%.?%%d*)%%-(%%d+%%.?%%d*)%%)", "%%1~%%2")
    for low, sep, high in bounds:gmatch("(%%d+%%.?%%d*)(~?)(%%d*%%.?%%d*)") do
      n = n + 1
      low = tonumber(low)
      high = sep == "~" and tonumber(high) or low
      if not values[n] or values[n] < low or values[n] > high then return false end
    end
    return n == #values
  end
  local function resolve(text, from)
    local all = from[key(text)]
    if not all then return {}, false end
    local narrowed = {}
    for _, c in ipairs(all) do
      if c.rolls ~= false and (c.rolls == nil or fits(text, c.line)) then narrowed[#narrowed + 1] = c end
    end
    local list = #narrowed > 0 and narrowed or all
    local count, certain, shared = {}, true, {}
    for _, c in ipairs(list) do
      for _, tag in ipairs(c.tags) do count[tag] = (count[tag] or 0) + 1 end
    end
    for _, tag in ipairs(list[1].tags) do if count[tag] == #list then shared[#shared + 1] = tag end end
    for _, n in pairs(count) do if n ~= #list then certain = false end end
    return shared, certain
  end
  if main.uniqueDB and main.uniqueDB.loading and (item.rarity == "UNIQUE" or item.rarity == "RELIC") then
    return { error = "PoB is still loading its unique items after starting; try again in a few seconds" }
  end
  local unique = item.rarity == "UNIQUE" or item.rarity == "RELIC"
  if unique then
    for _, u in pairs(main.uniqueDB and main.uniqueDB.list or {}) do
      if u.title == item.title and u.baseName == item.baseName then
        for _, list in ipairs({ u.implicitModLines, u.explicitModLines }) do
          for _, m in ipairs(list) do learn(m.line, m.modTags) end
        end
      end
    end
  else
    local i = 0
    for line in ((item.base.implicit or "") .. "\n"):gmatch("([^\n]+)\n") do
      i = i + 1
      learn(line, item.base.implicitModTypes and item.base.implicitModTypes[i])
    end
    for _, mod in pairs(item.affixes or {}) do
      for n = 1, 10 do
        if type(mod[n]) ~= "string" then break end
        learn(mod[n], mod.modTags, item:GetModSpawnWeight(mod) > 0)
      end
    end
  end
  for _, mod in pairs(item.corrupted and data.itemMods.Corruption or {}) do
    for n = 1, 10 do
      if type(mod[n]) ~= "string" then break end
      learn(mod[n], mod.modTags, true, corrupted)
    end
  end
  local out = {}
  for _, list in ipairs({ item.implicitModLines, item.explicitModLines, item.enchantModLines }) do
    for _, m in ipairs(list) do
      -- an enchant is an anoint (no labels) or a corruption (looked up among those)
      if not m.rune and not (m.enchant and (m.line:find("^Allocates ") or not item.corrupted)) and #(m.modTags or {}) == 0 then
        local first = m.line:match("^[^\n]*")
        local tags, certain = resolve(first, m.enchant and corrupted or known)
        out[#out + 1] = { line = first, known = certain, tags = tags }
      end
    end
  end
  return { mods = out }
end)()
"""


def unread(bridge: Any, texts: List[str]) -> List[Dict[str, Any]]:
    """Per item text, what a tool adds to its answer when PoB cannot read some of its lines
    (``not_read_by_pob``), or when that could not be checked; empty when PoB reads them all."""
    from .live import LiveError

    if not texts:
        return []
    try:
        items = bridge.request("look_unread", texts=list(texts)).get("items") or []
    except LiveError as exc:
        return [{"not_read_by_pob_unknown": f"could not be checked: {exc}"} for _ in texts]
    out: List[Dict[str, Any]] = []
    for item in items:
        entry: Dict[str, Any] = {}
        if item.get("lines"):
            entry["not_read_by_pob"] = {"lines": item["lines"], "note": UNREAD_NOTE}
        if item.get("error"):
            entry["warnings"] = [str(item["error"])]
        out.append(entry)
    return out + [{} for _ in texts[len(out):]]


#: what a line PoB cannot read means
UNREAD_NOTE = ("PoB does not understand these lines, so none of its numbers count them. Check the wording against "
               "find_mods or find_uniques; a line that is right is an effect PoB does not support.")


def pob_lookup(bridge: Any) -> Lookup:
    """A `lookup` for :func:`complete` that asks the running PoB (read-only)."""
    from .live import LiveError
    from .live_validate import _lua_string

    def lookup(text: str) -> Dict[str, Any]:
        try:
            reply = bridge.eval(_LOOKUP % _lua_string(text))
        except LiveError as exc:  # the item itself is fine: go on without labels, and say so
            return {"error": str(exc)}
        return reply if isinstance(reply, dict) else {"error": "PoB gave no answer"}
    return lookup


__all__ = ["UNREAD_NOTE", "complete", "pob_lookup", "unread"]
