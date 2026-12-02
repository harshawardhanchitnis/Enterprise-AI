"""Names an answer writes as identifiers, looked up in the index (fewer made-up claims, step 1).

A model that has not seen an object still writes about it with confidence: a column that is not in the table, a
method the class does not have, a measure the report never defined. Every such name is written in backticks, so code
can check it without a second model: a name is known when the knowledge graph (in the answer's systems) has an object
by that name, or when the question or an excerpt the model was given contains it. Anything else is reported in
``unknown_names``.

Only spans shaped like a name are checked: ``schema.table``, ``Class.method()``, ``Table[Column]``, ``[Measure]``,
``path/to/file.ext``, ``GET /owners``, ``Report > Page`` and capitalised multi-word names such as ``Load Sale Fact``.
Expressions, literals, numbers, annotations, keywords and lower-case phrases are left alone. A name the sentence
says is absent ("there is no `x` column") is not a claim that it exists, and is not reported.
"""

from __future__ import annotations

import re

PROBLEM = "These names are not in the indexed sources or the evidence"
_FENCE = re.compile(r"(?ms)^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[ \t]*$")
_SPAN = re.compile(r"(?<!`)`([^`\n]{2,160})`(?!`)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n")
_CALL = re.compile(r"^(.+?)\((.*)\)$")
_IDENT = r"[A-Za-z_][\w$]*"
_SHAPES = [
    re.compile(rf"^{_IDENT}(?:\.{_IDENT})*$"),                                    # owners, Owner.getPet, a.b.c
    re.compile(r"^(?:'[^'\[\]]+'|[A-Za-z_][\w ]*)?\[[\w .-]+\](?:\.\w+)?$"),     # [Measure], Table[Col], 'T T'[c]
    re.compile(r"^[\w.{}-]+(?: [\w.{}-]+)*(?:/[\w .{}\[\]-]+)+$"),               # path/to/file.sql, Report/Page
    re.compile(r"^(?:GET|POST|PUT|PATCH|DELETE) /\S*$"),                          # GET /owners/{ownerId}
    re.compile(r"^[^<>]+?(?: > [^<>]+)+$"),                                       # Report > Page > visual
    re.compile(r"^[A-Z][\w-]*(?: (?:[A-Z0-9][\w-]*|of|by|per|and|for|to|in|on|the|a))+$"),  # Load Sale Fact
]
# SQL, DAX and code words, types and literals: never names of indexed objects.
_WORDS = set("""
select from where join inner outer left right full cross on group by order having limit top distinct union all
insert into update delete merge values set create alter drop table view index procedure function trigger exec execute
with as and or not null is in like between case when then else end over partition row_number rank count sum avg min
max average averagex sumx countx countrows calculate filter divide related relatedtable distinctcount values all
allexcept selectedvalue if switch blank format date datetime int integer bigint smallint tinyint decimal numeric
float real money bit char varchar nvarchar text string boolean bool true false none void var let const this new
return public private protected static final class interface enum extends implements import package try catch throw
self def lambda yield async await go nolock coalesce isnull cast convert getdate getutcdate dateadd datediff
datepart date_trunc now current_date current_timestamp asc desc primary foreign key references default unique
check constraint serial identity json xml yes no
sysdatetime sysutcdatetime sysdatetimeoffset getutcdate current_user session_user system_user newid newsequentialid
scope_identity row_count rowcount error_message error_number xact_state try_cast try_convert iif choose concat
concat_ws string_agg string_split isjson json_value json_query openjson format_message datefromparts eomonth
year month day hour minute second upper lower trim ltrim rtrim substring replace len length round floor ceiling
abs nullif greatest least extract interval now today
""".split())
_NEGATION = re.compile(r"\b(?:no|not|never|without|nor|neither|none)\b|n't\b", re.I)
_ABSENT = re.compile(r"\b(?:does not|doesn't|do not|don't) (?:exist|appear)|\bno such\b|\bnot (?:found|present|defined|"
                     r"indexed|listed|shown)\b|\bnot in the (?:index|sources|evidence|excerpts)\b"
                     r"|\b(?:is|are) (?:absent|missing)\b", re.I)
_DENIED = re.compile(r"\W*(?:(?:is|are|was|were|does|do)\s+not|isn't|aren't|wasn't|weren't|doesn't|don't|never)\b",
                     re.I)  # "`loyalty_points` is not a column"
_PART_SPLIT =re.compile(r"\s*(?:[./\[\]{}]| > )\s*")
_EXTENSIONS = {"sql", "java", "py", "ps1", "md", "html", "yml", "yaml", "json", "tmdl", "pbir", "dtsx", "csv", "xml",
               "cs", "ts", "js", "txt", "pbix"}


def norm(text: str) -> str:
    """Case, quotes and spacing removed: SQL names are case-insensitive, Java ones are compared the same way."""
    return re.sub(r"\s+", " ", re.sub(r"[`'\"]", "", text or "")).strip().casefold()


def _squash(name: str) -> str:
    """One identifier in any case style: phone_number, phoneNumber and PhoneNumber are the same."""
    return re.sub(r"[^a-z0-9]", "", (name or "").casefold())


def _name(span: str) -> str | None:
    """The span as a name to look up, or None when it is not shaped like one."""
    text = span.strip()
    if not text or text[0] in "'\"@#$\\" or re.fullmatch(r"[\d\s.,:%+-]+", text):
        return None  # a literal, annotation, number or date
    if text[0] in "_." or text[-1] in "_.":
        return None  # a naming affix such as `_Staging` or `dim_`, not one object's name
    call = _CALL.match(text)
    if call and re.fullmatch(rf"{_IDENT}(?:\.{_IDENT})*", call[1]):
        text = call[1]  # owner.getPets() and Owner.getPet(Integer id) name the method
    if len(text) < 3 or norm(text) in _WORDS or not any(p.match(text) for p in _SHAPES):
        return None
    if " > " in text and not all(re.fullmatch(r"[A-Za-z][^<>=]*", p.strip()) for p in text.split(" > ")):
        return None  # "specialty_count > 0" is a comparison, not "Report > Page"
    if " " in text and not re.search(r"[\[/>]", text) and text.split()[0].lower() in _WORDS - {"set"}:
        return None  # "GROUP BY", "INSERT INTO": keywords, however capitalised
    return text


def candidates(answer: str) -> list[tuple[str, str]]:
    """(name, the sentence it stands in) for every name-shaped span outside code and diagram blocks, skipping names
    the sentence says are absent."""
    prose = _FENCE.sub(" ", answer or "")
    out: list[tuple[str, str]] = []
    for sentence in _SENTENCE_END.split(prose):
        for m in _SPAN.finditer(sentence):
            name = _name(m[1])
            if name is None:
                continue
            before = sentence[max(0, m.start() - 40):m.start()]
            after = sentence[m.end():m.end() + 40]
            if _NEGATION.search(before) or _DENIED.match(after) or _ABSENT.search(sentence):
                continue
            out.append((name, sentence))
    return out


def name_index(graph, sources: set[str] | None, extra: set[str] | list[str] = ()) -> set[str]:
    """Every way the graph's objects in scope may be written: full name, last one or two dotted parts, the inner name of
    ``[Measure]`` and ``Table[Column]``, report page, method/endpoint path and file path or file name; plus the source
    names and ``extra`` (the configured system names)."""
    known: set[str] = {norm(x) for x in extra}
    if graph is None:
        return known
    for _, d in graph.graph.nodes(data=True):
        if d.get("source"):
            known.add(norm(d["source"]))
        if sources is not None and d.get("source") not in sources:
            continue
        for raw in (d.get("name") or "", d.get("path") or ""):
            if not raw:
                continue
            known.add(norm(raw))
            dotted = raw.split(".")
            known |= {norm(".".join(dotted[-2:])), norm(dotted[-1])}
            if "/" in raw:
                tail = raw.replace("\\", "/").split("/")
                known |= {norm("/".join(tail[-i:])) for i in range(1, len(tail))}
            if " > " in raw:
                pieces = raw.split(" > ")
                known |= {norm(" > ".join(pieces[i:])) for i in range(1, len(pieces))}
            bracket = re.fullmatch(r"(.*?)\[(.+)\]", raw)
            if bracket:
                known.add(norm(bracket[2]))
            endpoint = re.fullmatch(r"(?:GET|POST|PUT|PATCH|DELETE) (/\S*)", raw)
            if endpoint:
                known.add(norm(endpoint[1]))
    known.discard("")
    return known


def column_index(graph, sources: set[str] | None) -> dict[str, set[str]]:
    """Table or view (full name, ``schema.table``, ``table``; Power BI table name) -> its column names, from the
    graph's columns in scope. A parsed schema lists every column, so a column it lacks is a made-up one."""
    out: dict[str, set[str]] = {}
    if graph is None:
        return out
    for _, d in graph.graph.nodes(data=True):
        if d.get("kind") != "column" or (sources is not None and d.get("source") not in sources):
            continue
        name = d.get("name") or ""
        bracket = re.fullmatch(r"(.+?)\[(.+)\]", name)
        if bracket:  # Power BI: Daily Sales[order_day]
            out.setdefault(norm(bracket[1]), set()).add(norm(bracket[2]))
            continue
        parts = name.split(".")
        if len(parts) < 2:
            continue
        for i in range(len(parts) - 1):
            out.setdefault(norm(".".join(parts[i:-1])), set()).add(norm(parts[-1]))
    return out


_KEY_NAME = re.compile(r"^(?:idx|ix|pk|fk|uq|uk|ak|ck|df|unique|index|key)_", re.I)


def _wrong_column(name: str, columns: dict[str, set[str]]) -> bool:
    """``table.column`` or ``Table[Column]`` where the table is indexed with its columns and lacks this one. Index and
    constraint names on a table (``pets.idx_pets_owner_id``, ``pk_orders``) are not columns and are not judged here."""
    bracket = re.fullmatch(r"'?([^'\[\]]+)'?\[([^\]]+)\]", name)
    if bracket:
        table, column = norm(bracket[1]), norm(bracket[2])
    elif "." in name and not re.search(r"[/\[\] ]", name) and not re.fullmatch(r"[a-z]+[A-Z]\w*", name.rsplit(".", 1)[1]):
        # (lowerCamel after the dot is a Java member such as Order.getTotal, not a column of a table "order")
        table, column = norm(name.rsplit(".", 1)[0]), norm(name.rsplit(".", 1)[1])
    else:
        return False
    return table in columns and column not in columns[table] and not _KEY_NAME.match(column)


def _contains(haystack: str, needle: str) -> bool:
    return bool(re.search(r"(?<![\w$])" + re.escape(needle) + r"(?![\w$])", haystack))


def _parts(name: str) -> list[str]:
    parts = [p for p in _PART_SPLIT.split(name) if p]
    return [p for p in parts if len(p) >= 2 and norm(p) not in _WORDS and norm(p) not in _EXTENSIONS
            and not re.fullmatch(r"[\d\s]+", p)]


_RENAME = re.compile(r"\brenam\w*\s+[`'\"]?[A-Za-z_][\w.]*[`'\"]?\s+(?:to|as|into)\s+[`'\"]?([A-Za-z_][A-Za-z0-9_]*)",
                     re.I)


def _created_names(question: str) -> set[str]:
    """The names a rename in the question would create, in any case style: the new name and the Java accessors a
    renamed field gets ("rename owners.telephone to phone_number" -> phoneNumber, getPhoneNumber, setPhoneNumber)."""
    out: set[str] = set()
    for new in _RENAME.findall(question or ""):
        s = _squash(new)
        out |= {s, "get" + s, "set" + s, "is" + s}
    return out


def unknown_names(answer: str, question: str, evidence: list[str], graph, sources: set[str] | None,
                  index: set[str] | None = None, extra: set[str] | list[str] = (),
                  columns: dict[str, set[str]] | None = None) -> list[str]:
    """The names in the answer that neither the graph (in scope) nor the question nor any excerpt shown contains.

    A compound name (``Owner.getAddress``, ``Pet Types[name]``, ``templates/owners/list.html``) is also known when every
    part of it is; so a real class with a made-up method is reported, a real table with a real column is not. A column
    written with its table must be one of that table's columns when the graph lists them (``owners.email`` is reported
    although "email" occurs elsewhere), unless the question or an excerpt has that exact pair."""
    known = name_index(graph, sources, extra) if index is None else index
    columns = column_index(graph, sources) if columns is None else columns
    text = norm(question + "\n" + "\n".join(evidence or []))
    # A name the person wrote counts in any case style: "rename owners.telephone to phone_number" makes the Java
    # field phoneNumber a known (new) name too.
    asked = {_squash(w) for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", question or "") if len(w) >= 4}
    created = _created_names(question)
    found: list[str] = []
    for name, _ in candidates(answer):
        if name in found:
            continue

        def seen(piece: str) -> bool:
            n = norm(piece)
            return n in known or _contains(text, n) or _squash(piece) in asked or _squash(piece) in created

        if seen(name):
            continue
        # The renamed column written with its table (``fact_sales.refunded_cents``) is the column the question
        # creates, so the table not listing it yet is expected.
        table, dot, column = name.rpartition(".")
        if dot and _squash(column) in created and seen(table):
            continue
        # A column written with a short SQL alias (``f.refunded_cents``, ``s.order_id``) is known when its column is:
        # the alias is the query's own name for a table, not a name of the estate.
        aliased = re.fullmatch(r"([a-z]{1,3})\.([A-Za-z_][A-Za-z0-9_]*)", name)
        if aliased and seen(aliased[2]):
            continue
        if _wrong_column(name, columns):
            found.append(name)
            continue
        parts = _parts(name)
        # T-SQL quotes names in brackets too: `[Total Excluding Tax]` is known when the column is.
        compound = bool(parts) and bool(re.search(r"[./\[\]>]", name)) and (len(parts) > 1 or "[" in name)
        if compound and all(seen(p) for p in parts):
            continue
        found.append(name)
    return found


def problem(names: list[str]) -> str:
    """The finding the checks report (and ``confirmed.keep_confirmed`` reads back) for these names."""
    return (f"{PROBLEM}: " + ", ".join(f"`{n}`" for n in names)
            + ". Use only names the evidence shows, or remove the claims about them.")


def names_in_problems(problems: list[str]) -> list[str]:
    """The names a ``problem`` finding listed."""
    out: list[str] = []
    for p in problems:
        if p.startswith(PROBLEM):
            out += re.findall(r"`([^`]+)`", p.split(". Use only", 1)[0])
    return out
