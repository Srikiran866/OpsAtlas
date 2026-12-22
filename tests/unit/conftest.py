"""Shared fixtures for unit tests of src/opsatlas."""

from __future__ import annotations

from pathlib import Path

import pytest

from opsatlas.config import ChunkingConfig, load_chunking_config
from opsatlas.ingest.acl import AccessRules, load_rules

REPO = Path(__file__).resolve().parents[2]
CORPUS = REPO / "data" / "docs" / "corpus"
PLANTED = REPO / "data" / "common" / "injected_docs"
ROLES = REPO / "data" / "common" / "roles.yaml"
THRESHOLDS = REPO / "config" / "thresholds.yaml"


@pytest.fixture(scope="session")
def rules() -> AccessRules:
    return load_rules(ROLES)


@pytest.fixture(scope="session")
def repo_cfg() -> ChunkingConfig:
    return load_chunking_config(THRESHOLDS)
