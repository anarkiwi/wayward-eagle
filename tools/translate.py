"""Run one ``cgen.translate`` of deity-informant from a saved-inputs pickle (a dict of
``image``, ``entries``, ``volatile``, ``sensitive_reads`` and ``kwargs``): ``translate.py PICKLE``.
"""

import pickle
import sys
import time

from deity_informant import cgen  # pylint: disable=import-error


def main(argv=None):
    """Translate and print the wall time."""
    path = (argv or sys.argv[1:])[0]
    with open(path, "rb") as f:
        doc = pickle.load(f)
    t = time.perf_counter()
    cgen.translate(
        doc["image"], doc["entries"], doc["volatile"], doc["sensitive_reads"], **doc["kwargs"]
    )
    print(f"{path}\t{time.perf_counter() - t:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
