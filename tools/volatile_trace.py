"""Trace a program's volatile accesses: ``volatile_trace.py IN.ll OUT.ll`` rewrites each
``load volatile``, ``store volatile`` and volatile ``llvm.mem*`` call of clang's textual IR
into a call that logs it through ``__vlog`` (``volatile_trace.c``) and then does it."""

import re
import sys

LOAD = re.compile(r"^(\s*)(%[-\w.$]+) = load volatile (.*)$")
STORE = re.compile(r"^(\s*)store volatile (.*)$")
MEM = re.compile(r"^(\s*)(?:tail )?call void @llvm\.(memcpy|memmove|memset)\.[\w.]+\((.*)\)(.*)$")
MEM_OPS = {"memcpy": 2, "memmove": 3, "memset": 4}
OPEN, CLOSE = "([{<", ")]}>"


def split_top(text):
    """``text`` split at its commas outside brackets and quotes, each part stripped."""
    parts, depth, quoted, start = [], 0, False, 0
    for i, ch in enumerate(text):
        if ch == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif ch in OPEN:
            depth += 1
        elif ch in CLOSE:
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
    parts.append(text[start:].strip())
    return parts


def split_type(text):
    """``(type, rest)`` of IR text that starts with a type."""
    if text[0] in OPEN:
        depth = 0
        for i, ch in enumerate(text):
            depth += ch in OPEN
            depth -= ch in CLOSE
            if depth == 0:
                return text[: i + 1], text[i + 1 :].strip()
    head, _, rest = text.partition(" ")
    return head, rest.strip()


def bits(typ, val):
    """IR lines computing ``%b``, the ``i64`` logged for value ``val`` of ``typ``, and ``%b``'s
    spelling (a constant when no line is needed)."""
    m = re.fullmatch(r"i(\d+)", typ)
    if m:
        n = int(m.group(1))
        if n == 64:
            return [], val
        return [f"  %b = {'zext' if n < 64 else 'trunc'} {typ} {val} to i64"], "%b"
    if typ in ("float", "double"):
        width = 32 if typ == "float" else 64
        cast = [f"  %c = bitcast {typ} {val} to i{width}"]
        return cast + (["  %b = zext i32 %c to i64"] if width == 32 else []), (
            "%b" if width == 32 else "%c"
        )
    return [], "0"


class Helpers:
    """The logging helpers and tags an instrumented module needs, one per type and alignment."""

    def __init__(self):
        self.made, self.lines, self.tags, self.names = {}, [], {}, 0

    def fresh(self):
        """A number no other name of the module's has used."""
        self.names += 1
        return self.names

    def tag(self, text):
        """The global holding string ``text``."""
        if text not in self.tags:
            name = f"@__vtag.{len(self.tags)}"
            self.tags[text] = name
            self.lines.append(
                f'{name} = private unnamed_addr constant [{len(text) + 1} x i8] c"{text}\\00"'
            )
        return self.tags[text]

    def access(self, typ, align):
        """``(load helper, store helper)`` names for ``typ`` at ``align``."""
        key = (typ, align)
        if key not in self.made:
            k = len(self.made)
            tag = self.tag(typ.replace('"', "'"))
            al = f", {align}" if align else ""
            pre, b = bits(typ, "%v")
            self.lines += [
                f"define internal {typ} @__vld.{k}(ptr %p) {{",
                f"  %v = load volatile {typ}, ptr %p{al}",
                *pre,
                f"  call void @__vlog(i32 0, ptr {tag}, i64 {b})",
                f"  ret {typ} %v",
                "}",
                f"define internal void @__vst.{k}({typ} %v, ptr %p) {{",
                *pre,
                f"  call void @__vlog(i32 1, ptr {tag}, i64 {b})",
                f"  store volatile {typ} %v, ptr %p{al}",
                "  ret void",
                "}",
            ]
            self.made[key] = (f"@__vld.{k}", f"@__vst.{k}")
        return self.made[key]


def _align(parts):
    """The ``align N`` part of an access's operands, or ``''``."""
    return next((p for p in parts if p.startswith("align ")), "")


def _load(m, helpers):
    """A ``load volatile`` as a call of its logging helper."""
    indent, res, rest = m.groups()
    parts = split_top(rest)
    load, _ = helpers.access(parts[0], _align(parts))
    return [f"{indent}{res} = call {parts[0]} {load}({parts[1]})"]


def _store(m, helpers):
    """A ``store volatile`` as a call of its logging helper."""
    indent, rest = m.groups()
    parts = split_top(rest)
    typ, val = split_type(parts[0])
    _, store = helpers.access(typ, _align(parts))
    return [f"{indent}call void {store}({typ} {val}, {parts[1]})"]


def _mem(m, helpers, line):
    """A volatile ``llvm.mem*`` call, its size logged first."""
    indent, op = m.group(1), MEM_OPS[m.group(2)]
    size_t, size = split_type(split_top(m.group(3))[2])
    tag = helpers.tag(m.group(2))
    if size_t != "i64":
        wide = f"%__vsz.{helpers.fresh()}"
        return [
            f"{indent}{wide} = zext {size_t} {size} to i64",
            f"{indent}call void @__vlog(i32 {op}, ptr {tag}, i64 {wide})",
            line,
        ]
    return [f"{indent}call void @__vlog(i32 {op}, ptr {tag}, i64 {size})", line]


def rewrite(line, helpers):
    """``line`` with its volatile access logged, as one or more lines."""
    m = LOAD.match(line)
    if m:
        return _load(m, helpers)
    m = STORE.match(line)
    if m:
        return _store(m, helpers)
    m = MEM.match(line)
    if m and split_top(m.group(3))[-1].endswith("true"):
        return _mem(m, helpers, line)
    return [line]


def instrument(text):
    """Clang textual IR ``text`` with every volatile access logged through ``__vlog``."""
    helpers, out = Helpers(), []
    for line in text.splitlines():
        out += rewrite(line, helpers) if "volatile" in line or "@llvm.mem" in line else [line]
    out += helpers.lines + ["declare void @__vlog(i32, ptr, i64)"]
    return "\n".join(out) + "\n"


def main(argv=None):
    """Instrument IN.ll into OUT.ll."""
    src, dst = argv if argv is not None else sys.argv[1:]
    with open(src, encoding="utf-8") as f:
        text = instrument(f.read())
    with open(dst, "w", encoding="utf-8") as f:
        f.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
