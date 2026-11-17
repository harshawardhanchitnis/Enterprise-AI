"""Connector registry: file extension -> connector. Adding a source type means adding one connector here."""

from __future__ import annotations

from eai.connectors.base import Connector, FileContext
from eai.connectors.data_dictionary import DataDictionaryConnector, ValidationArtifactConnector
from eai.connectors.docs import DocsConnector
from eai.connectors.java import JavaConnector
from eai.connectors.openapi import OpenApiConnector
from eai.connectors.operations import OperationsConnector
from eai.connectors.powerbi_model import PbixConnector, TmdlConnector
from eai.connectors.powerbi_report import ReportConnector
from eai.connectors.powerbi_workspace import WorkspaceConnector
from eai.connectors.powershell import PowerShellConnector
from eai.connectors.python_code import PythonConnector
from eai.connectors.snapshots import SnapshotConnector
from eai.connectors.sql import SqlConnector
from eai.connectors.sql_agent import SqlAgentConnector
from eai.connectors.ssis import SsisConnector
from eai.connectors.thymeleaf import ThymeleafConnector

CONNECTORS: list[Connector] = [
    JavaConnector(), SqlAgentConnector(), SqlConnector(), DocsConnector(), TmdlConnector(), ReportConnector(),
    PbixConnector(), SsisConnector(), OpenApiConnector(), ThymeleafConnector(), PythonConnector(),
    WorkspaceConnector(), OperationsConnector(), PowerShellConnector(), SnapshotConnector(),
    DataDictionaryConnector(), ValidationArtifactConnector(),
]


def connector_for(path: str) -> Connector | None:
    lower = path.lower()
    if lower.endswith(".sql") and "sqlagent/jobs/" in lower.replace("\\", "/"):
        return next(c for c in CONNECTORS if c.name == "sql-agent")
    for c in CONNECTORS:
        if lower.endswith(c.extensions):
            return c
    return None


__all__ = ["CONNECTORS", "Connector", "FileContext", "connector_for"]
