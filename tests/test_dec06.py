# 自動檢查：財報進度優於／低於預期、庫存自選股行事曆、投資論點追蹤、LINE「行事曆」、晨報三段式（2026-12-06 官方外掛建議）
#   本機執行：python tests/test_dec06.py
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine  # noqa: E402


def main():
    錯誤 = []

    def 檢查(名, 實際, 預期):
        if 實際 != 預期:
            錯誤.append(f"{名}：得到 {實際}，應該是 {預期}")

    # 財報進度：用真實 income.csv，判斷只會是三種之一，達成差＝達成率 − 歷史同期占比
    t = engine.預估EPS表()
    if t is not None and "財報判斷" in t.columns:
        有 = t[t["財報判斷"].notna()]
        檢查("判斷只有三種", set(有["財報判斷"]) <= {"優於預期", "符合預期", "低於預期"}, True)
        檢查("達成差相減", bool(((有["達成率%"] - 有["歷史同期占比%"]) == 有["達成差%"]).all()), True)
        檢查("優於門檻", bool((有.loc[有["財報判斷"] == "優於預期", "達成差%"] >= engine.達成判斷門檻).all()), True)
        檢查("低於門檻", bool((有.loc[有["財報判斷"] == "低於預期", "達成差%"] <= -engine.達成判斷門檻).all()), True)
        r = 有.iloc[0].to_dict()
        檢查("預估文字含財報進度", "財報進度" in engine.預估EPS文字(r), True)

    # 論點檢查：失效價、季線、到目標、複查日、沒寫論點不列
    日們 = pd.bdate_range("2026-08-01", periods=65)
    價 = pd.concat([pd.DataFrame({"date": 日們, "code": "AAA", "name": "甲", "close": [100.0] * 64 + [80.0]}),
                   pd.DataFrame({"date": 日們, "code": "BBB", "name": "乙", "close": [100.0] * 64 + [130.0]}),
                   pd.DataFrame({"date": 日們, "code": "CCC", "name": "丙", "close": [100.0] * 65}),
                   pd.DataFrame({"date": 日們, "code": "DDD", "name": "丁", "close": [100.0] * 64 + [95.0]})])
    論 = {"AAA": {"論點": "測試", "失效價": 90},
          "BBB": {"論點": "測試", "目標價": 120},
          "CCC": {"論點": "測試", "複查日": "2026-12-01"},
          "DDD": {"論點": "測試", "跌破季線": True},
          "EEE": {"論點": ""}}
    r = engine.論點檢查(論, 價表=價, 今天="2026-12-06").set_index("代號")
    檢查("跌破失效價", r.at["AAA", "狀態"], "❌ 論點打破")
    檢查("到目標價", r.at["BBB", "狀態"], "🎯 到目標價")
    檢查("該複查", r.at["CCC", "狀態"], "⏰ 該複查")
    檢查("跌破季線", r.at["DDD", "狀態"], "❌ 論點打破")
    檢查("沒寫論點不列", "EEE" in r.index, False)
    檢查("打破排最前", engine.論點檢查(論, 價表=價, 今天="2026-12-06")["狀態"].iloc[0], "❌ 論點打破")
    檢查("文字列出要注意的", engine.論點檢查文字(r.reset_index()).count("\n"), 4)
    檢查("空論點", engine.論點檢查({}).empty, True)

    # 關注日程：有月營收期限、日程文字一行一件
    日 = engine.關注日程(["2330"], 14, "2026-12-01")
    檢查("有月營收期限", "月營收" in set(日["類型"]), True)
    檢查("日程文字標題", engine.日程文字(日).splitlines()[0], "📅 未來兩週事件")
    檢查("空日程", engine.日程文字(pd.DataFrame()), "")

    # LINE 指令與晨報格式
    import notify
    檢查("行事曆指令", notify.文字指令.get("行事曆"), notify.行事曆查詢)
    盤前 = engine.解讀模式["盤前"]
    檢查("晨報三段", all(k in 盤前 for k in ("一、昨晚發生什麼", "二、今天要看什麼", "三、我的庫存與自選股有什麼事", "今天要看的條件")), True)

    if 錯誤:
        print("❌ " + "\n❌ ".join(錯誤))
        sys.exit(1)
    print("✅ test_dec06 全部通過")


if __name__ == "__main__":
    main()
