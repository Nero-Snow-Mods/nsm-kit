"""Take a mod's notes out of the packaged copies of its files (DESIGN #18): comments and docstrings in Python, comments
in Lua and HTML pages, and the documentation cells of JSON files, with private names and paths in cells. Run by
nsm-package on the package's app/ and by nsm-export on an export, never on a repo. Moved from Resident Evil REmix's
tools/release/strip.py (REmix main c41255ff); what counts as private is the mod's data (`package.privateWords`), not
this file's.

Line numbers stay as they were, so a traceback in a player's log still points at the right line of the repo's file.
Each stripper checks its own result (Python: the same syntax tree less the docstrings; Lua: the same tokens) and
raises StripError on any difference, which stops packaging. Then find_leaks() names any file still holding a private
word, a user folder or a pointer to the mod's in-house notes.
"""
import ast
import io
import json
import re
import tokenize
from pathlib import Path

# text cells that only explain: removed wherever they hold a string (a `notes` list or table is data, so it stays)
NOTE_KEYS = {"notes", "note", "_note", "comment", "about", "bytesNote"}
SHEET_META = {"columns"}    # a sheet's column descriptions, top level
# a user folder in a binary of ours, in ASCII or UTF-16-LE (REmix #1881: an assert's __FILE__ put the builder's in a
# DLL). REmix's UTF-16 half wanted "C:" then a zero byte, which UTF-16 never writes ("C", 0, ":", 0): fixed here
BINARY_LEAKS = re.compile(rb"[A-Za-z]:[/\\]+Users[/\\]|[A-Za-z]\x00:\x00[/\\]\x00U\x00s\x00e\x00r\x00s\x00", re.I)
# never in a shipped file of ours: a user folder, or a Claude's instructions file; spelled so this file doesn't match
ALWAYS = r"[A-Za-z]:[/\\]+Users[/\\]|CLAUDE[.]md"


class StripError(RuntimeError):
    pass


class Private:
    """What must not ship, from the mod's in-house words file (`package.privateWords`, JSON):
    {"words": [...], "people": [...], "paths": [...]}: words are names, usernames and ids that never ship; people are
    the authors' names, which may stand in public credits but not in a code aside; paths are prefixes of the mod's
    in-house notes (docs/wiki/), never pointed at from a shipped file. All matched case-insensitively."""

    def __init__(self, words=(), people=(), paths=()):
        self.words, self.people, self.paths = tuple(words), tuple(people), tuple(paths)
        alts = [ALWAYS] + [re.escape(p) for p in self.paths] + [re.escape(w) for w in self.words + self.people]
        self.leaks = re.compile("|".join(alts), re.I)
        private = "|".join([r"CLAUDE[.]md"] + [re.escape(p) + r"[^\s,;)\"']*" for p in self.paths]
                           + [re.escape(w) for w in self.people + self.words])
        self._aside = re.compile(r"\s*\([^()]*(?:" + private + r")[^()]*\)", re.I)
        self._bare = re.compile(private, re.I)

    @classmethod
    def load(cls, path):
        """From the words file; a missing file (a public export, already stripped and scanned) means none."""
        p = Path(path) if path else None
        if p is None or not p.is_file():
            return cls()
        d = json.loads(p.read_text(encoding="utf-8"))
        return cls(d.get("words", ()), d.get("people", ()), d.get("paths", ()))

    def scrub(self, text):
        """Text without an aside naming a person or the private notes, or the bare name or path."""
        return self._bare.sub("", self._aside.sub("", text))

    def leaky(self, line, allow_people=False):
        """Whether a line holds something that must not ship; allow_people: the authors' names may (public credits)."""
        if allow_people:
            for name in self.people:
                line = re.sub(re.escape(name), "", line, flags=re.I)
        return bool(self.leaks.search(line))


NOBODY = Private()


def _docstring_nodes(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                yield first


def _dump_without_docstrings(tree):
    for doc in _docstring_nodes(tree):
        doc.value.value = ""
    return ast.dump(tree)


def strip_python(text, name="<file>"):
    """Comments out, each docstring an empty string on its first line; every line kept."""
    tree = ast.parse(text)
    lines = text.split("\n")
    # bottom first, so earlier spans keep their offsets
    for doc in sorted(_docstring_nodes(tree), key=lambda n: n.lineno, reverse=True):
        first = lines[doc.lineno - 1].encode("utf-8")
        last = lines[doc.end_lineno - 1].encode("utf-8")
        head, tail = first[:doc.col_offset].decode("utf-8"), last[doc.end_col_offset:].decode("utf-8")
        lines[doc.lineno - 1:doc.end_lineno] = [head + '""' + tail] + [""] * (doc.end_lineno - doc.lineno)
    out = "\n".join(lines)
    gone = [t.start for t in tokenize.generate_tokens(io.StringIO(out).readline) if t.type == tokenize.COMMENT]
    lines = out.split("\n")
    for row, col in reversed(gone):
        lines[row - 1] = lines[row - 1][:col].rstrip()
    out = "\n".join(line.rstrip() if not line.strip() else line for line in lines)
    if _dump_without_docstrings(ast.parse(out)) != _dump_without_docstrings(ast.parse(text)):
        raise StripError(f"{name}: stripping changed the code")
    if out.count("\n") != text.count("\n"):
        raise StripError(f"{name}: stripping moved lines")
    return out


_LONG_OPEN = re.compile(r"\[(=*)\[")


def _lua_parts(text):
    """(kind, source text) in order: "comment", "string" or "code"."""
    i, n, start = 0, len(text), 0

    def flush(upto):
        return [("code", text[start:upto])] if upto > start else []
    parts = []
    while i < n:
        c = text[i]
        if text.startswith("--", i):
            parts += flush(i)
            m = _LONG_OPEN.match(text, i + 2)
            if m:
                close = "]" + m.group(1) + "]"
                end = text.find(close, m.end())
                if end < 0:
                    raise StripError("an unclosed Lua long comment")
                end += len(close)
            else:
                end = text.find("\n", i)
                end = n if end < 0 else end
            parts.append(("comment", text[i:end]))
            i = start = end
        elif c in "\"'":
            parts += flush(i)
            j = i + 1
            while j < n and text[j] != c:
                if text[j] == "\n":
                    raise StripError("a Lua string runs past its line")
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                raise StripError("an unclosed Lua string")
            parts.append(("string", text[i:j + 1]))
            i = start = j + 1
        elif c == "[" and (m := _LONG_OPEN.match(text, i)):
            parts += flush(i)
            close = "]" + m.group(1) + "]"
            end = text.find(close, m.end())
            if end < 0:
                raise StripError("an unclosed Lua long string")
            parts.append(("string", text[i:end + len(close)]))
            i = start = end + len(close)
        else:
            i += 1
    return parts + flush(n)


def _lua_tokens(text):
    out = []
    for kind, part in _lua_parts(text):
        if kind == "string":
            out.append(part)
        elif kind == "code":
            out += part.split()
    return out


def strip_lua(text, name="<file>"):
    out = "".join("\n" * part.count("\n") if kind == "comment" else part for kind, part in _lua_parts(text))
    out = "\n".join(line.rstrip() for line in out.split("\n"))
    if _lua_tokens(out) != _lua_tokens(text) or any(k == "comment" for k, _ in _lua_parts(out)):
        raise StripError(f"{name}: stripping changed the code")
    if out.count("\n") != text.count("\n"):
        raise StripError(f"{name}: stripping moved lines")
    return out


def strip_page(text):
    """An HTML page: HTML and CSS comments, and JavaScript comments on their own line or after a statement's end."""
    blank = lambda m: "\n" * m.group(0).count("\n")      # noqa: E731
    text = re.sub(r"<!--.*?-->", blank, text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", blank, text, flags=re.S)
    text = re.sub(r"^[ \t]*//.*$", "", text, flags=re.M)
    return re.sub(r"([;{}])[ \t]+//[^\n`'\"]*$", r"\1", text, flags=re.M)


def strip_json(text, private=NOBODY):
    """Note cells out (NOTE_KEYS holding a string, a sheet's top-level `columns`), private names scrubbed from the rest;
    written compact. A file whose notes are data (`package.keepNotes`) isn't given to this."""
    data = json.loads(text)

    def clean(v, top=False):
        if isinstance(v, dict):
            return {k: clean(x) for k, x in v.items()
                    if not (k in NOTE_KEYS and isinstance(x, str)) and not (top and k in SHEET_META)}
        if isinstance(v, list):
            return [clean(x) for x in v]
        return private.scrub(v) if isinstance(v, str) else v
    return json.dumps(clean(data, top=True), ensure_ascii=False, separators=(",", ":"))


def strip_file(f, rel="", private=NOBODY):
    """Strip one file in place by its kind; returns its suffix, or None for a kind left as it is."""
    f = Path(f)
    if f.suffix not in (".py", ".lua", ".html", ".json"):
        return None
    text = f.read_text(encoding="utf-8")
    if f.suffix == ".py":
        out = strip_python(text.replace("\r\n", "\n"), rel)
    elif f.suffix == ".lua":
        out = strip_lua(text.replace("\r\n", "\n"), rel)
    elif f.suffix == ".html":
        out = strip_page(text.replace("\r\n", "\n"))
    else:
        out = strip_json(text, private)
    f.write_text(out, encoding="utf-8", newline="\n")
    return f.suffix


def find_leaks(root, files, private=NOBODY, allow_people=False):
    """[(file, line number, the line)] of the given text files (paths relative to root) that still hold something that
    must not ship."""
    out = []
    for rel in files:
        f = Path(root) / rel
        if f.suffix.lower() in (".dll", ".pyd", ".exe", ".pyc"):
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        out += [(rel, n, line.strip()[:160]) for n, line in enumerate(text.split("\n"), 1)
                if private.leaky(line, allow_people)]
    return out


def find_binary_leaks(files):
    """[file] of the given binaries (a mod's own DLLs, compiled bytecode) that hold a user folder path (REmix #1881)."""
    return [f for f in files if BINARY_LEAKS.search(Path(f).read_bytes())]
