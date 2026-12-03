"""Write each pickled ``reduce_function`` call's input function and its reduction as C:
``reduce_show.py CAPDIR OUTDIR`` writes ``OUTDIR/<name>.in.c`` and ``OUTDIR/<name>.out.c``
for every call (:mod:`tools.reduce_hook` captures them)."""

import pathlib
import pickle
import sys

from tqdm import tqdm

from wayward_eagle.c import prototypes, reduce_function, render


def main(argv=None):
    """Write the calls' C."""
    cap, out = map(pathlib.Path, (argv or sys.argv[1:])[:2])
    out.mkdir(parents=True, exist_ok=True)
    for path in tqdm(sorted(cap.glob("*.pkl")), desc="calls", unit="call"):
        _, args, kwargs = pickle.loads(path.read_bytes())
        name = args[0].decl.name
        (out / f"{name}.in.c").write_text(render([args[0]]), encoding="utf-8")
        got = reduce_function(*args, **kwargs)
        (out / f"{name}.out.c").write_text(render(prototypes(got) + got), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
