"""
매크로 브리핑 · 성적표 출력 · 스윕의 회귀 테스트.

대부분 에러 없이 **틀린 문장**이 나오던 자리다.
"""
import importlib.util
from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core import config, infer_cache, macro_brief, validation
from core import macro_desk as M

ROOT = Path(__file__).resolve().parent.parent


def _script(name):
    spec = importlib.util.spec_from_file_location(f"cli_{name}", ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _brief(topic, **closes):
    """심볼별 종가(마지막 날 2026-08-28)로 한 주제의 브리핑을 만든다."""
    assets = {}
    for sym, values in closes.items():
        idx = pd.bdate_range(end="2026-08-28", periods=len(values))
        assets[sym] = M.snapshot(sym, pd.Series(values, index=idx, dtype=float))
    briefs = macro_brief.build({"assets": assets, "cross": []})["briefs"]
    return next(b for b in briefs if b["topic"] == topic)


# ------------------------------------------------------------------ 브리핑 문장
def test_코스피_고점의_달은_데이터에서_읽는다():
    up_down = list(np.linspace(3000, 5000, 240)) + list(np.linspace(4950, 3900, 60))
    text = _brief("stocks", **{"^KS11": up_down})["comment"]
    assert "6월 고점 대비" in text                    # 2026-06-05
    text = _brief("stocks", **{"^KS11": up_down[:-20] + [3900.0] * 45})["comment"]
    assert "5월 고점 대비" in text and "6월 고점" not in text


def test_지수가_상단이_아니면_상단이라고_하지_않는다():
    falling = np.linspace(500, 300, 300)
    why = _brief("stocks", SPY=falling, QQQ=falling)["actions"][-1]["why"]
    assert "52주 상단" not in why and "분할 매수" in why
    rising = np.linspace(300, 500, 300)
    assert "52주 상단" in _brief("stocks", SPY=rising, QQQ=rising)["actions"][-1]["why"]


def test_추세가_없는_지수는_점수를_깎지_않는다():
    assert _brief("stocks", SPY=[500.0] * 300)["outlook"]["score"] == 0


def test_비트코인이_빠지는_중이면_반등했다고_하지_않는다():
    assert "반등" not in _brief("crypto", **{"BTC-USD": np.linspace(120e3, 60e3, 400)})["comment"]
    v_shape = list(np.linspace(120e3, 50e3, 340)) + list(np.linspace(50e3, 70e3, 60))
    assert "반등했지만" in _brief("crypto", **{"BTC-USD": v_shape})["comment"]


def test_유가가_계속_오르면_눌리는_중이라고_하지_않는다():
    assert "눌리는" not in _brief("energy", **{"CL=F": np.linspace(50, 120, 300)})["comment"]


# ------------------------------------------------------------------ 성적표 출력
def test_계산하지_못한_지표가_있어도_성적표는_나온다():
    # 전부 하락 + 확신도가 모두 같음 → Brier 스킬·순위상관을 계산할 수 없다(None)
    rows = [{"asof": f"2026-01-{1 + i % 25:02d}", "ticker": f"T{i % 5}", "confidence": 0.5,
             "pred_pct": 1.0, "actual_pct": -1.0, "hit": False, "dispersion": 0.01,
             "up_path_ratio": 0.5, "realized_vol_pct": 20.0, "p05": None, "p95": None}
            for i in range(60)]
    g = validation.grade(rows, min_samples=10)
    text = _script("validate").render(g)
    assert "스킬 —" in text and "늘 하락" in text and "100.0%" in text


# ------------------------------------------------------------------ 스윕
def _sweep(monkeypatch, tmp_path, scorer="kronos"):
    bt = _script("backtest")
    seen = []
    monkeypatch.setattr(infer_cache, "DEFAULT_PATH", tmp_path / "cache.jsonl")

    def fake_run(bars, scorer=None, **k):
        seen.append((config.TEMPERATURE, scorer))
        raise RuntimeError("여기까지만 본다")
    monkeypatch.setattr(bt.backtest, "run", fake_run)
    caches = []
    real = infer_cache.InferenceCache
    monkeypatch.setattr(infer_cache, "InferenceCache",
                        lambda *a, **k: caches.append(real(*a, **k)) or caches[-1])
    bt.run_sweep(Namespace(sweep="TEMPERATURE=0.5,1.5", no_cache=False, scorer=scorer, seed=3,
                           start=None, end=None, step=5, equity=1000.0, json=None), {})
    return seen, caches


def test_추론_설정을_스윕하면_값마다_다른_캐시_지문을_쓴다(monkeypatch, tmp_path):
    """지문이 첫 값에 굳으면 온도를 바꿔도 같은 견해가 나와 '차이 없음'으로 보인다."""
    seen, caches = _sweep(monkeypatch, tmp_path)
    assert [t for t, _ in seen] == [0.5, 1.5]
    assert len({c.fp for c in caches}) == 2


def test_스윕도_대조군을_쓰고_가짜_견해를_캐시에_넣지_않는다(monkeypatch, tmp_path):
    seen, caches = _sweep(monkeypatch, tmp_path, scorer="random")
    assert len(seen) == 2 and not any(c.enabled for c in caches)
