# 自動檢查：盤前 LINE 推播排版（解讀排版、兩大報頭條手機排版）；本機執行：python tests/test_line_layout.py
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine  # noqa: E402
import notify  # noqa: E402

資料 = "2408南亞科 +3.0%、外資-1,500張、11月營收連14月創高（年增+365%）"
t = pd.DataFrame({"日期": pd.to_datetime(["2026-12-07 06:00"] * 3), "報紙": ["經濟日報", "工商時報", "經濟日報"],
                  "標題": ["南亞科營收再創高", "南亞科、欣興走強", "台股反彈"],
                  "網站資料": [資料, 資料 + "；3037欣興 +1.2%、外資+800張", ""]})
字 = engine.報紙重點LINE(t)
assert 字.count("11月營收連14月創高") == 1, 字
assert "2408 南亞科（見上）" in 字 and "3037 欣興 +1.2%｜外資+800張" in 字
assert "+3.0%｜外資-1,500張｜11月營收連14月創高（年增+365%）" in 字
assert engine.報紙重點LINE(pd.DataFrame()) == ""
文 = notify.解讀排版("## 一句話結論\n🟡 **中性**\n\n## 一、昨晚發生什麼\n- 美股收高\n\n## 風險提醒\n外資連賣")
assert 文.startswith("🎯 一句話結論") and "🌙 昨晚發生什麼" in 文 and "・美股收高" in 文 and "**" not in 文 and "#" not in 文
print("✅ test_line_layout 全部通過")
