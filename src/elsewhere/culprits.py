"""Narrowing "something about that machine" down to the one thing that matters."""

from __future__ import annotations

from typing import Callable, List, Sequence, Tuple, TypeVar

T = TypeVar("T")
Fails = Callable[[List[T]], bool]


class OutOfPatience(Exception):
    """Raised by a `fails` callback once it has used up its share of runs."""


def find_causes(
    items: Sequence[T], fails: Fails[T], suspects: Callable[[List[T]], List[T]]
) -> Tuple[List[List[T]], bool]:
    """Find every independent reason why `fails(items)` is true.

    Each cause is a minimal group: it breaks the command on its own, and taking
    anything out of it makes the command work again. `suspects` may return items
    worth trying first. The flag is False if patience ran out before the end.
    """
    causes: List[List[T]] = []
    remaining = list(items)
    while remaining:
        try:
            if causes and not fails(remaining):
                break
        except OutOfPatience:
            return causes, False
        cause, finished = _shrink(remaining, fails, suspects(remaining))
        causes.append(cause)
        if not finished:
            return causes, False
        remaining = [item for item in remaining if item not in cause]
    return causes, True


def _shrink(items: List[T], fails: Fails[T], suspects: List[T]) -> Tuple[List[T], bool]:
    """Andreas Zeller's ddmin, with a short cut for obvious suspects."""
    current = list(items)
    parts = 2
    try:
        if len(current) > 1:
            for suspect in suspects:
                if fails([suspect]):
                    return [suspect], True
        while len(current) > 1:
            chunks = _split(current, parts)
            smaller = next((chunk for chunk in chunks if fails(chunk)), None)
            if smaller is not None:
                current, parts = smaller, 2
                continue
            if parts > 2:
                rests = ([item for item in current if item not in chunk] for chunk in chunks)
                smaller = next((rest for rest in rests if fails(rest)), None)
                if smaller is not None:
                    current, parts = smaller, parts - 1
                    continue
            if parts >= len(current):
                break
            parts = min(parts * 2, len(current))
    except OutOfPatience:
        return current, False
    return current, True


def _split(items: List[T], parts: int) -> List[List[T]]:
    size, extra = divmod(len(items), parts)
    chunks, start = [], 0
    for number in range(parts):
        end = start + size + (number < extra)
        chunks.append(items[start:end])
        start = end
    return chunks
