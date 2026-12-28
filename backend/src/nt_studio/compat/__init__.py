"""Anti-corruption compatibility layer for NautilusTrader v2."""

from nt_studio.compat.capabilities import (
    UpstreamCapabilities,
    probe_upstream_capabilities,
)
from nt_studio.compat.nautilus import NAUTILUS_VERSION

__all__ = [
    "NAUTILUS_VERSION",
    "UpstreamCapabilities",
    "probe_upstream_capabilities",
]
