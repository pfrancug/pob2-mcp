"""Pre-flight validation for live PoB edits.

Everything here runs **before** anything is pushed into PoB. The point is to turn
PoB's silent failures into loud ones:

* an item whose base name is not in PoB's data is dropped by PoB without an error
  (`Item:ParseRaw` leaves ``item.base == nil`` and ``ItemsTab:Load`` skips it), so
  we parse it through PoB first and refuse it when the base does not resolve;
* a level, quality or socket count outside what PoB accepts is clamped by PoB
  (or silently zeroed), so the declared value is compared with what PoB parsed;
* class and ascendancy names are checked against the evidence-backed tables in
  :mod:`poblink_mcp.live_edit` and rejected with the list of valid values.

Two layers:

``static``  — ranges and name tables, no PoB round trip.
``live``    — a read-only ``Item:ParseRaw`` probe plus the base-name list, both via
             the bridge's ``eval``. Cached per process; nothing is mutated.
"""

from __future__ import annotations

import difflib
import json
import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .exceptions import ValidationError
from .live_edit import ASCENDANCIES, CLASS_IDS

__all__ = [
    "Issue",
    "LiveValidationError",
    "issue_fields",
    "LIMITS",
    "validate_level",
    "validate_class",
    "validate_ascendancy",
    "validate_config_value",
    "validate_item_text",
    "validate_edit_request",
    "probe_item",
    "known_base_names",
    "gem_catalogue",
    "resolve_gem",
    "validate_gem",
]

#: Accepted numeric windows. PoB clamps outside these; we refuse instead.
LIMITS: Dict[str, tuple] = {
    "level": (1, 100),
    "quality": (0, 100),
    "sockets": (0, 6),
    "item_level": (1, 100),
    "gem_level": (1, 40),
    "gem_quality": (0, 100),
}

_SOCKET_LINE = re.compile(r"^Sockets:\s*(.+)$", re.MULTILINE)
_QUALITY_LINE = re.compile(r"^Quality:\s*(\d+)\s*$", re.MULTILINE)
_ITEM_LEVEL_LINE = re.compile(r"^Item Level:\s*(\d+)\s*$", re.MULTILINE)
_RARITY_LINE = re.compile(r"^Rarity:\s*(\w+)\s*$", re.MULTILINE)
_BASE_LINE = re.compile(r"^[^\n]*$")


@dataclass(frozen=True)
class Issue:
    """One reason an edit would be (or was) refused."""

    field: str
    message: str
    value: Any = None
    suggestions: Sequence[str] = ()

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"field": self.field, "message": self.message}
        if self.value is not None:
            payload["value"] = self.value
        if self.suggestions:
            payload["suggestions"] = list(self.suggestions)
        return payload


class LiveValidationError(ValidationError):
    """Raised when a live edit fails pre-flight validation."""
    def __init__(self, message: str, issues: Iterable[Issue]) -> None:
        typed: List[Issue] = list(issues)
        # ValidationError stores the payload it is given; keep the typed Issue
        # objects separately so callers can mutate/report them.
        super().__init__(message, [issue.as_dict() for issue in typed])
        self.issues = typed

    def as_dict(self) -> Dict[str, Any]:
        return {
            "message": str(self),
            "issues": [issue.as_dict() for issue in self.issues],
        }


def issue_fields(exc: "LiveValidationError") -> set:
    """Field names an error is about (handy in tests and clients)."""
    return {issue.field for issue in getattr(exc, "issues", [])}


# ---------------------------------------------------------------------------
# static checks
# ---------------------------------------------------------------------------


def _check_range(field: str, value: Any, low: int, high: int, issues: List[Issue]) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        issues.append(Issue(field, f"{field} must be a number between {low} and {high}", value))
        return None
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        issues.append(Issue(field, f"{field} must be a finite number", value))
        return None
    if number < low or number > high:
        issues.append(Issue(field, f"{field} must be between {low} and {high}, got {value}", value))
        return None
    if number != int(number):
        issues.append(Issue(field, f"{field} must be a whole number, got {value}", value))
        return None
    return int(number)


def validate_level(level: Any) -> int:
    issues: List[Issue] = []
    value = _check_range("level", level, *LIMITS["level"], issues)
    if issues:
        raise LiveValidationError("invalid level", issues)
    assert value is not None
    return value


def validate_class(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise LiveValidationError(
            "invalid class", [Issue("class", "class must be a non-empty string", name)]
        )
    lookup = {known.lower(): known for known in CLASS_IDS}
    match = lookup.get(name.strip().lower())
    if match is None:
        suggestions = difflib.get_close_matches(name.strip(), list(CLASS_IDS), n=3, cutoff=0.6)
        raise LiveValidationError(
            f"unknown class {name!r}",
            [
                Issue(
                    "class",
                    f"unknown class {name!r}; known classes: {', '.join(sorted(CLASS_IDS))}",
                    name,
                    suggestions,
                )
            ],
        )
    return match


def validate_ascendancy(name: Any, class_name: Optional[str] = None) -> str:
    if not isinstance(name, str) or not name.strip():
        raise LiveValidationError(
            "invalid ascendancy",
            [Issue("ascendancy", "ascendancy must be a non-empty string", name)],
        )
    lookup = {known.lower(): known for known in ASCENDANCIES}
    match = lookup.get(name.strip().lower())
    if match is None:
        suggestions = difflib.get_close_matches(name.strip(), list(ASCENDANCIES), n=3, cutoff=0.6)
        raise LiveValidationError(
            f"unknown ascendancy {name!r}",
            [
                Issue(
                    "ascendancy",
                    f"unknown ascendancy {name!r}; known: {', '.join(sorted(ASCENDANCIES))}",
                    name,
                    suggestions,
                )
            ],
        )
    owner = ASCENDANCIES[match][0]
    if class_name and owner.lower() != class_name.strip().lower():
        raise LiveValidationError(
            f"ascendancy {match!r} belongs to {owner}",
            [
                Issue(
                    "ascendancy",
                    f"ascendancy {match!r} belongs to {owner}, not {class_name}; "
                    f"change the class too or pick another ascendancy",
                    name,
                    [owner],
                )
            ],
        )
    return match


def validate_config_value(name: str, value: Any) -> Any:
    """Config inputs are scalars; reject NaN/inf and absurd magnitudes."""
    if isinstance(value, bool) or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        number = float(value)
        if math.isnan(number) or math.isinf(number):
            raise LiveValidationError(
                "invalid config value",
                [Issue(f"config.{name}", f"{name} must be a finite number", value)],
            )
        if abs(number) > 1e9:
            raise LiveValidationError(
                "invalid config value",
                [Issue(f"config.{name}", f"{name} is out of range ({value})", value)],
            )
        return value
    raise LiveValidationError(
        "invalid config value",
        [
            Issue(
                f"config.{name}",
                f"{name} must be a number, boolean or string, not {type(value).__name__}",
                value,
            )
        ],
    )


# ---------------------------------------------------------------------------
# PoB-backed probes (read-only)
# ---------------------------------------------------------------------------


def _lua_string(text: str) -> str:
    """Render *text* as a Lua long string, choosing a bracket level that is safe."""
    level = 0
    while f"]{'=' * level}]" in text:
        level += 1
    eq = "=" * level
    return f"[{eq}[{text}]{eq}]"


_ITEM_PROBE = """
return (function()
  local text = %s
  local item = new("Item")
  local ok, err = pcall(item.ParseRaw, item, text)
  if not ok then return { ok = false, error = tostring(err) } end
  local sockets = 0
  if type(item.sockets) == "table" then sockets = #item.sockets end
  return {
    ok = true,
    base = item.base and item.base.name or nil,
    name = item.name or nil,
    rarity = item.rarity or nil,
    sockets = sockets,
    quality = tonumber(item.quality) or 0,
    itemLevel = tonumber(item.itemLevel) or nil,
  }
end)()
"""

_BASES_PROBE = """
return (function()
  local out = {}
  for _, base in pairs(data.itemBases or {}) do
    if base and base.name then out[#out + 1] = base.name end
  end
  table.sort(out)
  return out
end)()
"""

#: Gem catalogue straight out of PoB's data.gems (the same table SkillsTab:Load
#: resolves a <Gem> against). 1,243 entries in the PoE2 data set: it is fetched in
#: pages because one ~250 KB frame stalls the bridge's 1 s write timeout.
_GEMS_PAGE_PROBE = """
return (function(startIdx, count)
  local keys = {}
  for key in pairs(data.gems or {}) do keys[#keys + 1] = key end
  table.sort(keys)
  local items = {}
  local last = math.min(startIdx + count - 1, #keys)
  for i = startIdx, last do
    local g = data.gems[keys[i]]
    if g and g.name and g.gameId then
      items[#items + 1] = {
        name = tostring(g.name),
        gem_id = tostring(g.gameId),
        variant_id = g.variantId and tostring(g.variantId) or nil,
        skill_id = g.grantedEffectId and tostring(g.grantedEffectId) or nil,
        gem_type = g.gemType and tostring(g.gemType) or nil,
        max_level = tonumber(g.naturalMaxLevel) or nil,
      }
    end
  end
  return { total = #keys, next_index = last + 1, items = items }
end)(%d, %d)
"""


class _Cache:
    def __init__(self, ttl: float = 300.0) -> None:
        self.ttl = ttl
        self._lock = threading.Lock()
        self._bases: Optional[List[str]] = None
        self._bases_at = 0.0

    def get(self) -> Optional[List[str]]:
        with self._lock:
            if self._bases is None or time.time() - self._bases_at > self.ttl:
                return None
            return self._bases

    def put(self, bases: List[str]) -> None:
        with self._lock:
            self._bases = bases
            self._bases_at = time.time()

    def clear(self) -> None:
        with self._lock:
            self._bases = None
            self._bases_at = 0.0


_cache = _Cache()


def known_base_names(bridge: Any, *, force: bool = False) -> List[str]:
    """Base item names from the running PoB (cached for 5 minutes)."""
    if not force:
        cached = _cache.get()
        if cached is not None:
            return cached
    names = bridge.eval(_BASES_PROBE)
    if not isinstance(names, list):
        raise LiveValidationError(
            "could not read item bases from PoB",
            [Issue("item", f"PoB returned {type(names).__name__} for data.itemBases")],
        )
    cleaned = [str(name) for name in names if isinstance(name, str)]
    _cache.put(cleaned)
    return cleaned


def probe_item(bridge: Any, text: str) -> Dict[str, Any]:
    """Ask PoB to parse *text*; returns its view of the item (no mutation)."""
    result = bridge.eval(_ITEM_PROBE % _lua_string(text))
    if not isinstance(result, dict):
        raise LiveValidationError(
            "item probe failed",
            [Issue("item", f"PoB returned {type(result).__name__} instead of a parse result")],
        )
    return result


# ---------------------------------------------------------------------------
# gems (PoB's data.gems is the authority; SkillsTab:Load resolves by gemId)
# ---------------------------------------------------------------------------

_gem_cache = _Cache()


def gem_catalogue(bridge: Any, *, force: bool = False, page_size: int = 250) -> List[Dict[str, Any]]:
    """Every gem PoB knows about (paged fetch, cached for 5 minutes)."""
    if not force:
        cached = _gem_cache.get()
        if cached is not None:
            return cached

    catalogue: List[Dict[str, Any]] = []
    start = 1
    total = None
    while total is None or start <= total:
        page = bridge.eval(_GEMS_PAGE_PROBE % (start, page_size))
        if not isinstance(page, dict) or "items" not in page:
            raise LiveValidationError(
                "could not read gems from PoB",
                [Issue("gem", f"PoB returned {type(page).__name__} for a gem page")],
            )
        total = int(page.get("total") or 0)
        items = page.get("items") or []
        if not items:
            break
        for item in items:
            if isinstance(item, dict) and item.get("name") and item.get("gem_id"):
                catalogue.append(
                    {
                        "name": str(item["name"]),
                        "gem_id": str(item["gem_id"]),
                        "variant_id": item.get("variant_id"),
                        "skill_id": item.get("skill_id"),
                        "gem_type": item.get("gem_type"),
                        "max_level": item.get("max_level"),
                    }
                )
        start = int(page.get("next_index") or (start + page_size))

    if not catalogue:
        raise LiveValidationError(
            "PoB gem data is empty", [Issue("gem", "data.gems returned no entries")]
        )
    _gem_cache.put(catalogue)
    return catalogue


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def resolve_gem(bridge: Any, name: Any) -> Dict[str, Any]:
    """Resolve a gem *name* to the record PoB itself would load.

    Names are not unique in PoE2 ("Spark" exists twice: the skill gem and a unique
    variant), so the record whose ``variantId`` matches the name wins, then the
    non-unique one.
    """
    if not isinstance(name, str) or not name.strip():
        raise LiveValidationError(
            "invalid gem name", [Issue("gem", "gem name must be a non-empty string", name)]
        )
    catalogue = gem_catalogue(bridge)
    wanted = name.strip().lower()
    matches = [record for record in catalogue if record["name"].lower() == wanted]
    if not matches:
        names = sorted({record["name"] for record in catalogue})
        suggestions = difflib.get_close_matches(name.strip(), names, n=3, cutoff=0.6)
        hint = f" (did you mean {', '.join(suggestions)}?)" if suggestions else ""
        raise LiveValidationError(
            f"unknown gem {name!r}{hint}",
            [
                Issue(
                    "gem",
                    f"gem {name!r} is not in PoB's gem data, so PoB would drop it{hint}",
                    name,
                    suggestions,
                )
            ],
        )

    slug = _slug(name)

    def preference(record: Dict[str, Any]) -> tuple:
        variant = _slug(str(record.get("variant_id") or ""))
        return (0 if variant == slug else 1, 1 if "unique" in record["gem_id"].lower() else 0,
                record["gem_id"])

    record = sorted(matches, key=preference)[0]
    return {**record, "variants": len(matches)}


def validate_gem(
    bridge: Any,
    name: Any,
    *,
    level: Any = None,
    quality: Any = None,
) -> Dict[str, Any]:
    """Resolve a gem and check level/quality against what PoB accepts for it."""
    record = resolve_gem(bridge, name)
    issues: List[Issue] = []

    ceiling = int(record.get("max_level") or 20)
    if ceiling <= 1 and (record.get("gem_type") or "").lower() == "support":
        # Supports report naturalMaxLevel 1 (they do not scale); PoB still stores
        # the nominal level a build carries, so allow the usual 1-20 window.
        ceiling = 20
    record["level_ceiling"] = ceiling

    if level is not None:
        value = _check_range("gem.level", level, 1, ceiling, issues)
        if value is not None:
            record["level"] = value
    if quality is not None:
        value = _check_range("gem.quality", quality, *LIMITS["gem_quality"], issues)
        if value is not None:
            record["quality"] = value
    if issues:
        raise LiveValidationError(f"gem {name!r} rejected: {issues[0].message}", issues)
    return record


def _declared_sockets(text: str) -> Optional[int]:
    match = _SOCKET_LINE.search(text)
    if not match:
        return None
    tokens = [token for token in re.split(r"\s+", match.group(1).strip()) if token]
    return len(tokens)


def _declared_quality(text: str) -> Optional[int]:
    match = _QUALITY_LINE.search(text)
    return int(match.group(1)) if match else None


def _declared_item_level(text: str) -> Optional[int]:
    match = _ITEM_LEVEL_LINE.search(text)
    return int(match.group(1)) if match else None


def _item_text_lines(text: str) -> List[str]:
    return [line.strip() for line in text.replace("\r\n", "\n").split("\n")]


def _base_line(text: str) -> Optional[str]:
    """PoB item text: ``Rarity``, then name, then base (for RARE/UNIQUE)."""
    lines = [line for line in _item_text_lines(text) if line]
    if len(lines) < 2:
        return None
    return lines[2] if len(lines) >= 3 else lines[1]


def validate_item_text(
    text: Any,
    *,
    slot: str = "item",
    bridge: Any = None,
    base_names: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Validate item text; refuses anything PoB would silently drop or clamp."""
    issues: List[Issue] = []

    if not isinstance(text, str) or not text.strip():
        raise LiveValidationError("invalid item", [Issue(slot, "item text is empty")])
    if not _RARITY_LINE.search(text):
        raise LiveValidationError(
            "invalid item",
            [Issue(slot, "item text has no 'Rarity: <rarity>' line; paste the item as PoB shows it")],
        )

    declared_quality = _declared_quality(text)
    declared_level = _declared_item_level(text)
    declared_sockets = _declared_sockets(text)

    # static ranges
    if declared_quality is not None:
        _check_range(f"{slot}.quality", declared_quality, *LIMITS["quality"], issues)
    if declared_level is not None:
        _check_range(f"{slot}.itemLevel", declared_level, *LIMITS["item_level"], issues)
    if declared_sockets is not None:
        _check_range(f"{slot}.sockets", declared_sockets, *LIMITS["sockets"], issues)

    if issues:
        raise LiveValidationError(f"item {slot!r} rejected: {issues[0].message}", issues)

    if bridge is None:
        # static-only validation (no live PoB available)
        return {
            "slot": slot,
            "quality": declared_quality,
            "itemLevel": declared_level,
            "sockets": declared_sockets,
            "validated_against_pob": False,
        }

    parsed = probe_item(bridge, text)
    if not parsed.get("ok"):
        raise LiveValidationError(
            "item text could not be parsed by PoB",
            [Issue(slot, f"PoB failed to parse the item: {parsed.get('error')}")],
        )

    base = parsed.get("base")
    if not base:
        reported = _base_line(text)
        names = base_names if base_names is not None else None
        suggestions: Sequence[str] = ()
        if names:
            suggestions = difflib.get_close_matches(reported or "", list(names), n=3, cutoff=0.55)
        issues.append(
            Issue(
                slot,
                f"base item {reported!r} is not in PoB's item data, so PoB would drop "
                f"this item; use a base name that exists in the game data"
                + (f" (did you mean {', '.join(suggestions)}?)" if suggestions else ""),
                reported,
                suggestions,
            )
        )

    # PoB clamps sockets and quality to what the base allows: compare, don't guess.
    if declared_sockets is not None and parsed.get("sockets") is not None:
        if int(parsed["sockets"]) != declared_sockets:
            issues.append(
                Issue(
                    f"{slot}.sockets",
                    f"item declares {declared_sockets} socket(s) but PoB accepted "
                    f"{parsed['sockets']} for this base; the rest would be dropped",
                    declared_sockets,
                )
            )
    if declared_quality is not None and parsed.get("quality") is not None:
        if int(parsed["quality"]) != declared_quality:
            issues.append(
                Issue(
                    f"{slot}.quality",
                    f"item declares {declared_quality}% quality but PoB accepted "
                    f"{parsed['quality']}% for this base",
                    declared_quality,
                )
            )

    if issues:
        raise LiveValidationError(f"item {slot!r} rejected: {issues[0].message}", issues)

    return {
        "slot": slot,
        "base": base,
        "name": parsed.get("name"),
        "rarity": parsed.get("rarity"),
        "sockets": parsed.get("sockets"),
        "quality": parsed.get("quality"),
        "itemLevel": parsed.get("itemLevel"),
        "validated_against_pob": True,
    }


# ---------------------------------------------------------------------------
# whole-request validation
# ---------------------------------------------------------------------------


@dataclass
class ValidatedEdit:
    level: Optional[int] = None
    class_name: Optional[str] = None
    ascendancy: Optional[str] = None
    config: Dict[str, Any] = None  # type: ignore[assignment]
    items: Dict[str, str] = None  # type: ignore[assignment]
    remove_items: List[str] = None  # type: ignore[assignment]

    def is_empty(self) -> bool:
        return not any(
            (self.level, self.class_name, self.ascendancy, self.config, self.items, self.remove_items)
        )

    def summary(self) -> Dict[str, Any]:
        return {
            "level": self.level,
            "class": self.class_name,
            "ascendancy": self.ascendancy,
            "config": self.config,
            "items": list(self.items) if self.items else [],
            "remove_items": self.remove_items or [],
        }


def validate_edit_request(
    request: Dict[str, Any],
    *,
    bridge: Any = None,
    slots: Optional[Iterable[str]] = None,
    config_inputs: Optional[Iterable[str]] = None,
) -> ValidatedEdit:
    """Validate a whole edit payload; raises with every issue, not just the first."""
    issues: List[Issue] = []
    out = ValidatedEdit(config={}, items={}, remove_items=list(request.get("remove_item") or []))

    level = request.get("level")
    if level is not None:
        try:
            out.level = validate_level(level)
        except LiveValidationError as exc:
            issues.extend(exc.issues)

    class_name = request.get("class")
    if class_name is not None:
        try:
            out.class_name = validate_class(class_name)
        except LiveValidationError as exc:
            issues.extend(exc.issues)

    ascendancy = request.get("ascendancy")
    if ascendancy is not None:
        try:
            out.ascendancy = validate_ascendancy(ascendancy, out.class_name)
        except LiveValidationError as exc:
            issues.extend(exc.issues)

    for name, value in (request.get("config") or {}).items():
        try:
            out.config[name] = validate_config_value(name, value)
        except LiveValidationError as exc:
            issues.extend(exc.issues)
        if config_inputs is not None:
            known = set(config_inputs)
            # An empty set means the build exposes no user inputs we can see
            # (older documents keep them outside <ConfigSet>); in that case we
            # cannot know the valid names, so only type-check the value.
            if known and name not in known:
                issues.append(
                    Issue(
                        f"config.{name}",
                        f"unknown config input {name!r}",
                        name,
                        difflib.get_close_matches(name, sorted(known), n=3, cutoff=0.6),
                    )
                )

    items = request.get("item") or {}
    if slots is not None:
        known = set(slots)
        for slot in list(items) + out.remove_items:
            if slot not in known:
                issues.append(
                    Issue(
                        f"item.{slot}",
                        f"unknown item slot {slot!r}",
                        slot,
                        difflib.get_close_matches(slot, sorted(known), n=3, cutoff=0.6),
                    )
                )

    base_names: Optional[Sequence[str]] = None
    if items and bridge is not None:
        try:
            base_names = known_base_names(bridge)
        except Exception:  # pragma: no cover - PoB may be old; degrade to parse probe
            base_names = None

    for slot, text in items.items():
        if slots is not None and slot not in set(slots):
            continue
        try:
            validate_item_text(text, slot=slot, bridge=bridge, base_names=base_names)
            out.items[slot] = text
        except LiveValidationError as exc:
            issues.extend(exc.issues)

    if issues:
        first = issues[0].message
        extra = f" (+{len(issues) - 1} more issue(s))" if len(issues) > 1 else ""
        raise LiveValidationError(f"edit rejected: {first}{extra}", issues)
    if out.is_empty():
        raise LiveValidationError(
            "nothing to do", [Issue("request", "no edit fields supplied (level/class/ascendancy/config/item)")]
        )
    return out
