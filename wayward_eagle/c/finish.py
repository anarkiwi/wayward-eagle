"""The last rewrites of each piece of a reduced function (:func:`finished`)."""

from __future__ import annotations

from .cases import cased
from .fold import folded
from .joins import rejoined
from .listflow import propagated, reachable, unstored
from .lockstep import lockstepped
from .ranges import ranged
from .refine import Rotation, refined, trimmed
from .retarget import retargeted
from .shifts import shifted
from .sink import sunk
from .split import split
from .stmt import unelsed
from .undo import undone


def finished(
    items, void, types, stops=None, typed=(None, None), readers=frozenset()
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Statements ``items`` of a function (returning nothing when ``void``) refined
    (:func:`~wayward_eagle.c.refine.refined`, rotated), copies propagated, single-use
    temporaries folded (:func:`~wayward_eagle.c.fold.folded`; ``typed``: the type tree the
    function returns and ``outer`` as it takes them), byte sign tests' shifts as ``asr8``
    (:func:`~wayward_eagle.c.shifts.shifted`), comma conditions split
    (:func:`~wayward_eagle.c.split.split`), byte tests narrowed by the test enclosing them
    (:func:`~wayward_eagle.c.ranges.ranged`), undone steps dropped
    (:func:`~wayward_eagle.c.undo.undone`), ``switch`` arms of one body merged
    (:func:`~wayward_eagle.c.cases.cased`), dead stores and unreached statements dropped,
    trailing jumps trimmed, gotos retargeted past copies that already hold
    (:func:`~wayward_eagle.c.retarget.retargeted`), forward gotos left sunk
    (:func:`~wayward_eagle.c.sink.sunk`) or rejoined (:func:`~wayward_eagle.c.joins.rejoined`,
    ``readers`` the callees storing nothing) and the ``else`` after a then arm that ends in a
    jump or a ``stops`` call dropped."""
    local = set(types)
    items = reachable(
        lockstepped(Rotation(types, stops)(refined(items, local)), types, stops), stops
    )
    items = shifted(folded(propagated(items, types, stops), types, *typed, stops), types)
    items = cased(undone(ranged(split(items), types), types, typed[1]))
    items = trimmed(unstored(items, local, stops), void)
    items = retargeted(items, types, typed[1], stops)
    items = rejoined(sunk(items), local, typed[1], known=(types, stops, readers))
    return unelsed(items, stops or (lambda _st: False))
