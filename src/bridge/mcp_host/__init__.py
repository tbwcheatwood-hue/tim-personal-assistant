"""External MCP Client Hub package (stdio & Streamable HTTP, 2026-07-28 Tasks & Elicitation)."""

from bridge.mcp_host.manager import McpHubManager
from bridge.mcp_host.models import (
    McpDiscoveredTool,
    McpElicitationRequest,
    McpServerConfig,
    McpServerStatus,
    McpTaskRecord,
    McpToolPolicy,
)

__all__ = [
    "McpDiscoveredTool",
    "McpElicitationRequest",
    "McpHubManager",
    "McpServerConfig",
    "McpServerStatus",
    "McpTaskRecord",
    "McpToolPolicy",
]
