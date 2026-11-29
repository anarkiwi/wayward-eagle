"""The last rewrites of each piece of a reduced function (:func:`finished`)."""

from __future__ import annotations

from .fold import folded
from .joins import rejoined
from .listflow import propagated, reachable, unstored
from .lockstep import lockstepped
from .refine import Rotation, refined, trimmed
from .shifts import shifted
from .sink import sunk
from .split import split
from .undo import undone


def finished(items, void, types, stops=None, typed=(None, None)):
    """Statements ``items`` of a function (returning nothing when ``void``) refined
    (:func:`~wayward_eagle.c.refine.refined`, rotated), copies propagated, single-use
    temporaries folded (:func:`~wayward_eagle.c.fold.folded`; ``typed``: the type tree the
    function returns and ``outer`` as it takes them), comma conditions split
    (:func:`~wayward_eagle.c.split.split`), undone steps dropped
    (:func:`~wayward_eagle.c.undo.undone`), dead stores and unreached statements dropped,
    trailing jumps trimmed and forward gotos left sunk (:func:`~wayward_eagle.c.sink.sunk`)."""
    local = set(types)
    items = reachable(
        lockstepped(Rotation(types, stops)(refined(items, local)), types, stops), stops
    )
    items = shifted(folded(propagated(items, types, stops), types, *typed, stops), types)
    items = split(items)
    items = undone(items, types, typed[1])
    return rejoined(sunk(trimmed(unstored(items, local, stops), void)), local, typed[1])
