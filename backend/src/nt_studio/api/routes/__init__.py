"""FastAPI route package aggregating all /api/v1 routers."""

from __future__ import annotations

from fastapi import APIRouter

from nt_studio.api.routes import backtest, ledger, market, ops, risk, strategies, system


def build_api_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    router.include_router(system.router)
    router.include_router(market.router)
    router.include_router(strategies.router)
    router.include_router(backtest.router)
    router.include_router(risk.router)
    router.include_router(ledger.router)
    router.include_router(ops.router)
    return router


__all__ = ["build_api_router"]
