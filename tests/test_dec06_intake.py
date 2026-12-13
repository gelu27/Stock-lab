import sys
from pathlib import Path
from unittest import mock

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine  # noqa: E402
import auto_intake as A  # noqa: E402

整理 = """一、基本資料
頻道：測試
日期：2024-12-04
二、逐段內容：略
三、提到的股票：
2330 台積電：看多。理由：本益比低
四、判斷條件：
如果台積電站回 20 週均線就買回
"""


def test_清理整理_去掉思考過程與粗體():
    文 = "Here's a thinking process...\n*   **一、基本資料**\n草稿\n\n### 一、基本資料\n頻道：x\n三、提到的股票\n* **2330 台積電**：看多。理由：a"
    結 = A.清理整理(文)
    assert 結.startswith("一、基本資料") and "thinking" not in 結
    assert "2330 台積電：看多" in 結 and "*" not in 結


def test_同集只留一版():
    A.頻道名.update({"a": "哲", "b": "哲", "c": "哲", "d": "別台"})
    待 = [("a", "u", "【黃仁勳做偽證】2026/12/4 哲哲只有60秒#shorts", "2026-12-04"),
         ("b", "u", "【黃仁勳做偽證】2026/12/4(字幕版)", "2026-12-04"),
         ("c", "u", "【黃仁勳做偽證】2026/12/4(直播)", "2026-12-04"),
         ("d", "u", "沒有括號的標題", "2026-12-04")]
    留, 略 = A.同集只留一版(待)
    assert {v[0] for v in 留} == {"b", "d"} or {v[0] for v in 留} == {"c", "d"}
    assert len(略) == 2 and "a" in {v[0] for v in 略}


def test_併入同日不覆蓋():
    舊 = [{"頻道": "台", "日期": "2026-12-04", "標題": "第一支", "影片": "u1",
          "股票": [{"代號": "2330", "名稱": "台積電", "看法": "看多"}], "條件": ["c1"], "條件數": 1, "紅旗": []}]
    新 = {"頻道": "台", "日期": "2026-12-04", "標題": "第二支", "影片": "u2",
          "股票": [{"代號": "2330", "名稱": "台積電", "看法": "看多"}, {"代號": "2454", "名稱": "聯發科", "看法": "看空"}],
          "條件": ["c2"], "條件數": 1, "紅旗": ["x"], "查核": []}
    結 = A.併入同日(舊, 新)
    assert len(結) == 1 and len(結[0]["股票"]) == 2 and 結[0]["條件數"] == 2
    assert 結[0]["標題"] == "第一支／第二支"
    assert len(A.併入同日(結, dict(新))[0]["股票"]) == 2   # 同一支再收一次不重複


def test_額度用完換金鑰再換省額度模型(monkeypatch):
    存 = {"video_sources.json": {"網址": ["https://youtu.be/abcdefghijk"]}}
    monkeypatch.setattr(engine, "讀取設定檔", lambda s, f: dict(存.get(f, {})))
    monkeypatch.setattr(engine, "儲存設定檔", lambda s, f, c, m="": 存.__setitem__(f, c))
    今 = pd.DataFrame({"date": [pd.Timestamp("2026-12-04")], "code": ["2330"], "name": ["台積電"]})
    monkeypatch.setattr(engine, "讀取資料庫", lambda **k: 今)
    回 = mock.Mock()
    回.json.return_value = {"candidates": [{"content": {"parts": [{"text": "想一下", "thought": True}, {"text": 整理}]}}]}
    用過 = []

    def 假呼叫(內容, 金鑰, 模型, *a, **k):
        用過.append((金鑰, 模型))
        assert k["逾時"] == A.影片逾時秒
        assert 內容["contents"][0]["parts"][0]["video_metadata"]["fps"] == A.影片取樣fps
        if 模型 == "gemini-flash-latest":   # Flash 兩把都用完 → 改 Flash-Lite
            raise RuntimeError("Gemini 額度或每分鐘字數上限用完了")
        return 回, "m"
    monkeypatch.setattr(engine, "Gemini呼叫", 假呼叫)
    monkeypatch.setattr(A, "_通知", lambda *a, **k: None)
    monkeypatch.setattr(A, "取字幕", lambda v: None)
    monkeypatch.setattr(A, "是短片", lambda v, t="": False)
    monkeypatch.setattr(A, "_額度夠", lambda s, f: True)
    assert A.收影片({"GEMINI_API_KEY": "k1", "GEMINI_API_KEY_2": "k2"}) == (1, 0)
    assert 用過 == [("k2", "gemini-flash-latest"), ("k1", "gemini-flash-latest"), ("k2", "gemini-flash-lite-latest")]
    v = 存["influencer_notes.json"]["影片"][0]
    assert v["來源"] == "自動收件" and v["股票"][0]["代號"] == "2330"


def test_排工作_短片打包():
    待 = [(f"s{i}", f"u{i}", f"短 #shorts {i}", "2026-12-04") for i in range(10)] + [("L", "uL", "長片", "2026-12-04")]
    with mock.patch.object(A, "requests") as r:
        r.head.return_value.status_code = 303
        工 = A.排工作(待)
    assert [len(w) for w in 工] == [1, 5, 5]


def test_拆批次():
    文 = "思考…=====影片 1=====草稿\n=====影片 1=====\n一、基本資料\n三、提到的股票\nA\n=====影片 2=====\n沒有第三段"
    段 = A.拆批次(文, 3)
    assert 段[0].startswith("一、基本資料") and 段[1] is None and 段[2] is None


def test_打包缺的改一支一次(monkeypatch):
    存 = {"video_sources.json": {"網址": ["https://youtu.be/aaaaaaaaaaa", "https://youtu.be/bbbbbbbbbbb"]}}
    monkeypatch.setattr(engine, "讀取設定檔", lambda s, f: dict(存.get(f, {})))
    monkeypatch.setattr(engine, "儲存設定檔", lambda s, f, c, m="": 存.__setitem__(f, c))
    今 = pd.DataFrame({"date": [pd.Timestamp("2026-12-04")], "code": ["2330"], "name": ["台積電"]})
    monkeypatch.setattr(engine, "讀取資料庫", lambda **k: 今)
    次 = []

    def 假呼叫(內容, 金鑰, *a, **k):
        片 = [p for p in 內容["contents"][0]["parts"] if "file_data" in p]
        次.append(len(片))
        回 = mock.Mock()
        文 = ("=====影片 1=====\n" + 整理 + "\n=====影片 2=====\n亂碼") if len(片) > 1 else 整理
        回.json.return_value = {"candidates": [{"content": {"parts": [{"text": 文}]}}]}
        return 回, "m"
    monkeypatch.setattr(engine, "Gemini呼叫", 假呼叫)
    monkeypatch.setattr(A, "取字幕", lambda v: None)
    monkeypatch.setattr(A, "是短片", lambda v, t="": True)
    monkeypatch.setattr(A, "_額度夠", lambda s, f: True)
    assert A.收影片({"GEMINI_API_KEY": "k"}) == (2, 0)
    assert 次 == [2, 1]   # 先打包 2 支，缺的那支再單獨做
    assert set(存["intake_seen.json"]["影片"]) == {"aaaaaaaaaaa", "bbbbbbbbbbb"}


def test_指令含字彙檢核且解析不受影響():
    assert "八、字彙檢核" in A.網紅指令 and "八、字彙檢核" in A.批次指令
    文 = 整理 + "七、矛盾：無\n八、字彙檢核\n- 台績電→台積電（同音）\n- 毛利率 5 億→5%（單位）\n"
    assert A.抓字彙檢核(文) == ["台績電→台積電（同音）", "毛利率 5 億→5%（單位）"]
    assert A.抓字彙檢核(整理 + "八、字彙檢核：無") == []
    assert A.抓字彙檢核(整理) == []
    v = engine.解析影片整理(文, {"台積電": "2330"})
    assert v and v["股票"][0]["代號"] == "2330"


def test_掃描重複():
    a = {"頻道": "甲", "日期": "2026-12-10", "標題": "X", "影片": "https://www.youtube.com/watch?v=AAAAAAAAAAA", "股票": [1, 2]}
    b = {"頻道": "甲", "日期": "2026-12-10", "標題": "X", "影片": "https://youtu.be/AAAAAAAAAAA", "股票": [1]}
    c = {"頻道": "甲", "日期": "2026-12-10", "標題": "X／Y", "影片": "https://www.youtube.com/watch?v=AAAAAAAAAAA https://www.youtube.com/watch?v=BBBBBBBBBBB", "股票": [1, 2, 3]}
    清, 說 = A.掃描重複([a, b])
    assert 清 == [a] and len(說) == 1
    清, 說 = A.掃描重複([a, c])   # 合併筆含新影片，不能被當重複
    assert c in 清


def test_手動貼上不蓋掉自動收件筆():
    自 = {"頻道": "甲", "日期": "2026-12-11", "影片": "https://www.youtube.com/watch?v=AAAAAAAAAAA", "來源": "自動收件",
         "股票": [{"代號": "2330", "名稱": "台積電", "看法": "看多"}], "條件": [], "條件數": 0, "紅旗": [], "查核": []}
    手 = {"頻道": "甲", "日期": "2026-12-11", "股票": [{"代號": "2330", "名稱": "台積電", "看法": "看多"},
                                                    {"代號": "2317", "名稱": "鴻海", "看法": "看空"}],
         "條件": ["如果跌破月線就減碼"], "條件數": 1, "紅旗": [], "查核": []}
    合 = engine.合併網紅說法([自], [手])
    assert len(合) == 1 and 合[0]["影片"].endswith("AAAAAAAAAAA")
    assert [s["名稱"] for s in 合[0]["股票"]] == ["台積電", "鴻海"] and 合[0]["條件數"] == 1
    # 有網址的新筆照舊覆蓋
    新 = dict(自, 股票=[])
    assert engine.合併網紅說法([自], [新])[0]["股票"] == []

