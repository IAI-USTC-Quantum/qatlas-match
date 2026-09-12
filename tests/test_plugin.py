"""Version pinning + CLI plugin registration tests."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

import qatlas_match


def test_version_matches_version_file():
    version_file = Path(__file__).resolve().parents[1] / "VERSION"
    assert qatlas_match.__version__ == version_file.read_text(encoding="utf-8").strip()


def test_plugin_registers_match_command(monkeypatch):
    """The plugin factory must lazily import the qatlas client base and
    mount exactly one top-level command named ``match``."""
    base_mod = types.ModuleType("qatlas.client.plugins.base")

    class CommandSpec:
        def __init__(self, handler, summary, usage=None):
            self.handler = handler
            self.summary = summary
            self.usage = usage

    class QatlasPlugin:
        pass

    base_mod.CommandSpec = CommandSpec
    base_mod.QatlasPlugin = QatlasPlugin
    pkg = types.ModuleType("qatlas")
    client = types.ModuleType("qatlas.client")
    plugins = types.ModuleType("qatlas.client.plugins")
    plugins.base = base_mod
    sys.modules.setdefault("qatlas", pkg)
    sys.modules.setdefault("qatlas.client", client)
    sys.modules["qatlas.client.plugins"] = plugins
    sys.modules["qatlas.client.plugins.base"] = base_mod

    from qatlas_match.qatlas_plugin import plugin

    instance = plugin()
    assert instance.name == "match"
    assert instance.available()
    commands = instance.top_level_commands()
    assert list(commands) == ["match"]
    spec = commands["match"]
    assert "match" in spec.usage
    # v2 protocol handler: takes (ctx, argv).
    assert spec.handler.__code__.co_argcount >= 2
