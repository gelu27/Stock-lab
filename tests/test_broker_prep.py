# 券商收件前處理腳本。python tests/test_broker_prep.py
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import broker_prep as b  # noqa: E402


def test_分類檔名():
    assert b.分類檔名("1793108486374.jpg")[0] == "看圖"
    assert b.分類檔名("每日研究報告表-1022-1.jpg")[0] == "看圖"
    assert b.分類檔名("中信-2520冠德-20261021.pdf")[0] == "重複疑慮"
    assert b.分類檔名("富邦-2327國巨-20261022.pdf")[0] == "收"
    assert b.分類檔名("統一-盤勢重點-1022.pdf")[0] == "略過"
    assert b.分類檔名("凱基-國巨(2).pdf")[0] == "重複疑慮"


def test_看法():
    assert b.分類看法("Outperform") == "看多"
    assert b.分類看法("區間操作") == "中性"
    assert b.分類看法("Underweight") == "看空"
    assert b.分類看法("") is None


def test_重複():
    舊 = [{"代號": "2002", "券商": "中信投顧", "日期": "2026-12-10", "目標價": 21}]
    assert b.是重複({"代號": "2002", "券商": "中國信託", "日期": "2026-12-11", "目標價": 21}, 舊)
    assert not b.是重複({"代號": "2002", "券商": "中信", "日期": "2026-12-11", "目標價": 22}, 舊)
    assert not b.是重複({"代號": "2002", "券商": "中信", "日期": "2026-12-10", "目標價": 21}, 舊)  # 同鍵＝覆蓋


def test_收盤對日期():
    c = b.收盤("2330", __import__("datetime").date(2026, 12, 11))
    assert c and c > 0
    assert b.對得上的日期("2330", c, "2026-12-14") == "2026-12-11"
    assert b.對得上的日期("2330", c * 1.5, "2026-12-14") is None


if __name__ == "__main__":
    for 名, f in list(globals().items()):
        if 名.startswith("test_") and callable(f):
            f()
    print("✅ 券商收件前處理（分類、看法、重複、收盤日期）正常")
