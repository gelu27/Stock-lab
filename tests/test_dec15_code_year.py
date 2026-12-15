# 2026-12-15 報紙標題：年份、公司名黏連不得認成股票代號
#   本機執行：python tests/test_dec15_code_year.py
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import engine

對照 = {"2027": "大成鋼", "2330": "台積電", "2408": "南亞科", "6165": "捷泰"}


def test_year_not_code():
    assert engine.報紙點名股("鉅橡2027營收拚勝今年", 對照) == []
    assert engine.報紙點名股("華南永昌證券2027投資展望", 對照) == []
    assert engine.報紙點名股("明安迎2027年", 對照) == []


def test_real_code_still_found():
    assert engine.報紙點名股("外資狂買 2330 台積電創高", 對照) == ["2330"]
    assert engine.報紙點名股("南亞科(2408)營收連創高", 對照) == ["2408"]


def test_chapter_number_not_stock():
    assert engine._解析一行("11. 44-15:13 甲骨文財報與市場誤解：中立。理由：x", {}) == []
    assert engine._解析一行("2330 台積電：看多。理由：x", {})[0]["名稱"] == "台積電"
    assert engine.有文字名稱("11") is False and engine.有文字名稱("台積電") and engine.有文字名稱("ASML")


if __name__ == "__main__":
    test_year_not_code(); test_real_code_still_found(); test_chapter_number_not_stock()
    print("✅ test_dec15_code_year 全部通過")
