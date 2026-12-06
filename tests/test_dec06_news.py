"""2026-12-06 兩大報＋美股重點查核：費半大跌後台股統計、個股筆記檔、手動事件。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine  # noqa: E402
import macro  # noqa: E402


def _資料(最後幅=-6.0):
    日 = pd.bdate_range("2010-01-01", periods=800)
    rng = np.random.default_rng(1)
    s = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, len(日))), index=日)
    s.iloc[-1] = s.iloc[-2] * (1 + 最後幅 / 100)
    K = pd.DataFrame({"date": 日, "close": 10000 * np.cumprod(1 + rng.normal(0, 0.01, len(日)))})
    return pd.DataFrame({"^SOX": s}), K


def test_沒大跌不觸發():
    長, K = _資料(-1.0)
    assert macro.費半大跌統計(長, K) is None


def test_大跌有統計且隔天偏弱():
    長, K = _資料(-6.0)
    for i in (100, 300, 500):
        d = 長.index[i]
        長.iloc[i:, 0] *= 0.94
        K.loc[K["date"] > d, "close"] *= 0.98
    r = macro.費半大跌統計(長, K)
    assert r and r["單日%"] <= -5
    列 = r["表"].set_index("條件").loc["費半單日 ≤ -5%"]
    assert 列["次數"] >= 3 and 列["台股1日平均%"] < -1
    assert "60日內加權再跌5%以上%" in r["表"].columns


def test_個股筆記檔():
    t = engine.讀取個股筆記()
    assert list(t.columns) == ["code", "日期", "來源", "重點", "驗證點"] and len(t) >= 20
    assert (t["重點"].str.len() > 0).all()
    一 = engine.讀取個股筆記("3189")
    assert len(一) >= 1 and set(一["code"]) == {"3189"}


def test_手動事件與查核紀錄可讀():
    e = pd.read_csv(engine.資料夾 / "manual_events.csv")
    assert {"date", "事件", "相關", "依據"} <= set(e.columns)
    assert pd.to_datetime(e["date"]).notna().all()
    c = pd.read_csv(engine.資料夾 / "claims.csv")
    assert (c["來源"] == "美股重點 2026-12-04").sum() >= 4
