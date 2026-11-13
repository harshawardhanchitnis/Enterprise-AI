"""Connector registry: file extension -> connector. Adding a source type means adding one connector here."""

from __future__ import annotations

from eai.connectors.base import Connector, FileContext
from eai.connectors.docs import DocsConnector
from eai.connectors.java import JavaConnector
from eai.connectors.openapi import OpenApiConnector
from eai.connectors.powerbi_model import PbixConnector, TmdlConnector
from eai.connectors.powerbi_report import ReportConnector
from eai.connectors.sql import SqlConnector
from eai.connectors.ssis import SsisConnector
from eai.connectors.thymeleaf import ThymeleafConnector

CONNECTORS: list[Connector] = [
    JavaConnector(), SqlConnector(), DocsConnector(), TmdlConnector(), ReportConnector(), PbixConnector(),
    SsisConnector(), OpenApiConnector(), ThymeleafConnector(),
]


def connector_for(path: str) -> Connector | None:
    lower = path.lower()
    for c in CONNECTORS:
        if lower.endswith(c.extensions):
            return c
    return None


__all__ = ["CONNECTORS", "Connector", "FileContext", "connector_for"]
