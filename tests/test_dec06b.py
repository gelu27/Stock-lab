"""2026-12-06：資料只在整個月份過期才刪（已結束月份不再重寫）、免費 AI 備援、自動抓預估 EPS。"""
import gzip

import update_data


def test_刪除過期月份_整月才刪(tmp_path, monkeypatch):
    monkeypatch.setattr(update_data, "資料夾", tmp_path)
    for 子 in ("prices", "chips"):
        for 月, 日 in (("2021-11", "20211130"), ("2021-12", "20211201"), ("2021-12", "20211206"), ("2022-01", "20220103")):
            (tmp_path / 子 / 月).mkdir(parents=True, exist_ok=True)
            with gzip.open(tmp_path / 子 / 月 / f"{日}.csv.gz", "wt") as f:
                f.write("code\n2330\n")
    (tmp_path / "monthly").mkdir()
    for 名 in ("prices_2021-10", "prices_2021-11", "prices_2021-12", "chips_2021-11", "chips_2022-01"):
        (tmp_path / "monthly" / f"{名}.parquet").write_bytes(b"x")
    update_data.刪除過期月份("2021-12")
    剩 = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert "prices/2021-12/20211201.csv.gz" in 剩          # 保留起月整月留著，不逐日刪
    assert not any("2021-11" in p or "2021-10" in p for p in 剩)
    assert "monthly/prices_2021-12.parquet" in 剩 and "monthly/chips_2022-01.parquet" in 剩
    assert not (tmp_path / "prices" / "2021-11").exists()


import pandas as pd
import pytest

import engine


def _快照(tmp_path, 名, 列們):
    (tmp_path / "forecast").mkdir(exist_ok=True)
    pd.DataFrame(列們).to_csv(tmp_path / "forecast" / f"eps_forecast_{名}.csv", index=False)


def test_預估共識加Yahoo且少數去年度不影響今年():
    t = pd.DataFrame([{"code": "2330", "Y_2025": 60.0, "A_2026": 110, "B_2026": 112, "Y_2026": 120, "Y人數_2026": 30},
                      {"code": "2317", "A_2026": 18, "B_2026": 19, "Y_2026": 20},
                      {"code": "1101", "A_2026": 1.0}])
    r = engine._預估共識(t)
    assert r["預估年度"].iloc[0] == 2026
    assert r.loc["2330", "預估EPS今年"] == 112 and r.loc["2330", "預估Y人數"] == 30
    assert r.loc["2317", "預估EPS今年"] == 19
    assert engine._預估共識(t, {"A", "B"}).loc["2330", "預估EPS今年"] == 111


def test_上修下修只比兩份都有的來源(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "資料夾", tmp_path)
    monkeypatch.setattr(engine, "近四季EPS表", lambda: pd.DataFrame())
    _快照(tmp_path, "20261107", [{"code": "2330", "A_2026": 100, "B_2026": 100}])
    _快照(tmp_path, "20261206", [{"code": "2330", "A_2026": 100, "B_2026": 100, "Y_2026": 130}])
    r = engine.預估EPS表()
    assert r.loc["2330", "預估EPS今年"] == 100          # 中位數（100, 100, 130）
    assert r.loc["2330", "預估修正%"] == 0              # 多了 Yahoo 不算修正
    assert r.loc["2330", "預估來源數"] == 3 and r.loc["2330", "預估分歧%"] == 27


def test_免費AI備援依序與全失敗(monkeypatch):
    with pytest.raises(RuntimeError, match="沒有設定免費備援"):
        engine.免費AI備援("系統", "問題", {})
    叫 = []

    def 假Gemini(內容, 金鑰, 模型, **k):
        叫.append("g")
        raise RuntimeError("429")
    monkeypatch.setattr(engine, "Gemini呼叫", 假Gemini)
    monkeypatch.setattr(engine, "_OpenAI相容呼叫", lambda *a, **k: (叫.append("q"), "<think>x</think>報告")[1])
    文字, 用 = engine.免費AI備援("系統", "問題", {"GEMINI_API_KEY_2": "k2", "GROQ_API_KEY": "gq"})
    assert 叫 == ["g", "q"] and 用.startswith("Groq") and 文字 == "<think>x</think>報告"
    assert engine._OpenAI相容呼叫.__name__ == "<lambda>"


def test_OpenAI相容呼叫拿掉思考段落(monkeypatch):
    import requests

    class 回:
        status_code = 200
        def json(self):
            return {"choices": [{"message": {"content": "<think>想很久</think>\n## 結論\n偏多"}}]}
    monkeypatch.setattr(requests, "post", lambda *a, **k: 回())
    assert engine._OpenAI相容呼叫("u", "k", "m", "s", "q") == "## 結論\n偏多"


def test_規則判讀文字():
    import line_report
    文 = line_report.規則判讀文字("2330", {"名稱": "台積電", "收盤": 100.0}, "429 額度用完")
    assert "規則判讀" in 文 and "AI 失敗原因" in 文


def test_上傳AB沿用Yahoo(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "資料夾", tmp_path)
    _快照(tmp_path, "20261206", [{"code": "2330", "A_2026": 100, "Y_2026": 130, "Y人數_2026": 30}])
    engine.存預估檔(pd.DataFrame([{"code": "2330", "A_2026": 105, "B_2026": 106}]), "2026-12-13", {})
    t = pd.read_csv(tmp_path / "forecast" / "eps_forecast_20261213.csv", dtype={"code": str})
    assert t.loc[0, "A_2026"] == 105 and t.loc[0, "Y_2026"] == 130
