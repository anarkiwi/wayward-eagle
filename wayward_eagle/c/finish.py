"""The last rewrites of each piece of a reduced function (:func:`finished`)."""

from __future__ import annotations

from .argue import argued
from .cases import cased
from .fold import folded
from .joins import rejoined
from .listflow import propagated, reachable, unstored
from .lockstep import lockstepped
from .ranges import ranged
from .refine import Rotation, refined, trimmed
from .returns import returned
from .retarget import retargeted
from .shifts import shifted
from .sink import sunk
from .split import split
from .stmt import unelsed
from .undo import undone


def finished(items, void, types, stops=None, typed=(None, None)):
    """Statements ``items`` of a function (returning nothing when ``void``) after the last
    rewrites, in the order docs/rewrites.md gives them (*Finishing*); ``types`` the
    variables' type trees, ``stops`` noreturn calls, ``typed`` the type tree the function
    returns and ``outer`` as :func:`~wayward_eagle.c.fold.folded` takes them."""
    local = set(types)
    items = reachable(
        lockstepped(Rotation(types, stops)(refined(items, local)), types, stops), stops
    )
    items = shifted(folded(propagated(items, types, stops), types, *typed, stops), types)
    items = argued(items, void, types, typed[1])
    items = cased(undone(ranged(split(items), types), types, typed[1]))
    items = trimmed(unstored(items, local, stops, typed[1]), void)
    items = rejoined(sunk(retargeted(items, types, typed[1], stops)), local, typed[1])
    items = folded(propagated(items, types, stops), types, *typed, stops)
    items = trimmed(unstored(items, local, stops, typed[1]), void)
    items = returned(items, types, typed[0]) if not void else items
    return unelsed(items, stops or (lambda _st: False))
