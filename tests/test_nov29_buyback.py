"""2026-11-29：庫藏股同日兩案不互蓋、過去買回%、興櫃現價補上、回測新分組。"""
import numpy as np
import pandas as pd

import engine
import update_data


def test_同日兩案不會互相蓋掉(tmp_path, monkeypatch):
    monkeypatch.setattr(update_data, "資料夾", tmp_path)
    列 = lambda 張, 起: {"code": "5464", "name": "霖宏", "board_date": "2026-11-25", "purpose": "1", "planned": 張,
                       "price_low": 23, "price_high": 68, "start": 起, "end": "2027-01-25", "done": "N"}
    assert update_data._存庫藏股([列(800000, "2026-11-26"), 列(400000, "2026-12-26")]) == 2
    # 隔天重抓同樣兩筆，不會變成 4 筆
    assert update_data._存庫藏股([列(800000, "2026-11-26"), 列(400000, "2026-12-26")]) == 2


def test_過去買回百分比與文字():
    庫 = pd.DataFrame({
        "code": ["5351", "5351", "6796"], "name": ["鈺創", "鈺創", "晉弘"],
        "board_date": pd.to_datetime(["2026-07-31", "2026-11-24", "2026-11-24"]),
        "purpose": [1, 1, 1], "planned": [1e6, 5e6, 6e5], "price_low": [50, 61, 38], "price_high": [100, 146, 50],
        "start": pd.to_datetime(["2026-08-01", "2026-11-25", "2026-11-26"]),
        "end": pd.to_datetime(["2026-09-30", "2027-01-22", "2027-01-25"]),
        "done": ["Y", "N", "N"], "pct_done": [17.0, np.nan, np.nan]})
    新 = engine.庫藏股新決議(庫, pd.to_datetime(["2026-11-20", "2026-11-23", "2026-11-24"]), 3)
    r = 新.set_index("code")
    assert r.loc["5351", "過去買回%"] == 17 and r.loc["5351", "過去件數"] == 1
    assert pd.isna(r.loc["6796", "過去買回%"])
    文 = engine.庫藏股新決議文字(新)
    assert "⚠️ 過去買回 17%（1 件）" in 文


def test_興櫃現價補上(monkeypatch):
    monkeypatch.setattr(engine, "讀取興櫃最新", lambda: pd.DataFrame({"code": ["6987", "5351"], "close": [18.9, 1.0]}))
    現 = engine.庫藏股現價補興櫃(pd.Series({"5351": 91.3}))
    assert 現["6987"] == 18.9 and 現["5351"] == 91.3


def test_興櫃庫藏股從重訊找():
    重訊 = pd.DataFrame({"date": pd.to_datetime(["2026-11-25", "2026-11-25", "2026-11-26", "2026-11-10"]),
                       "code": ["6987", "6987", "2330", "6987"], "name": ["寶晶能源*", "寶晶能源*", "台積電", "寶晶能源*"],
                       "subject": ["公告董事會決議買回本公司已發行股份轉讓員工案", "公告本公司向關係人取得使用權資產",
                                   "公告董事會決議買回本公司股份", "公告買回本公司股份已執行完畢"]})
    興 = engine.興櫃庫藏股重訊("2026-11-20", 重訊, pd.DataFrame({"code": ["6987"]}))
    assert list(興["code"]) == ["6987"] and "轉讓員工" in 興.iloc[0]["subject"]
    assert "寶晶能源* 6987｜11/25" in engine.興櫃庫藏股文字(興)
