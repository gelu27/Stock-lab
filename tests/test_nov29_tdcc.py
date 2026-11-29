"""2026-11-29：集保大戶增持榜（篩選口徑、兩層同步、總股數變動排除）、上榜後追蹤、產業鏈驗證點。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine  # noqa: E402
import lab1129b  # noqa: E402


def _資料():
    日 = pd.bdate_range("2026-11-02", "2026-11-27")
    列們 = []
    for i, d in enumerate(日):
        for c, n, v in [("1111", "甲", 1_000_000), ("2222", "乙", 1_000_000), ("3333", "丙-創", 1_000_000),
                        ("4444", "丁", 100_000), ("5555", "戊", 1_000_000)]:
            列們.append({"date": d, "code": c, "name": n, "market": "上市", "open": 10 + i * 0.1, "close": 10 + i * 0.1, "volume": v})
    價 = pd.DataFrame(列們)
    集 = pd.DataFrame([
        {"date": "2026-11-20", "code": c, "big1000": b0, "big400": f0, "shares": s0} for c, b0, f0, s0 in
        [("1111", 30, 40, 100), ("2222", 30, 40, 100), ("3333", 30, 40, 100), ("4444", 30, 40, 100), ("5555", 30, 40, 100)]] + [
        {"date": "2026-11-27", "code": c, "big1000": b1, "big400": f1, "shares": s1} for c, b1, f1, s1 in
        [("1111", 33, 40, 100), ("2222", 31, 41, 100), ("3333", 39, 49, 100), ("4444", 39, 49, 100), ("5555", 39, 49, 120)]])
    集["date"] = pd.to_datetime(集["date"])
    return 集, 價


def test_增持榜篩選與同步():
    集, 價 = _資料()
    榜 = lab1129b.增持榜(集, 價, "big1000")
    # 3333 創新板、4444 量不足、5555 總股數變動 都排除
    assert list(榜["代號"]) == ["1111", "2222"]
    r = 榜.set_index("代號")
    assert r.loc["1111", "增加"] == 3 and r.loc["1111", "同步"].startswith("－")
    assert r.loc["2222", "同步"].startswith("✅")


def test_追蹤與摘要():
    集, 價 = _資料()
    追 = lab1129b.增持榜追蹤(集, 價, "big1000")
    assert len(追) == 1 and np.isnan(追["5日超額%"].iloc[0])   # 11/27 之後還沒有價格
    assert "還沒" in lab1129b.追蹤摘要(追)


def test_低軌衛星驗證點():
    驗 = engine.讀取產業鏈驗證點()
    低 = 驗[驗["chain"] == "低軌衛星"]
    註 = engine.讀取產業鏈註記()
    assert set(低["code"]) <= set(註[註["chain"] == "低軌衛星"]["code"])
    assert {"1582", "2332"} <= set(engine.讀取產業鏈().query("chain == '低軌衛星'")["code"])
    assert "下一個驗證點" in engine.產業鏈位置("2367")
