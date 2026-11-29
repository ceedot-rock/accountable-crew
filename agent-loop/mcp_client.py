#!/usr/bin/env python3
"""mcp_client.py — minimal local stand-in for the live Rider MCP client.

The crew's live path talks to the Agent-Rider rail over MCP
(verified live 2026-10-22, 66 tools). That client is not vendored in
this repo, so this module provides the same constructor surface and
fails loudly on first use — never silently faking a rail call.

Tests inject FakeTools and never construct this class; the import
only needs to resolve for annotations and the RiderTools default.
"""
from __future__ import annotations


class MCPClient:
    """Placeholder: raises on use until the live client is vendored."""

    def __init__(self, *args, **kwargs):
        self._args = args
        self._kwargs = kwargs

    def initialize(self):
        raise RuntimeError(
            "live Rider MCP client not vendored in this checkout; "
            "pass an explicit tools object (see tests/test_agent_loop.py "
            "FakeTools) or vendor the live client")

    def call_tool(self, name: str, arguments: dict):
        raise RuntimeError(
            f"live Rider MCP client not vendored; cannot call {name!r}")
