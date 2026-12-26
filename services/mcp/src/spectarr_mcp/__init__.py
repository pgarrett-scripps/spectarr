"""Spectarr MCP server package."""

__version__ = "0.6.2"

from .api import SpectarrApiClient
from .server import SpectarrMcpServer

__all__ = ["SpectarrApiClient", "SpectarrMcpServer", "__version__"]
