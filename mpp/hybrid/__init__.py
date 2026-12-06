"""Hybrid always-on layer: Cloudflare Worker (edge) + Windows engine (heavy).

The package is intentionally import-light: nothing here opens a socket or a
database connection at import time, and importing it in an environment without
``[cloud] enabled = true`` changes nothing.
"""

from .client import CloudClient, CloudClientError
from .service import HybridService

__all__ = ["CloudClient", "CloudClientError", "HybridService"]
