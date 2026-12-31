"""Which entry of one list is which entry of another, when some were added, removed or changed."""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Callable, Hashable, List, Optional, Sequence, Tuple


def pair(old: Sequence[Hashable], new: Sequence[Hashable],
         loosely: Optional[Callable[[Hashable], Hashable]] = None) -> List[Tuple[Optional[int], Optional[int]]]:
    """Index pairs (old, new), in order; None on one side for an entry the other list does not have.
    Equal entries belong together. Between those, as many old as new ones are the same entries
    changed; else those that are equal `loosely` (a key per entry) are."""
    pairs: List[Tuple[Optional[int], Optional[int]]] = []
    for kind, a, a_end, b, b_end in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind == "equal" or (kind == "replace" and a_end - a == b_end - b):
            pairs += zip(range(a, a_end), range(b, b_end))
        elif kind == "replace" and loosely is not None:
            inner = pair([loosely(e) for e in old[a:a_end]], [loosely(e) for e in new[b:b_end]])
            pairs += [(None if i is None else a + i, None if j is None else b + j) for i, j in inner]
        else:
            pairs += [(i, None) for i in range(a, a_end)] + [(None, i) for i in range(b, b_end)]
    return pairs


__all__ = ["pair"]
