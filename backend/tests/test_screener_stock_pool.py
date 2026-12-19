"""策略选股股票池: 参数透传、空池、以及不得污染全市场缓存。"""
from __future__ import annotations

import types
from datetime import date

from app.api import screener as screener_api
from app.services.screener import ScreenerResult


class _CapturingScreenerService:
    def __init__(self, repo, asset_type="stock"):
        self.repo = repo
        self.asset_type = asset_type

    def latest_date(self):
        return date(2026, 7, 15)

    def build_strategy_context(self, engine, as_of, strategy_ids, **_kwargs):
        return types.SimpleNamespace(as_of=as_of)


class _CapturingStrategyEngine:
    def __init__(self):
        self.calls: list[dict] = []

    def has(self, strategy_id):
        return strategy_id == "pool_strategy"

    def get(self, strategy_id):
        if not self.has(strategy_id):
            raise ValueError(f"unknown strategy: {strategy_id}")
        return types.SimpleNamespace(meta={"id": strategy_id})

    def run(self, strategy_id, context, *, pool=None, params=None, overrides=None):
        self.calls.append({"kind": "run", "pool": pool})
        universe = ["000001.SZ", "300001.SZ", "688001.SH"] if pool is None else pool
        rows = [{"symbol": symbol} for symbol in universe]
        return ScreenerResult(as_of=context.as_of, strategy=strategy_id, rows=rows, total=len(rows))

    def run_all(self, context, *, params_map=None, overrides_map=None, strategy_ids=None, parallel=True, pool=None):
        self.calls.append({"kind": "run_all", "pool": pool, "strategy_ids": strategy_ids})
        return {
            sid: ScreenerResult(as_of=context.as_of, strategy=sid, total=0)
            for sid in strategy_ids or []
        }


def _request(tmp_path, engine):
    repo = types.SimpleNamespace(store=types.SimpleNamespace(data_dir=tmp_path))
    state = types.SimpleNamespace(repo=repo, strategy_engine=engine)
    return types.SimpleNamespace(app=types.SimpleNamespace(state=state))


def _install(monkeypatch):
    monkeypatch.setattr(screener_api, "ScreenerService", _CapturingScreenerService)
    monkeypatch.setattr(screener_api, "_load_ext_value_maps", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(screener_api.strategy_config, "load_override", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(screener_api.strategy_config, "list_overrides", lambda *_args: {})


def test_run_preset_passes_pool_and_skips_full_market_cache(monkeypatch, tmp_path):
    engine = _CapturingStrategyEngine()
    _install(monkeypatch)
    cached = []
    monkeypatch.setattr(screener_api, "_update_cache_strategy", lambda *_args, **_kwargs: cached.append(True))

    payload = screener_api.run_preset(
        screener_api.PresetRequest(
            strategy_id="pool_strategy",
            as_of=date(2026, 7, 15),
            pool=["300001.SZ", "688001.SH"],
        ),
        _request(tmp_path, engine),
    )

    assert engine.calls[0]["pool"] == ["300001.SZ", "688001.SH"]
    assert payload["total"] == 2
    assert {row["symbol"] for row in payload["rows"]} == {"300001.SZ", "688001.SH"}
    assert cached == []


def test_run_preset_without_pool_keeps_full_market_and_writes_cache(monkeypatch, tmp_path):
    engine = _CapturingStrategyEngine()
    _install(monkeypatch)
    cached = []
    monkeypatch.setattr(screener_api, "_update_cache_strategy", lambda *_args, **_kwargs: cached.append(True))

    payload = screener_api.run_preset(
        screener_api.PresetRequest(strategy_id="pool_strategy", as_of=date(2026, 7, 15)),
        _request(tmp_path, engine),
    )

    assert engine.calls[0]["pool"] is None
    assert payload["total"] == 3
    assert cached == [True]


def test_run_preset_empty_pool_returns_no_rows(monkeypatch, tmp_path):
    engine = _CapturingStrategyEngine()
    _install(monkeypatch)
    monkeypatch.setattr(screener_api, "_update_cache_strategy", lambda *_args, **_kwargs: None)

    payload = screener_api.run_preset(
        screener_api.PresetRequest(
            strategy_id="pool_strategy",
            as_of=date(2026, 7, 15),
            pool=[],
        ),
        _request(tmp_path, engine),
    )

    assert engine.calls[0]["pool"] == []
    assert payload["total"] == 0
    assert payload["rows"] == []


def test_run_all_passes_pool_and_does_not_write_cache(monkeypatch, tmp_path):
    engine = _CapturingStrategyEngine()
    _install(monkeypatch)
    written = []
    monkeypatch.setattr(screener_api.strategy_cache, "write_cache", lambda *args, **kwargs: written.append(args))
    monkeypatch.setattr(screener_api.settings, "strategy_run_all_first_return_s", 0)

    payload = screener_api.run_all(
        _request(tmp_path, engine),
        body={
            "as_of": "2026-07-15",
            "strategy_ids": ["pool_strategy"],
            "pool": ["300001.SZ"],
        },
    )

    assert engine.calls[0]["pool"] == ["300001.SZ"]
    assert payload["results"]["pool_strategy"]["total"] == 0
    assert written == []
