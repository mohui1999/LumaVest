"""MCP 接入：manifest 解析 / stdio+远程客户端 / 安装与运行管理。"""

from lumavest.extensions.mcp.client import (
    CLIENT_INFO,
    HTTP_PROTOCOL_VERSION,
    PROTOCOL_VERSION,
    MCPError,
    MCPSession,
)
from lumavest.extensions.mcp.manifest import (
    CAPABILITIES,
    CAPABILITY_LABELS,
    PERMISSION_MAP,
    SENSITIVE_PERMISSIONS,
    TRANSPORTS,
    MCPManifest,
    MCPManifestError,
    env_values,
    header_values,
    save_mcp_credentials,
)
from lumavest.extensions.mcp.manager import FAILURE_THRESHOLD, MCPManager, resolve_manifest

__all__ = [
    "CAPABILITIES",
    "CAPABILITY_LABELS",
    "CLIENT_INFO",
    "FAILURE_THRESHOLD",
    "HTTP_PROTOCOL_VERSION",
    "MCPError",
    "MCPManifest",
    "MCPManifestError",
    "MCPManager",
    "MCPSession",
    "PERMISSION_MAP",
    "PROTOCOL_VERSION",
    "SENSITIVE_PERMISSIONS",
    "TRANSPORTS",
    "env_values",
    "header_values",
    "resolve_manifest",
    "save_mcp_credentials",
]
