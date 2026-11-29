"""2026-11-29 美股重點查核：費半大漲後台股統計、ADR 溢價位階。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import macro  # noqa: E402


def _資料(最後幅=5.0):
    日 = pd.bdate_range("2010-01-01", periods=800)
    rng = np.random.default_rng(0)
    s = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, len(日))), index=日)
    s.iloc[-1] = s.iloc[-2] * (1 + 最後幅 / 100)
    長 = pd.DataFrame({"^SOX": s})
    K = pd.DataFrame({"date": 日, "close": 10000 * np.cumprod(1 + rng.normal(0, 0.01, len(日)))})
    return 長, K


def test_沒大漲不觸發():
    長, K = _資料(0.5)
    assert macro.費半大漲統計(長, K, 單週門檻=50) is None


def test_單日大漲有統計():
    長, K = _資料(6.0)
    # 歷史放幾天大漲，隔天台股 +2%
    for i in (100, 300, 500):
        d = 長.index[i]
        長.iloc[i:, 0] *= 1.06
        K.loc[K["date"] > d, "close"] *= 1.02
    r = macro.費半大漲統計(長, K, 單週門檻=50)
    assert r and r["單日觸發"] and not r["單週觸發"]
    列 = r["表"].set_index("條件").loc["費半單日 ≥ +4.5%"]
    assert 列["次數"] >= 3 and 列["台股1日平均%"] > 1


def test_ADR溢價位階():
    日 = pd.bdate_range("2025-01-01", periods=100)
    美 = pd.DataFrame({"台積電 ADR": np.r_[np.full(99, 240.0), 210.0]}, index=日)
    匯 = pd.DataFrame({"date": 日, "usdtwd": 32.0})
    台 = pd.Series(1300.0, index=日)
    r = macro.ADR溢價位階(美, 匯, 台)
    assert round(r["中位數"], 1) == round((240 * 32 / 5 / 1300 - 1) * 100, 1)
    assert r["最新"] < r["中位數"] and r["百分位"] == 1.0
