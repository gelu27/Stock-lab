# 2026-12-02 盤勢評論查核：大跌反彈統計、下降趨勢線、關鍵價位站穩、聖誕元月統計：python tests/test_dec02.py
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine  # noqa: E402


def main():
    # 大跌反彈：200 天緩漲到 100 → 30 天跌到 70（−30%）→ 40 天彈到 90 → 回落到 75
    收 = list(np.linspace(80, 100, 200)) + list(np.linspace(100, 70, 30)) + list(np.linspace(70, 90, 40)) + list(np.linspace(90, 75, 20))
    K = pd.DataFrame({"date": pd.bdate_range("2020-01-01", periods=len(收)), "close": 收})
    表, 摘, 今 = engine.大跌反彈統計(K)
    assert len(表) == 1 and 摘["次數"] == 1 and 今 is None, (表, 摘, 今)
    r = 表.iloc[0]
    assert abs(r["跌幅%"] + 30) < 0.5 and r["反彈天數"] == 40 and abs(r["反彈幅度%"] - 28.6) < 0.2, r
    # 還在彈：去掉最後的回落 → 目前進行中
    K2 = K.iloc[:265]
    _, _, 今 = engine.大跌反彈統計(K2)
    assert 今 and 今["天數"] == 35, 今

    # 下降趨勢線：高點 100（第 10 天）→ 轉折高 90（第 30 天）→ 每天 −0.5；第 49 天線值 80.5
    n = 50
    高 = np.full(n, 70.0)
    高[10], 高[30] = 100, 90
    收 = 高 - 1
    收[-1] = 82   # 收盤站上線 80.5
    K3 = pd.DataFrame({"date": pd.bdate_range("2026-09-01", periods=n), "high": 高, "low": 收 - 1, "close": 收})
    K3.loc[n - 1, "high"] = 83
    線 = engine.下降趨勢線(K3)
    assert 線 and 線["H0"] == 100 and 線["H1"] == 90 and abs(線["每日"] + 0.5) < 1e-9, 線
    assert abs(線["線值"] - 80.5) < 1e-9 and 線["收盤在線上"] and 線["連續在線上"] == 1, 線
    K4 = K3.copy(); K4.loc[n - 1, "close"] = 79
    線 = engine.下降趨勢線(K4)
    assert not 線["收盤在線上"] and 線["盤中穿越"], 線

    # 關鍵價位站穩：上升 300 天，最後 3 天跌破月線
    c = list(np.linspace(100, 200, 297)) + [180, 178, 176]
    K5 = pd.DataFrame({"date": pd.bdate_range("2025-01-01", periods=300), "close": c})
    K5["high"], K5["low"] = K5["close"] + 1, K5["close"] - 1
    列們, 年 = engine.關鍵價位站穩(K5)
    月 = [r for r in 列們 if r["價位"].startswith("月線")][0]
    assert 月["收盤"] == "跌破第 3 天", 月
    assert 年["盤中跌破天數"] == 0 and 年["年線"] > 0, 年

    # 聖誕元月：每年 11 月底後 12 月漲、1 月跌
    日 = pd.bdate_range("2015-01-01", "2020-02-28")
    s = pd.Series(100.0, index=日)
    for y in range(2015, 2020):
        s[f"{y}-12-01":f"{y}-12-31"] += 5
    K6 = pd.DataFrame({"date": 日, "close": s.values})
    逐, 分 = engine.聖誕元月統計(K6)
    assert len(逐) == 5 and (逐["12月%"] > 0).all() and (逐["元月%"] < 0).all(), 逐
    assert 分.iloc[0]["12月上漲%"] == 100, 分
    print("ok")


if __name__ == "__main__":
    main()
