"""Thymeleaf templates connector (Spring MVC views): which entity properties each page shows or binds.

A template names properties three ways: ``${owner.lastName}`` (a variable's property), ``*{lastName}`` and
``th:field="*{lastName}"`` (a property of the page's ``th:object``), and fragment arguments such as
``~{fragments/inputField :: input (#{lastName}, 'lastName', 'text')}`` (a property name the fragment binds).
Each becomes an edge template --uses--> field, resolved by the graph build like any other reference.

A variable's class comes from Spring's naming convention (``owner`` holds an ``Owner``; ``th:each="pet :
..."`` iterates ``Pet`` objects), so the edges are ``possible``. A template's ID is its classpath path
(``templates/owners/ownerDetails.html``), which is how Spring resolves views.
"""

from __future__ import annotations

import re

from eai.connectors.base import FileContext, classpath_path, node_id, passage_id
from eai.models import ConnectorResult, Edge, Node, Passage

_IS_TEMPLATE = re.compile(r"\bth:[a-z]+\s*=|xmlns:th\s*=")
_TH_OBJECT = re.compile(r'th:object\s*=\s*"\$\{\s*(\w+)\s*\}"')
_TH_EACH = re.compile(r'th:each\s*=\s*"\s*(\w+)\s*(?:,\s*\w+\s*)?:\s*\$\{')
_VARIABLE = re.compile(r"\$\{([^}]*)\}")
_SELECTION = re.compile(r"\*\{([^}]*)\}")
_FRAGMENT = re.compile(r"~\{[^}]*::\s*\w+\s*\(([^)]*)\)\s*\}")
_PROP = re.compile(r"(?<![\w.#])([a-z]\w*)\??\.([A-Za-z_]\w*)")
_NAME = re.compile(r"(?<![\w.#'])([A-Za-z_]\w*)(?!\s*\()")
_QUOTED_NAME = re.compile(r"'([a-z][A-Za-z0-9_]*)'")
_QUOTED = re.compile(r"'[^']*'")
_KEYWORDS = {"and", "or", "not", "eq", "ne", "lt", "gt", "le", "ge", "true", "false", "null", "new", "div", "mod"}


def _class_of(var: str) -> str:
    return var[0].upper() + var[1:]


class ThymeleafConnector:
    name = "thymeleaf"
    extensions = (".html",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        result = ConnectorResult()
        text = ctx.text
        if not _IS_TEMPLATE.search(text):
            return result
        where = classpath_path(ctx.path) or f"{ctx.source}/{ctx.path}"
        tid = node_id("code", "template", where)
        lines = text.splitlines()
        pid = passage_id(ctx.source, ctx.commit, ctx.path, 1, max(len(lines), 1))
        objects = [(m.start(), m.group(1)) for m in _TH_OBJECT.finditer(text)]

        def page_object(offset: int) -> str | None:
            """The th:object in force at this offset: the nearest one before it."""
            before = [v for at, v in objects if at <= offset]
            return before[-1] if before else None

        refs: dict[tuple[str, str], None] = {}
        for m in _VARIABLE.finditer(text):
            for var, prop in _PROP.findall(_QUOTED.sub("", m.group(1))):
                refs[(_class_of(var), prop)] = None
        for m in _SELECTION.finditer(text):
            obj = page_object(m.start())
            if obj:
                for prop in _NAME.findall(_QUOTED.sub("", m.group(1))):
                    if prop not in _KEYWORDS:
                        refs[(_class_of(obj), prop)] = None
        for m in _FRAGMENT.finditer(text):  # input (#{label}, 'property', 'type'): quoted property names
            obj = page_object(m.start())
            if obj:
                for prop in _QUOTED_NAME.findall(m.group(1)):
                    refs[(_class_of(obj), prop)] = None
        for cls, prop in refs:
            result.edges.append(Edge(src=tid, dst=node_id("code", "field", f"{cls}.{prop}"), type="uses",
                                     evidence=pid, confidence="possible", props={"via": "template"}))

        loops = sorted({_class_of(v) for v in _TH_EACH.findall(text)})
        head = [f"THYMELEAF TEMPLATE {where}", f"File: {ctx.path}"]
        if objects:
            head.append("Form object: " + ", ".join(sorted({v for _, v in objects})))
        if loops:
            head.append("Lists: " + ", ".join(loops))
        if refs:
            head.append("Properties: " + ", ".join(f"{c}.{p}" for c, p in refs))
        result.passages.append(Passage(
            id=pid, source=ctx.source, path=ctx.path, layer="code", language="html", kind="template", symbol=where,
            start_line=1, end_line=max(len(lines), 1), commit=ctx.commit, commit_date=ctx.commit_date,
            text="\n".join(head) + "\n\n" + text, node_id=tid))
        result.nodes.append(Node(id=tid, kind="template", layer="code", name=where, source=ctx.source, path=ctx.path,
                                 passage_id=pid))
        return result
