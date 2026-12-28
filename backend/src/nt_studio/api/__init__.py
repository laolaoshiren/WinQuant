"""Nautilus Quant Studio FastAPI + WebSocket Control Plane."""

from __future__ import annotations

__all__ = ["create_app"]


def create_app(*args, **kwargs):
    from nt_studio.api.app import create_app as _create_app

    return _create_app(*args, **kwargs)
