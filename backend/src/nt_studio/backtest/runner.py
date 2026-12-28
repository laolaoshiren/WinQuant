"""Subprocess-isolated BacktestEngine runner and stress-test orchestrator.

Spawns ``python -m nt_studio.backtest.worker`` in a dedicated OS process per run so:
- NautilusTrader's 1-node/process discipline is strictly respected.
- Heavy backtest CPU/memory work never blocks FastAPI or live trading event loops.
- Every run gets a clean Rust heap that is reclaimed immediately when the child exits.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

from nt_studio.backtest.models import (
    BacktestReport,
    BacktestRequest,
    StressComparison,
)


class BacktestRunner:
    """Orchestrates isolated subprocess backtests and 2x friction stress tests."""

    def __init__(
        self,
        *,
        python_executable: str | None = None,
        cwd: str | Path | None = None,
    ) -> None:
        self._python = python_executable or sys.executable
        self._cwd = str(cwd) if cwd is not None else None

    def _build_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.setdefault("PYTHONUTF8", "1")
        return env

    def _build_stress_request(
        self,
        baseline: BacktestRequest,
        *,
        fee_multiplier: Decimal,
        slippage_multiplier: Decimal,
    ) -> BacktestRequest:
        return baseline.model_copy(
            update={
                "run_id": f"{baseline.run_id}-stress",
                "spot_maker_fee_bps": baseline.spot_maker_fee_bps * fee_multiplier,
                "spot_taker_fee_bps": baseline.spot_taker_fee_bps * fee_multiplier,
                "futures_maker_fee_bps": baseline.futures_maker_fee_bps * fee_multiplier,
                "futures_taker_fee_bps": baseline.futures_taker_fee_bps * fee_multiplier,
                "slippage_bps": baseline.slippage_bps * slippage_multiplier,
                "run_stress_test": False,
            }
        )

    @staticmethod
    def _assemble_stress_comparison(
        baseline: BacktestReport,
        stress: BacktestReport,
        *,
        fee_multiplier: Decimal,
        slippage_multiplier: Decimal,
    ) -> StressComparison:
        b = baseline.metrics
        s = stress.metrics
        return StressComparison(
            baseline_return_pct=b.total_return_pct,
            stress_return_pct=s.total_return_pct,
            return_delta_pct=round(s.total_return_pct - b.total_return_pct, 4),
            baseline_sharpe=b.sharpe_ratio,
            stress_sharpe=s.sharpe_ratio,
            baseline_max_drawdown_pct=b.max_drawdown_pct,
            stress_max_drawdown_pct=s.max_drawdown_pct,
            baseline_fees_usdt=round(b.total_fees_usdt + b.estimated_slippage_usdt, 4),
            stress_fees_usdt=round(s.total_fees_usdt + s.estimated_slippage_usdt, 4),
            fee_multiplier=float(fee_multiplier),
            slippage_multiplier=float(slippage_multiplier),
            passed_stress=(stress.status == "COMPLETED" and s.total_return_pct >= -15.0),
        )

    def run(self, request: BacktestRequest) -> BacktestReport:
        """Run a backtest synchronously inside a dedicated child Python OS process."""
        if request.run_stress_test:
            return self.run_with_stress_test(request)
        return self._run_single_subprocess(request)

    def _run_single_subprocess(self, request: BacktestRequest) -> BacktestReport:
        with tempfile.TemporaryDirectory(prefix="nt_studio_bt_") as tmpdir:
            tmp_path = Path(tmpdir)
            req_file = tmp_path / "request.json"
            out_file = tmp_path / "report.json"
            req_file.write_text(request.model_dump_json(), encoding="utf-8")

            cmd = [
                self._python,
                "-m",
                "nt_studio.backtest.worker",
                "--request-file",
                str(req_file),
                "--output-file",
                str(out_file),
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=self._cwd,
                    env=self._build_env(),
                    capture_output=True,
                    text=True,
                    timeout=request.timeout_secs,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return BacktestReport(
                    run_id=request.run_id,
                    strategy_id=request.strategy_id,
                    symbol=request.symbol,
                    interval=request.interval,
                    status="FAILED",
                    error=f"Backtest worker timed out after {request.timeout_secs}s",
                )

            if out_file.exists():
                return BacktestReport.model_validate_json(out_file.read_text(encoding="utf-8"))

            stderr_tail = (proc.stderr or proc.stdout or "").strip()[-1500:]
            return BacktestReport(
                run_id=request.run_id,
                strategy_id=request.strategy_id,
                symbol=request.symbol,
                interval=request.interval,
                status="FAILED",
                error=f"Worker exited with code {proc.returncode}: {stderr_tail}",
            )

    def run_with_stress_test(
        self,
        request: BacktestRequest,
        *,
        fee_multiplier: Decimal = Decimal("2.0"),
        slippage_multiplier: Decimal = Decimal("2.0"),
    ) -> BacktestReport:
        """Run baseline + stressed (2x fee & slippage) scenarios in isolated subprocesses."""
        base_req = request.model_copy(update={"run_stress_test": False})
        baseline = self._run_single_subprocess(base_req)
        if baseline.status != "COMPLETED":
            return baseline

        stress_req = self._build_stress_request(
            base_req,
            fee_multiplier=fee_multiplier,
            slippage_multiplier=slippage_multiplier,
        )
        stress = self._run_single_subprocess(stress_req)
        if stress.status == "COMPLETED":
            baseline.stress_test = self._assemble_stress_comparison(
                baseline,
                stress,
                fee_multiplier=fee_multiplier,
                slippage_multiplier=slippage_multiplier,
            )
        return baseline

    async def run_async(self, request: BacktestRequest) -> BacktestReport:
        """Run an isolated subprocess backtest without blocking the asyncio event loop."""
        if request.run_stress_test:
            return await self.run_with_stress_test_async(request)
        return await self._run_single_subprocess_async(request)

    async def _run_single_subprocess_async(self, request: BacktestRequest) -> BacktestReport:
        with tempfile.TemporaryDirectory(prefix="nt_studio_bt_") as tmpdir:
            tmp_path = Path(tmpdir)
            req_file = tmp_path / "request.json"
            out_file = tmp_path / "report.json"
            req_file.write_text(request.model_dump_json(), encoding="utf-8")

            proc = await asyncio.create_subprocess_exec(
                self._python,
                "-m",
                "nt_studio.backtest.worker",
                "--request-file",
                str(req_file),
                "--output-file",
                str(out_file),
                cwd=self._cwd,
                env=self._build_env(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=request.timeout_secs,
                )
            except TimeoutError:
                proc.kill()
                await proc.communicate()
                return BacktestReport(
                    run_id=request.run_id,
                    strategy_id=request.strategy_id,
                    symbol=request.symbol,
                    interval=request.interval,
                    status="FAILED",
                    error=f"Backtest worker timed out after {request.timeout_secs}s",
                )

            if out_file.exists():
                return BacktestReport.model_validate_json(out_file.read_text(encoding="utf-8"))

            stderr_text = (stderr_b or stdout_b or b"").decode("utf-8", errors="replace").strip()
            return BacktestReport(
                run_id=request.run_id,
                strategy_id=request.strategy_id,
                symbol=request.symbol,
                interval=request.interval,
                status="FAILED",
                error=f"Worker exited with code {proc.returncode}: {stderr_text[-1500:]}",
            )

    async def run_with_stress_test_async(
        self,
        request: BacktestRequest,
        *,
        fee_multiplier: Decimal = Decimal("2.0"),
        slippage_multiplier: Decimal = Decimal("2.0"),
    ) -> BacktestReport:
        """Run baseline and 2x friction stress test concurrently in two isolated OS processes."""
        base_req = request.model_copy(update={"run_stress_test": False})
        stress_req = self._build_stress_request(
            base_req,
            fee_multiplier=fee_multiplier,
            slippage_multiplier=slippage_multiplier,
        )
        baseline, stress = await asyncio.gather(
            self._run_single_subprocess_async(base_req),
            self._run_single_subprocess_async(stress_req),
        )
        if baseline.status == "COMPLETED" and stress.status == "COMPLETED":
            baseline.stress_test = self._assemble_stress_comparison(
                baseline,
                stress,
                fee_multiplier=fee_multiplier,
                slippage_multiplier=slippage_multiplier,
            )
        return baseline
