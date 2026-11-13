"""T-SQL helpers: name qualification and a token scan for code that sqlglot cannot parse.

sqlglot parses T-SQL tables and most views, but not whole stored-procedure bodies (cursors,
RETURN, TRY/CATCH and similar). For those, ``scan`` lexes the text itself (comments, strings,
[bracketed] names) and reads the object names that follow FROM, JOIN, INTO, UPDATE, DELETE,
MERGE, USING, TRUNCATE TABLE and EXEC. It reports what the code reads, writes and calls; the
graph builder then keeps only names that resolve to real tables, views and routines, so a
mis-read alias or temporary name is dropped rather than invented.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_WORD = re.compile(r"[A-Za-z_@#$À-￿][\w@#$À-￿]*")
_NUMBER = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")

RESERVED = {
    "ADD", "ALL", "ALTER", "AND", "ANY", "APPLY", "AS", "ASC", "BEGIN", "BETWEEN", "BREAK", "BY", "CASCADE",
    "CASE", "CATCH", "CHECK", "CLOSE", "CLUSTERED", "COMMIT", "CONSTRAINT", "CONTINUE", "CREATE", "CROSS",
    "CURSOR", "DEALLOCATE", "DECLARE", "DEFAULT", "DELETE", "DESC", "DISTINCT", "DROP", "ELSE", "END",
    "EXCEPT", "EXEC", "EXECUTE", "EXISTS", "FETCH", "FOR", "FOREIGN", "FROM", "FULL", "FUNCTION", "GO",
    "GOTO", "GRANT", "GROUP", "HAVING", "IF", "IN", "INDEX", "INNER", "INSERT", "INTERSECT", "INTO", "IS",
    "JOIN", "KEY", "LEFT", "LIKE", "MATCHED", "MERGE", "NEXT", "NONCLUSTERED", "NOT", "NULL", "OF",
    "OFFSET", "ON", "ONLY", "OPEN", "OPTION", "OR", "ORDER", "OUTER", "OUTPUT", "OVER", "PARTITION",
    "PIVOT", "PRIMARY", "PRINT", "PROC", "PROCEDURE", "RAISERROR", "REFERENCES", "RETURN", "RETURNS",
    "REVOKE", "RIGHT", "ROLLBACK", "ROWS", "SELECT", "SET", "TABLE", "THEN", "THROW", "TOP", "TRAN",
    "TRANSACTION", "TRIGGER", "TRUNCATE", "TRY", "UNION", "UNIQUE", "UNPIVOT", "UPDATE", "USING", "VALUES",
    "VIEW", "WAITFOR", "WHEN", "WHERE", "WHILE", "WITH",
}
SYSTEM_SCHEMAS = {"sys", "information_schema"}


@dataclass
class Token:
    kind: str  # word | ident | string | number | punct
    text: str
    upper: str = ""

    def is_name(self) -> bool:
        return self.kind == "ident" or (self.kind == "word" and self.upper not in RESERVED)


def lex(sql: str) -> list[Token]:
    out: list[Token] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch.isspace():
            i += 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j == -1 else j + 2
        elif ch == "'" or (ch in "Nn" and sql.startswith("'", i + 1)):
            i += 1 if ch == "'" else 2
            buf = []
            while i < n:
                if sql[i] == "'":
                    if sql.startswith("''", i):
                        buf.append("'")
                        i += 2
                        continue
                    i += 1
                    break
                buf.append(sql[i])
                i += 1
            out.append(Token("string", "".join(buf)))
        elif ch in "[\"":
            close = "]" if ch == "[" else '"'
            j = i + 1
            buf = []
            while j < n:
                if sql[j] == close:
                    if sql.startswith(close * 2, j):
                        buf.append(close)
                        j += 2
                        continue
                    break
                buf.append(sql[j])
                j += 1
            out.append(Token("ident", "".join(buf)))
            i = j + 1
        elif m := _WORD.match(sql, i):
            out.append(Token("word", m.group(0), m.group(0).upper()))
            i = m.end()
        elif m := _NUMBER.match(sql, i):
            out.append(Token("number", m.group(0)))
            i = m.end()
        else:
            out.append(Token("punct", ch))
            i += 1
    return out


@dataclass
class Scan:
    reads: set[str] = field(default_factory=set)
    writes: set[str] = field(default_factory=set)
    calls: set[str] = field(default_factory=set)  # procedures (EXEC)
    functions: set[str] = field(default_factory=set)  # schema.function(...) and table-valued functions
    # Every name the code uses (lower case, including names inside string literals: dynamic SQL), and
    # whether it takes whole rows (SELECT *, x.*, INSERT without a column list). The graph uses these to
    # tell whether code that reads a table can depend on one of its columns.
    names: set[str] = field(default_factory=set)
    star: bool = False
    star_tables: set[str] = field(default_factory=set)  # the tables it takes whole rows from or into
    # Tables and routines named only inside string literals that read as SQL (dynamic SQL): possible.
    dynamic: Scan | None = None


def _read_name(toks: list[Token], i: int) -> tuple[list[str], int]:
    """Read a dotted name starting at toks[i]. Returns (parts, index after the name)."""
    if i >= len(toks) or not toks[i].is_name():
        return [], i
    parts = [toks[i].text]
    j = i + 1
    while j + 1 < len(toks) and toks[j].text == "." and toks[j].kind == "punct":
        nxt = toks[j + 1]
        if nxt.text == "." and nxt.kind == "punct":  # db..table: default schema
            parts.append("dbo")
            j += 1
            continue
        if nxt.kind not in ("word", "ident"):
            break
        parts.append(nxt.text)
        j += 2
    return parts, j


def _is_local(parts: list[str]) -> bool:
    first = parts[0]
    return first.startswith(("#", "@")) or first.lower() in SYSTEM_SCHEMAS


def _alias_after(toks: list[Token], j: int) -> str | None:
    if j < len(toks) and toks[j].upper == "AS" and j + 1 < len(toks) and toks[j + 1].kind in ("word", "ident"):
        return toks[j + 1].text.lower()
    if j < len(toks) and toks[j].is_name():
        return toks[j].text.lower()
    return None


_DYNAMIC_SQL = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|MERGE|EXEC|EXECUTE|CREATE|ALTER|FROM|JOIN)\b", re.I)
_STRING_WORDS = re.compile(r"\[([^\]]+)\]|([A-Za-z_][\w]*)")


def scan(sql: str, depth: int = 0) -> Scan:
    toks = lex(sql)
    n = len(toks)
    up = [t.upper if t.kind == "word" else "" for t in toks]

    # Names that are not tables: CTEs, cursors.
    local: set[str] = set()
    for i, t in enumerate(toks):
        if t.is_name() and i + 2 < n and up[i + 1] == "AS" and toks[i + 2].text == "(" and i > 0 \
                and (up[i - 1] == "WITH" or toks[i - 1].text == ","):
            local.add(t.text.lower())
        if up[i] == "DECLARE" and i + 2 < n and toks[i + 1].is_name() and up[i + 2] == "CURSOR":
            local.add(toks[i + 1].text.lower())

    def stmt_end(i: int) -> int:
        j = i
        while j < n and toks[j].text != ";":
            j += 1
        return j

    def resolve_alias(alias: str, i: int) -> list[str] | None:
        """UPDATE x / DELETE x where x is an alias defined later in the same statement."""
        end = stmt_end(i)
        for j in range(i + 1, end):
            if up[j] in ("FROM", "JOIN"):
                parts, k = _read_name(toks, j + 1)
                if parts and _alias_after(toks, k) == alias:
                    return parts
        return None

    out = Scan()
    obj_idx: set[int] = set()  # tokens that spell a table or routine name, not a column

    def read(j: int) -> tuple[list[str], int]:
        parts, k = _read_name(toks, j)
        if parts:
            obj_idx.update(range(j, k))
        return parts, k

    def add(bucket: set[str], parts: list[str]) -> None:
        if parts and not _is_local(parts) and not (len(parts) == 1 and parts[0].lower() in local):
            bucket.add(".".join(p.lower() for p in parts))

    def star_at(k: int) -> None:
        """SELECT * (or x.*) at token k: every table its statement reads takes whole rows."""
        for j in range(k, stmt_end(k)):
            if up[j] in ("FROM", "JOIN"):
                add(out.star_tables, _read_name(toks, j + 1)[0])

    i = 0
    while i < n:
        u = up[i]
        if u in ("FROM", "JOIN", "USING", "APPLY"):
            if i > 0 and up[i - 1] in ("DELETE", "NEXT", "PRIOR", "FIRST", "LAST"):  # DELETE FROM / FETCH NEXT FROM
                i += 1
                continue
            parts, j = read(i + 1)
            while parts:
                if j < n and toks[j].text == "(":
                    add(out.functions, parts)
                else:
                    add(out.reads, parts)
                if u != "FROM":
                    break
                # FROM a, b (old-style join list)
                k = j
                if _alias_after(toks, k):
                    k += 2 if up[k] == "AS" else 1
                if k < n and toks[k].text == ",":
                    parts, j = read(k + 1)
                else:
                    break
            i = max(j, i + 1)
            continue
        if u in ("INSERT", "MERGE"):
            j = i + 1
            if j < n and up[j] == "INTO":
                j += 1
            parts, j = read(j)
            add(out.writes, parts)
            if u == "INSERT" and parts and not (j < n and toks[j].text == "("):  # no column list: every column
                add(out.star_tables, parts)
            i = max(j, i + 1)
            continue
        if u == "ALTER" and i + 1 < n and up[i + 1] == "TABLE":  # changes the table's definition (versioning, periods)
            parts, j = read(i + 2)
            add(out.writes, parts)
            i = max(j, i + 1)
            continue
        if u == "INTO" and i > 0 and up[i - 1] not in ("INSERT", "MERGE"):  # SELECT ... INTO x
            parts, j = read(i + 1)
            add(out.writes, parts)
            i = max(j, i + 1)
            continue
        if u in ("UPDATE", "DELETE"):
            if i > 0 and (up[i - 1] in ("ON", "FOR", "AFTER", "OF") or toks[i - 1].text == ","):
                i += 1
                continue
            j = i + 1
            if u == "DELETE" and j < n and up[j] == "FROM":
                j += 1
            if j < n and up[j] == "TOP":  # UPDATE TOP (n) x
                j += 1
                while j < n and toks[j].text != ")":
                    j += 1
                j += 1
            parts, k = read(j)
            if len(parts) == 1:
                target = resolve_alias(parts[0].lower(), i)
                if target:
                    parts = target
            add(out.writes, parts)
            i = max(k, i + 1)
            continue
        if u == "REFERENCES":  # ALTER TABLE ... ADD CONSTRAINT ... REFERENCES other (col)
            parts, j = read(i + 1)
            add(out.reads, parts)
            i = max(j, i + 1)
            continue
        if u == "TRUNCATE" and i + 1 < n and up[i + 1] == "TABLE":
            parts, j = read(i + 2)
            add(out.writes, parts)
            i = max(j, i + 1)
            continue
        if u in ("EXEC", "EXECUTE"):
            j = i + 1
            if j < n and up[j] == "AS":  # EXECUTE AS OWNER
                i += 2
                continue
            if j + 1 < n and toks[j].text.startswith("@") and toks[j + 1].text == "=":  # EXEC @rc = proc
                j += 2
            parts, k = read(j)
            if parts and not parts[-1].lower().startswith(("sp_", "xp_")):
                add(out.calls, parts)
            i = max(k, i + 1)
            continue
        # schema.function( ... ) anywhere in an expression
        if toks[i].kind in ("word", "ident") and i + 1 < n and toks[i + 1].text == ".":
            parts, j = _read_name(toks, i)  # alias.column too: only a function call names an object
            if len(parts) >= 2 and j < n and toks[j].text == "(":
                obj_idx.update(range(i, j))
                add(out.functions, parts)
            i = max(j, i + 1)
            continue
        i += 1

    # The names the code uses (columns, variables, aliases), and whole-row reads. Inside a string literal,
    # dynamic SQL is scanned like code (its tables are kept apart: possible); any other string counts only
    # for its [bracketed] names, such as a column list built into dynamic SQL.
    dyn = Scan()
    for k, t in enumerate(toks):
        if k in obj_idx:
            continue
        if t.kind == "ident" or (t.kind == "word" and t.upper not in RESERVED):
            out.names.add(t.text.lower())
        elif t.kind == "string":
            if depth < 2 and _DYNAMIC_SQL.search(t.text):
                inner = scan(t.text, depth + 1)
                for attr in ("reads", "writes", "calls", "functions", "names", "star_tables"):
                    getattr(dyn, attr).update(getattr(inner, attr))
            else:
                out.names.update(a.lower() for a, _ in _STRING_WORDS.findall(t.text) if a)
        elif t.text == "*" and k > 0 and (up[k - 1] in ("SELECT", "DISTINCT") or toks[k - 1].text == "."
                                          or (toks[k - 1].kind == "number" and k > 1 and up[k - 2] == "TOP")):
            star_at(k)
    out.names |= dyn.names
    out.star = bool(out.star_tables)
    if any((dyn.reads, dyn.writes, dyn.calls, dyn.functions)):
        out.dynamic = dyn
    return out


_HEAD = re.compile(r"^\s*(?:CREATE\s+(?:OR\s+ALTER\s+)?|ALTER\s+)(PROC|PROCEDURE|FUNCTION|TRIGGER|VIEW)\b",
                   re.IGNORECASE)


def strip_leading_comments(sql: str) -> str:
    s = sql
    while True:
        s = s.lstrip()
        if s.startswith("--"):
            j = s.find("\n")
            s = "" if j == -1 else s[j + 1:]
        elif s.startswith("/*"):
            j = s.find("*/")
            s = "" if j == -1 else s[j + 2:]
        else:
            return s


def module_header(sql: str) -> tuple[str, str] | None:
    """('procedure'|'function'|'trigger'|'view', raw dotted name) for CREATE/ALTER of a module."""
    s = strip_leading_comments(sql)
    m = _HEAD.match(s)
    if not m:
        return None
    kind = m.group(1).lower()
    kind = "procedure" if kind == "proc" else kind
    parts, _ = _read_name(lex(s[m.end():m.end() + 400]), 0)
    return (kind, ".".join(parts)) if parts else None


def dotted(text: str) -> str:
    """'[Integration].[City_Staging]' -> 'integration.city_staging'."""
    parts, _ = _read_name(lex(text), 0)
    return ".".join(p.lower() for p in parts)


def qualify(name: str, database: str | None = None, dialect: str = "postgres") -> str:
    """Lower-case dotted name; T-SQL defaults to schema dbo; a configured database is prefixed."""
    parts = [p for p in name.lower().split(".") if p]
    if not parts:
        return ""
    if dialect == "tsql" and len(parts) == 1:
        parts = ["dbo", *parts]
    if database and len(parts) == 2:
        parts = [database.lower(), *parts]
    if len(parts) > 3:  # linked server: server.db.schema.name
        parts = parts[-3:]
    return ".".join(parts)
