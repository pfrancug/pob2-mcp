"""Try many changes to one build with Path of Building's own fast calculator.

A what-if session loads a build once inside the running PoB (a hidden build
object, never the one on screen) and answers "what would the numbers be if ..."
for passive nodes, gems and items, using PoB's ``getMiscCalculator``: the same
calculator behind PoB's node-power view and its gem sorting. Measured cost on
level 86 and 92 builds: about 5 ms per passive trial, 9 ms per gem swap. PoB
runs the trials a few ms per frame, so its window never freezes.

    with WhatIf(xml) as wi:
        base = wi.base["TotalDPS"]
        rows = wi.eval([{"add": [node]} for node in candidates])
        wi.apply({"add": [best]})
        xml = wi.export()

Nothing here computes a number itself; every value is PoB's.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from pob2_mcp import background
from pob2_mcp.live import Bridge, BridgeCommandError, LiveError
from pob2_mcp.pob_calc import PoBCalcError, PoBUnavailable, numbers

#: trials sent per bridge request. PoB works through a request a few ms per frame
#: (a frame-sliced job), so its window keeps redrawing whatever the size; the size
#: only bounds how long one request may take (gem trials: ~40 ms each).
BATCH = 250


def _results(reply: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{**r, "out": numbers(r["out"])} if isinstance(r.get("out"), dict) else r
            for r in reply.get("results") or []]


class WhatIf:
    def __init__(self, xml: str, *, timeout: float = 120.0, fields: Sequence[str] | None = None,
                 bridge: Bridge | None = None, config: Mapping[str, Any] | None = None) -> None:
        self.fields = list(fields) if fields else None
        self._own = bridge is None
        try:
            self.bridge = bridge or background.current(timeout) or Bridge(timeout=timeout).connect()
        except LiveError as exc:
            raise PoBUnavailable(f"Path of Building could not be reached: {exc}") from exc
        self.config = dict(config) if config else None
        reply = self._call("wi_open", xml=xml, fields=self.fields, config=self.config)
        self.id: str = reply["session"]
        self.base: dict[str, float] = numbers(reply.get("base"))
        self.points_used: int | None = reply.get("points_used")
        #: numbers PoB's first calculation of the freshly loaded build had different from
        #: the second (the baseline): ``{field: [first, second]}``, empty when none
        self.baseline_gap: dict[str, list[float]] = reply.get("baseline_gap") or {}
        #: PoB's own point accounting: normal_used/normal_max (level 100, quest points included),
        #: normal_level_max (at the build's level, bridge 1.30+),
        #: weapon_set_count, weapon_set_used/weapon_set_max, ascendancy_used/ascendancy_max
        self.points: dict = reply.get("points") or {}
        self.groups: list[dict[str, Any]] = reply.get("groups") or []
        self.main_group: int = int(reply.get("main_group") or 1)
        #: what PoB flags about the session's build now (`legality`); None from an older bridge
        self.flags: dict | None = reply.get("flags")
        #: what trials take beyond the first bridges' (`config`, `gem_quality`: bridge 1.34+)
        self.trial_keys: list[str] = reply.get("trial_keys") or []
        self.trials = 0
        #: have PoB add up its Full DPS for each trial too (slower: it calculates every skill
        #: marked for it); without it trials have no FullDPS
        self.full_dps = False

    # -- plumbing -----------------------------------------------------------
    def _call(self, cmd: str, **params: Any) -> dict[str, Any]:
        params = {k: v for k, v in params.items() if v is not None}
        try:
            reply = self.bridge.request(cmd, **params)
        except BridgeCommandError as exc:
            raise PoBCalcError(str(exc)) from exc
        except LiveError as exc:
            raise PoBUnavailable(f"Path of Building stopped answering: {exc}") from exc
        return reply

    # -- API ----------------------------------------------------------------
    def eval(self, trials: Iterable[Mapping[str, Any]], *, dedupe: bool = False) -> list[dict[str, Any]]:
        """PoB's numbers for each trial; a trial changes nothing in the session.

        A trial is ``{"add": [node ids], "remove": [node ids],
        "attributes": {node_id: "Strength"|"Dexterity"|"Intelligence"},
        "gems": [[group, slot, gem_id, level, quality]], "item": {"slot": ..., "text": ...},
        "config": {var: value}}``. In ``gems`` level and quality are optional (``False``: leave
        as is), and ``True`` as gem_id keeps the gem in that slot.
        An added Attribute node takes the attribute named in ``attributes``, else
        PoB's own default (the last one chosen, or Strength). ``alloc_mode`` takes the added
        nodes into weapon set 1-3, or each into its own with ``{node_id: set}``.
        Each result is ``{"ok": True, "out": {...}}`` or ``{"ok": False, "error": ...}``;
        with ``dedupe`` a single-node trial whose node PoB treats as identical to an
        earlier one gets that result and ``same_as`` (its index in ``trials``, from 1).
        """
        trials = [dict(t) for t in trials]
        out: list[dict[str, Any]] = []
        for start in range(0, len(trials), BATCH):
            chunk = trials[start:start + BATCH]
            reply = self._call("wi_eval", session=self.id, trials=chunk, fields=self.fields,
                               dedupe=dedupe or None, offset=start or None, full_dps=self.full_dps or None,
                               dedupe_keep=(dedupe and start > 0) or None)
            out += _results(reply)
            self.trials += len(chunk)
        return out

    def apply(self, change: Mapping[str, Any]) -> dict[str, float]:
        """Make ``change`` permanent in the session; returns PoB's new numbers."""
        reply = self._call("wi_apply", session=self.id, change=dict(change), fields=self.fields)
        self.base = numbers(reply.get("base"))
        self.points_used = reply.get("points_used")
        self.points = reply.get("points") or self.points
        self.flags = reply.get("flags")
        self.groups = reply.get("groups") or self.groups
        self.main_group = int(reply.get("main_group") or self.main_group)
        return self.base

    def check(self, changes: Iterable[Mapping[str, Any]]) -> tuple[dict[str, float], list[dict[str, Any]]]:
        """PoB's full calculation for each change, made for real in a fresh hidden copy
        of the session's build (about 0.5 s each). Returns the full calculation of the
        build itself and, per change, ``{"ok": True, "out": {...}}`` or an error."""
        base: dict[str, float] = {}
        out: list[dict[str, Any]] = []
        batches = [[dict(c)] for c in changes] or [[]]  # one per request: each loads a build (~0.5 s)
        for batch in batches:
            reply = self._call("wi_check", session=self.id, changes=batch, fields=self.fields)
            base = numbers(reply.get("full_base")) or base
            out += _results(reply)
        return base, out

    def tree(self, max_cost: int = 0, types: Sequence[str] | None = None,
             nodes: Sequence[Any] | None = None, weapon_sets: bool = False) -> dict[str, Any]:
        """The session's passive tree from PoB's own path data: `reach` (unallocated nodes
        of `types` within `max_cost` points, each with its path, anchor first), `allocated`
        (with `removable` and `weapon_set`), `wanted` (each of `nodes`, a name or id, whatever its distance)
        and `points`. With `weapon_sets`, `reach` also has the paths into each weapon set
        (`weapon_set`), and weapon-set passives are removable."""
        return self._call("wi_tree", session=self.id, max_cost=max_cost,
                          types=list(types) if types else None, nodes=list(nodes) if nodes else None,
                          weapon_sets=weapon_sets or None)

    def group_outputs(self) -> list[dict[str, Any]]:
        """PoB's numbers for every socket group and each of its stat sets (e.g. a herald's explosion)."""
        return self._call("wi_groups", session=self.id, fields=self.fields).get("groups") or []

    def links(self) -> dict[str, Any]:
        """The session's allocated passives with their allocated neighbours (`nodes`: id, name,
        type, links, fixed for class start / ascendancy / weapon-set passives), and the
        build's `gems` and `items` with PoB's level requirements."""
        return self._call("wi_links", session=self.id)

    def level(self) -> dict[str, Any]:
        """The character level PoB's top bar requires for the session's tree now
        (`required_level`), its `points_used` and its `ascendancy_points`."""
        reply = self._call("wi_level", session=self.id)
        return {"required_level": reply.get("required_level"), "points_used": reply.get("points_used"),
                "ascendancy_points": reply.get("ascendancy_points")}

    def gem_groups(self) -> dict[str, Any]:
        """PoB's gem group limit: `count` (groups PoB counts), `allowed` and `counted`
        (the numbers of the groups that count)."""
        return self._call("wi_gem_groups", session=self.id)

    def export(self) -> str:
        return self._call("wi_export", session=self.id)["xml"]

    def close(self) -> None:
        try:
            self._call("wi_close", session=self.id)
        except (PoBCalcError, PoBUnavailable):
            pass
        if self._own:
            self.bridge.close()

    def __enter__(self) -> "WhatIf":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


__all__ = ["WhatIf", "BATCH"]
