# LINE 推播：每天收盤摘要、盤中到價提醒（由 GitHub Actions 執行）
#   python notify.py daily   收盤摘要（大盤、強弱族群、自選股、庫存損益、到價、80 分以上名單與新增／剔除）
#   python notify.py alert   盤中檢查到價提醒（同一個提醒一天只通知一次）
#   python notify.py test    傳一則測試訊息
#   python notify.py health  檢查各資料來源有沒有正常更新，有問題才通知（休市日不算問題）
#   python notify.py weekly  每週六週報（大盤、庫存、自選股一週表現，主動式 ETF 一週加減碼，下週日程）
#   python notify.py query 2330  查一檔股票（LINE 打字查詢用，由 Cloudflare Worker 觸發 query.yml）
#   python notify.py brief 盤前|收盤|夜盤  AI 大盤解讀（要設定 GEMINI_API_KEY 或 ANTHROPIC_API_KEY），存到 ai-reports 並傳 LINE
#   python notify.py flush   把同一個排程累積的通知（環境變數 LINE_OUTBOX）合成一則推播送出
#   LINE 打「新片」「解讀」「額度」「庫藏股」「題材」「報紙」「行事曆」「80分以上」（可改數字）：用回覆（不算額度）拿最新影片清單、最新 AI 大盤解讀、本月額度
#
# 需要在 GitHub 專案 Settings → Secrets and variables → Actions 設定：
#   LINE_TOKEN    LINE Messaging API 的 Channel access token（必填）
#   LINE_USER_ID  你的 LINE User ID（選填；沒填就用 broadcast 傳給所有加好友的人，只有你自己的話效果一樣）
#   HOLDINGS      庫存 CSV（選填，跟 Streamlit Secrets 的 holdings 一樣格式），有填才會附上今日損益
#   SITE_PASSWORD 網站密碼（選填，跟 Streamlit Secrets 的 password 一樣）。有填就直接讀網站上改過的庫存與交易日記
#                 （停損價跌破會通知），不用再手動改 HOLDINGS
# 自選股與到價提醒在網站上設定，存在 ai-reports 分支的 watchlist.json、alerts.json。

import base64
import datetime as dt
import io
import json
import re
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

資料夾 = Path(__file__).parent / "data"
倉庫 = os.environ.get("GITHUB_REPOSITORY", "gelu27/Stock-lab")
分支 = "ai-reports"
台北 = dt.timezone(dt.timedelta(hours=8))


免費備援鍵 = ("GEMINI_API_KEY_2", "GROQ_API_KEY", "GROQ_MODEL")   # Gemini 失敗時的免費備援（engine.免費AI備援）

def _gh標頭():
    權杖 = os.environ.get("GITHUB_TOKEN", "")
    return {"Authorization": f"Bearer {權杖}", "Accept": "application/vnd.github+json"} if 權杖 else {}


def 讀設定(檔名):
    try:
        r = requests.get(f"https://api.github.com/repos/{倉庫}/contents/{檔名}", params={"ref": 分支},
                         headers=_gh標頭(), timeout=15)
    except requests.RequestException:
        return {}, None
    if r.status_code != 200:
        return {}, None
    j = r.json()
    if not j.get("content") and j.get("download_url"):
        # 超過 1MB 的檔案 content 是空的，要另外用 raw 格式拿
        try:
            raw = requests.get(r.url, headers={**_gh標頭(), "Accept": "application/vnd.github.raw+json"}, timeout=30)
            raw.raise_for_status()
            return json.loads(raw.content.decode("utf-8")), j["sha"]
        except (requests.RequestException, ValueError):
            return {}, None
    return json.loads(base64.b64decode(j["content"]).decode("utf-8")), j["sha"]


def 寫設定(檔名, 內容物, sha):
    資料 = {"message": f"更新 {檔名}", "branch": 分支,
          "content": base64.b64encode(json.dumps(內容物, ensure_ascii=False, indent=1).encode()).decode()}
    if sha:
        資料["sha"] = sha
    requests.put(f"https://api.github.com/repos/{倉庫}/contents/{檔名}", headers=_gh標頭(), json=資料,
                 timeout=30).raise_for_status()


_日記快取 = {}


def 讀日記():
    """網站的交易日記（ai-reports 分支 journal.json，有設密碼會加密），要設定 SITE_PASSWORD 才解得開。"""
    if "v" not in _日記快取:
        日記 = {}
        包, _ = 讀設定("journal.json")
        if 包:
            try:
                import engine
                日記 = engine.解密(包, os.environ.get("SITE_PASSWORD", "").strip()) if 包.get("加密") else 包
            except Exception as e:
                print("交易日記解不開（SITE_PASSWORD 沒設或不對）：", repr(e))
        _日記快取["v"] = 日記
    return _日記快取["v"]


def 持股文字():
    """庫存 CSV 文字（代號,股數,總成本）。順序跟網站一樣：交易日記勾「當作庫存」→ 網站上的庫存清單
    → Secrets HOLDINGS → 交易日記推算。"""
    日記 = 讀日記()
    推算 = None
    if 日記.get("交易"):
        import engine
        推算 = engine.交易日記統計(日記["交易"])[1]
    欄 = ["代號", "股數", "總成本"]
    if 日記.get("當作庫存") and 推算 is not None and len(推算):
        return 推算[欄].to_csv(index=False)
    if 日記.get("庫存清單"):
        return pd.DataFrame(日記["庫存清單"], columns=欄).to_csv(index=False)
    h = os.environ.get("HOLDINGS", "").strip()
    if h:
        return h
    return 推算[欄].to_csv(index=False) if 推算 is not None and len(推算) else ""


def 停損們():
    """還持有、最近一筆買進有記停損價的股票 → {代號: 停損價}。"""
    日記 = 讀日記()
    if not 日記.get("交易"):
        return {}
    import engine
    庫 = engine.交易日記統計(日記["交易"])[1]
    結果 = {}
    for 代 in (庫["代號"] if 庫 is not None and len(庫) else []):
        買們 = [t for t in 日記["交易"] if str(t["代號"]) == 代 and t["買賣"] == "買" and t.get("停損")]
        if 買們:
            結果[代] = float(max(買們, key=lambda x: x["日期"])["停損"])
    return 結果


def 停損提醒(t):
    行們 = []
    for 代, 停 in 停損們().items():
        列 = t[t["code"] == 代]
        if len(列) and 列["close"].iloc[0] <= 停:
            行們.append(f"{名稱(t, 代)} 收 {列['close'].iloc[0]:,.2f}，已跌破停損 {停:g}")
    return ["", "🛑 停損（交易日記）"] + 行們 if 行們 else []


def 清理(值):
    """手機複製貼上常夾帶全形字、換行或看不見的字元，轉成半形並只留英數符號。"""
    import unicodedata
    值 = unicodedata.normalize("NFKC", str(值 or ""))
    return "".join(c for c in 值 if 33 <= ord(c) <= 126).strip('"\'')


# ---------- LINE 傳送：合併、額度節省、用量紀錄 ----------
# 免費方案每月推播有上限（回覆不算）。一次 push 最多 5 個訊息框只算 1 則，所以：
#   1. 同一個排程裡的多個通知先放進「待送」（環境變數 LINE_OUTBOX 指到暫存檔），最後 python notify.py flush 一次送出
#   2. 照目前速度月底會超過上限時，自動略過低優先通知（網站上都看得到）；剩下的額度少於剩餘天數時只送重要通知
#   3. 每次推播記在 ai-reports 分支 line_usage.json（09 頁顯示各功能本月實際推了幾則）
推播等級 = {  # 類別 → 等級（重要 / 一般 / 低）；沒列到的算一般
    "收盤摘要": "重要", "到價提醒": "重要", "額度提醒": "重要", "個股查詢": "重要", "設定測試": "重要",
    "大盤解讀": "一般", "週報": "一般", "資料異常": "一般",
    "新片提醒": "低", "盤中大盤價位": "低", "ETF斷線": "低", "網站錯誤": "低", "Gemini用量": "低", "自動收件": "低",
}
_額度快取 = {}


def 切段(文字, 長=4900):
    """一個訊息框最多 5000 字，太長就照換行切成多段。"""
    段們, 段 = [], ""
    for 行 in str(文字).split("\n"):
        if len(段) + len(行) + 1 > 長 and 段:
            段們.append(段)
            段 = ""
        段 = (段 + "\n" + 行) if 段 else 行[:長]
    段們.append(段)
    return 段們


def 節省模式(額=None, 今=None):
    """回傳 "" 正常、"省" 略過低優先、"緊" 只送重要。額＝{上限, 已用}。"""
    if 額 is None:
        if "額" not in _額度快取:
            try:
                import feedback
                _額度快取["額"] = feedback.LINE推播額度()
            except Exception as e:
                print("查 LINE 額度失敗：", repr(e))
                _額度快取["額"] = None
        額 = _額度快取["額"]
    if not 額 or not 額.get("上限"):
        return ""
    今 = 今 or dt.datetime.now(台北).date()
    月天 = pd.Timestamp(今).days_in_month
    剩 = 額["上限"] - 額["已用"]
    剩天 = 月天 - 今.day + 1
    if 剩 <= 剩天:
        return "緊"
    估 = 額["已用"] / max(今.day, 1) * 月天
    if 額["已用"] >= 額["上限"] * 0.85 or (今.day >= 3 and 估 > 額["上限"]):
        return "省"
    return ""


def 可以推播(類別, 模式=None):
    等 = 推播等級.get(類別, "一般")
    模式 = 節省模式() if 模式 is None else 模式
    if 模式 == "緊":
        return 等 == "重要"
    if 模式 == "省":
        return 等 != "低"
    return True


def 記用量(類別們, 種類="推播"):
    """本月各功能推了幾次（合併送出時每個功能各記 1 次，總則數只加 1）；種類＝推播／回覆／略過。"""
    if not os.environ.get("GITHUB_TOKEN"):
        return
    try:
        表, sha = 讀設定("line_usage.json")
        月 = 表.setdefault(f"{dt.datetime.now(台北):%Y-%m}", {})
        if 種類 == "推播":
            月["總則數"] = 月.get("總則數", 0) + 1
        格 = 月.setdefault(種類, {})
        for k in 類別們:
            格[k] = 格.get(k, 0) + 1
        for 舊 in sorted(k for k in 表 if k[:2] == "20")[:-6]:   # 只留半年
            表.pop(舊, None)
        寫設定("line_usage.json", 表, sha)
    except Exception as e:
        print("記錄 LINE 用量失敗：", repr(e))


def _放待送(訊息們, 類別, 可併):
    檔 = Path(os.environ["LINE_OUTBOX"])
    try:
        舊 = json.loads(檔.read_text("utf-8")) if 檔.exists() else []
    except ValueError:
        舊 = []
    舊.append({"類別": 類別, "訊息": 訊息們, "可併": 可併})
    檔.write_text(json.dumps(舊, ensure_ascii=False), "utf-8")
    print(f"先放進待送（{類別}，{len(訊息們)} 段），排程最後一起送")


def 併成五則(項們):
    """[(訊息, 可併)] → 最多 5 個訊息框：相鄰、都可併的文字框接在一起（不超過 4900 字）。回傳 [訊息批]。"""
    框們 = [[m, 可] for m, 可 in 項們]
    while len(框們) > 5:
        for i in range(len(框們) - 1):
            a, b = 框們[i], 框們[i + 1]
            if a[1] and b[1] and a[0].get("type") == b[0].get("type") == "text" \
                    and len(a[0]["text"]) + len(b[0]["text"]) + 2 <= 4900:
                框們[i] = [{"type": "text", "text": a[0]["text"] + "\n\n" + b[0]["text"]}, True]
                del 框們[i + 1]
                break
        else:
            break
    框們 = [m for m, _ in 框們]
    return [框們[i:i + 5] for i in range(0, len(框們), 5)]


def _直接送(訊息們, 類別們, 回覆=""):
    權杖 = 清理(os.environ.get("LINE_TOKEN"))
    if not 權杖:
        print("沒有設定 LINE_TOKEN，略過。內容如下：\n" + json.dumps(訊息們, ensure_ascii=False, indent=1))
        return
    標頭 = {"Authorization": f"Bearer {權杖}"}
    if 回覆:
        r = requests.post("https://api.line.me/v2/bot/message/reply", headers=標頭, timeout=15,
                          json={"replyToken": 回覆, "messages": 訊息們})
        print("LINE 回覆", r.status_code, r.text[:200])
        if r.ok:
            記用量(類別們, "回覆")
            return
    對象 = 清理(os.environ.get("LINE_USER_ID"))
    內容 = {"messages": 訊息們}
    if 對象:
        內容["to"] = 對象
    r = requests.post("https://api.line.me/v2/bot/message/" + ("push" if 對象 else "broadcast"),
                      headers=標頭, json=內容, timeout=15)
    print("LINE 推播", r.status_code, r.text[:200])
    if r.status_code == 401:
        print(f"金鑰長度 {len(權杖)} 個字（正確的 Channel access token 通常 170 字左右；"
              "32 個字的是 Channel secret，貼錯了）")
    r.raise_for_status()
    記用量(類別們)


def 送出(訊息們, 類別="其他", 可併=False):
    """傳多則訊息（LINE message object，最多 5 則算 1 次）。有 REPLY_TOKEN（LINE 打字查詢）先用「回覆」，
    回覆不算每月免費額度；權杖過期或用過了就改用推播。有 LINE_OUTBOX 就先放進待送，排程最後一起送。"""
    訊息們 = [m for m in 訊息們 if m]
    if not 訊息們:
        return
    回覆 = 清理(os.environ.pop("REPLY_TOKEN", ""))   # 回覆權杖只能用一次
    if not 回覆 and os.environ.get("LINE_OUTBOX"):
        _放待送(訊息們, 類別, 可併)
        return
    if not 回覆 and not 可以推播(類別):
        print(f"LINE 額度節省模式：略過「{類別}」（網站上看得到）")
        記用量([類別], "略過")
        return
    for 批 in 併成五則([(m, 可併) for m in 訊息們]):
        _直接送(批, [類別], 回覆)
        回覆 = ""


def 推播(文字, 類別="其他"):
    """傳一段文字（太長自動切段），一般通知都走這裡。"""
    送出([{"type": "text", "text": t} for t in 切段(文字)], 類別, 可併=True)


def 送出待送():
    """python notify.py flush：把這個排程累積的通知合成一次推播（最多 5 個訊息框只算 1 則）。"""
    檔 = Path(os.environ.pop("LINE_OUTBOX", "") or "/tmp/line_outbox.json")
    if not 檔.exists():
        print("沒有待送的 LINE 通知")
        return
    try:
        項們 = json.loads(檔.read_text("utf-8"))
    except ValueError:
        項們 = []
    檔.unlink()
    模式 = 節省模式()
    留, 略 = [], []
    for 項 in 項們:
        (留 if 可以推播(項["類別"], 模式) else 略).append(項)
    if 略:
        print("LINE 額度節省模式：略過", "、".join(x["類別"] for x in 略))
        記用量([x["類別"] for x in 略], "略過")
    if not 留:
        return
    類別們 = list(dict.fromkeys(x["類別"] for x in 留))
    for 批 in 併成五則([(m, x.get("可併", False)) for x in 留 for m in x["訊息"]]):
        _直接送(批, 類別們)


def 最新行情():
    """最新一天的上市櫃收盤（代號、名稱、市場、收盤、漲跌、漲跌幅、成交值），加上產業與市值。"""
    檔 = sorted((資料夾 / "prices").glob("*/*.csv.gz"))[-1]
    t = pd.read_csv(檔, dtype={"code": str})
    t["幅度"] = t["change"] / (t["close"] - t["change"]) * 100
    股本 = 資料夾 / "fundamental" / "capital.csv"
    if 股本.exists():
        c = pd.read_csv(股本, dtype={"code": str}).drop_duplicates("code", keep="last").set_index("code")
        t = t.join(c[["shares", "industry"]], on="code")
    return pd.Timestamp(檔.name[:8]), t


def 名稱(t, 代號):
    列 = t[t["code"] == 代號]
    return 列["name"].iloc[0] if len(列) else 代號


def 符號(值):
    return "▲" if 值 > 0 else ("▼" if 值 < 0 else "－")


def 收盤摘要(強制=False):
    日期, t = 最新行情()
    if not 強制 and 日期.date() != dt.datetime.now(台北).date():
        print(f"最新資料是 {日期:%m/%d}，今天沒有新資料（休市），不推播")
        return
    行們 = [f"📊 台股收盤 {日期:%m/%d}"]
    指數檔 = sorted((資料夾 / "index").glob("*.csv"))
    if 指數檔:
        i = pd.read_csv(指數檔[-1]).iloc[-1]
        幅 = i["change"] / (i["close"] - i["change"]) * 100
        行們.append(f"加權 {i['close']:,.0f} {符號(i['change'])}{abs(i['change']):,.0f}（{幅:+.2f}%）")
    股 = t[t["code"].str.fullmatch(r"\d{4}")]
    行們.append(f"上漲 {(股['change'] > 0).sum()}／下跌 {(股['change'] < 0).sum()}，"
              f"成交 {t['value'].sum() / 1e8:,.0f} 億")
    if "industry" in 股:
        g = 股[股["industry"] != "存託憑證"].dropna(subset=["industry", "幅度"]).assign(市值=lambda d: d["close"] * d["shares"])
        g = g[g["市值"] > 0]
        族 = (g["幅度"] * g["市值"]).groupby(g["industry"]).sum() / g.groupby("industry")["市值"].sum()
        族 = 族.sort_values(ascending=False)
        行們.append("強勢族群：" + "、".join(f"{k} {v:+.1f}%" for k, v in 族.head(3).items()))
        行們.append("弱勢族群：" + "、".join(f"{k} {v:+.1f}%" for k, v in 族.tail(3)[::-1].items()))

    持股 = 持股文字().strip()
    if 持股:
        h = pd.read_csv(io.StringIO(持股), dtype={"代號": str})
        h["代號"] = h["代號"].str.strip()
        h = h.join(t.set_index("code")[["close", "change"]], on="代號").dropna(subset=["close"])
        今日 = (h["change"] * h["股數"]).sum()
        總 = (h["close"] * h["股數"]).sum() - h["總成本"].sum()
        行們 += ["", f"💼 庫存今日 {今日:+,.0f} 元，累積 {總:+,.0f} 元"]

    自選, _ = 讀設定("watchlist.json")
    代號們 = list(dict.fromkeys(c for k, v in 自選.items() if not k.startswith("_") for c in v))
    if 代號們:
        行們 += ["", "⭐ 自選股"]
        for c in 代號們[:30]:
            列 = t[t["code"] == c]
            if len(列):
                r = 列.iloc[0]
                行們.append(f"{r['name']} {r['close']:,.2f} {r['幅度']:+.2f}%")

    try:
        行們 += 提醒事項(([] if not 持股 else h["代號"].tolist()) + 代號們)
    except Exception as e:
        print("日程／警示失敗：", repr(e))

    try:
        行們 += 價位提醒(([] if not 持股 else h["代號"].tolist()) + 代號們)
    except Exception as e:
        print("價位提醒失敗：", repr(e))

    try:
        行們 += 停損提醒(t)
    except Exception as e:
        print("停損提醒失敗：", repr(e))

    try:
        行們 += 庫藏股摘要()
    except Exception as e:
        print("庫藏股摘要失敗：", repr(e))

    try:
        行們 += 評分摘要(持股, 代號們)
    except Exception as e:  # 評分失敗不影響其他摘要
        print("評分計算失敗：", repr(e))

    提醒, _ = 讀設定("alerts.json")
    到價 = []
    for c, 設 in 提醒.items():
        列 = t[t["code"] == c]
        if not len(列):
            continue
        價 = 列["close"].iloc[0]
        if 設.get("上") and 價 >= 設["上"]:
            到價.append(f"{名稱(t, c)} 收 {價:,.2f}，已達 {設['上']:g} 以上")
        if 設.get("下") and 價 <= 設["下"]:
            到價.append(f"{名稱(t, c)} 收 {價:,.2f}，已跌到 {設['下']:g} 以下")
    if 到價:
        行們 += ["", "🔔 到價"] + 到價
    推播("\n".join(行們), "收盤摘要")


def 價位提醒(代號們):
    """加權、櫃買和庫存＋自選股今天跌破或站回重要價位（月線、季線、半年線、年線、共振區、黑 K 一半、爆量 K 低點）、
    KD 低檔黃金交叉，以及美股龍頭超賣。"""
    import engine
    跌站 = []
    for 代, 名 in (("TAIEX", "加權"), ("TPEX", "櫃買")):
        K = engine.讀取指數K線(代)
        for 動, 價名, 價 in (engine.跌破站回(K) + engine.技術訊號(K) if K is not None else []):
            跌站.append(f"{'⚠️' if 動 == '跌破' else '✅'} {名}{動}{價名}" + ("" if 價 is None or "共振區" in 價名 else f" {價:,.2f}"))
    代號們 = list(dict.fromkeys(代號們))[:40]
    if 代號們:
        原始 = engine.讀取資料庫(最近天數=400, 代號=代號們)
        if 原始 is not None:
            指標 = engine.計算指標(原始)
            for c, 歷史 in 指標.groupby("代號"):
                K = engine.還原K線(歷史)
                量 = 歷史.set_index("date")["成交值億"]
                紀 = engine.停損紀律狀態(K) if K is not None else None
                事件 = (engine.跌破站回(K, 量) + engine.技術訊號(K, 量) if K is not None else [])
                if 紀 and 紀["今天"]:
                    事件.append(紀["今天"])
                for 動, 價名, 價 in 事件:
                    跌站.append(f"{'⚠️' if 動 == '跌破' else '✅'} {歷史['名稱'].iloc[-1]} {動}{價名}"
                              + ("" if 價 is None or "共振區" in 價名 else f" {價:,.2f}"))
    行們 = (["", "📍 跌破／站回重要價位"] + 跌站) if 跌站 else []
    超 = engine.美股超賣(engine.讀取美股())
    if len(超):
        超 = 超[超["狀態"] == "超賣"]
        if len(超):
            行們 += ["", "🧊 美股龍頭超賣：" + "、".join(f"{k}（RSI {r['RSI']:.0f}、距月線 {r['距月線%']:+.1f}%）"
                                               for k, r in 超.iterrows())]
    return 行們


def 提醒事項(代號們):
    """庫存、自選股的處置／注意股，以及未來 3 天內的法說會、營收與財報期限。"""
    import engine
    行們 = []
    警 = engine.讀取警示()
    警示 = [f"{c} {警[c]}" for c in dict.fromkeys(代號們) if c in 警]
    if 警示:
        行們 += ["", "⚠️ 處置／注意股"] + 警示
    # AI 報告今天剛達標或停損
    try:
        報告們 = engine.列出AI報告({"GITHUB_TOKEN": os.environ.get("GITHUB_TOKEN", ""), "AI_REPO": 倉庫})
        價 = engine.讀取資料庫(最近天數=60, 代號=list(報告們))
        結案 = []
        if 價 is not None:
            價 = 價.rename(columns={"code": "代號", "close": "收盤"})
            最新 = 價["date"].max()
            for c, 紀錄們 in 報告們.items():
                if 紀錄們:
                    驗 = engine.驗收AI報告(紀錄們[0], 價[價["代號"] == c])
                    if 驗["結果"] in ("達標", "停損") and 驗["日期"] == 最新:
                        結案.append(f"{'🎯' if 驗['結果'] == '達標' else '🛑'} {c} AI 報告{驗['結果']}"
                                  f"（目標 {驗['目標']:g}、停損 {驗['停損']:g}）")
        if 結案:
            行們 += ["", "🤖 AI 報告驗收"] + 結案
    except Exception as e:
        print("AI 報告驗收失敗：", repr(e))
    狀態, sha = 讀設定("alert_state.json")
    舊狀態 = dict(狀態)
    try:
        行們 += 營收新高提醒(代號們, 狀態)
    except Exception as e:
        print("營收新高失敗：", repr(e))
    try:
        行們 += ETF共識提醒(代號們, 狀態)
    except Exception as e:
        print("ETF 共識失敗：", repr(e))
    try:
        行們 += 集體升降評提醒(狀態)
    except Exception as e:
        print("集體升降評失敗：", repr(e))
    try:
        行們 += 條件訂閱提醒(狀態)
    except Exception as e:
        print("選股訂閱失敗：", repr(e))
    try:
        行們 += 董監轉讓提醒(代號們, 狀態)
    except Exception as e:
        print("董監轉讓失敗：", repr(e))
    try:
        行們 += 網紅條件提醒(狀態)
    except Exception as e:
        print("網紅條件失敗：", repr(e))
    try:
        行們 += 興櫃承銷提醒(代號們, 狀態)
    except Exception as e:
        print("興櫃承銷失敗：", repr(e))
    try:
        行們 += 自選重訊提醒(代號們, 狀態)
    except Exception as e:
        print("自選重訊失敗：", repr(e))
    try:
        行們 += 預估修正提醒(代號們, 狀態)
    except Exception as e:
        print("預估修正提醒失敗：", repr(e))
    try:
        行們 += 跌深融資提醒(狀態)
    except Exception as e:
        print("跌深融資提醒失敗：", repr(e))
    try:
        行們 += 大盤融資洗盤提醒(狀態)
    except Exception as e:
        print("大盤融資洗盤提醒失敗：", repr(e))
    try:
        行們 += 斷頭年線提醒()
    except Exception as e:
        print("斷頭／年線提醒失敗：", repr(e))
    try:
        行們 += 台幣提醒(狀態)
    except Exception as e:
        print("台幣提醒失敗：", repr(e))
    try:
        行們 += 季線VIX提醒(狀態)
    except Exception as e:
        print("季線／VIX 提醒失敗：", repr(e))
    try:
        行們 += 領頭站回提醒(狀態)
    except Exception as e:
        print("領頭站回提醒失敗：", repr(e))
    if 狀態 != 舊狀態:
        try:
            寫設定("alert_state.json", 狀態, sha)
        except Exception as e:
            print("提醒狀態存檔失敗：", repr(e))
    日程 = engine.重要日程(set(代號們), 天數=3)
    if len(日程):
        行們 += ["", "📅 近 3 天日程"] + [f"{r['日期']:%m/%d} {r['類型']} {r['股票'] if r['代號'] else ''} {r['說明'][:40]}".replace("  ", " ")
                                        for _, r in 日程.iterrows()]
    return 行們


def 台幣提醒(狀態):
    """美元兌台幣接近一年高點（台幣最弱）或台幣與外資同步流出入時通知；同一種警示 5 天內只通知一次。"""
    import engine
    import macro
    匯 = engine.讀取匯率()
    if 匯 is None or len(匯) < 30:
        return []
    外資億 = None
    價 = engine.讀取資料庫(最近天數=10)
    if 價 is not None and "foreign" in 價:
        外資億 = (價["foreign"].astype(float) * 價["close"].astype(float)).groupby(價["date"]).sum() / 1e8
    結 = macro.台幣外資(匯, 外資億)
    if not 結 or not 結["警示"]:
        return []
    今 = dt.datetime.now(台北).date()
    記 = 狀態.setdefault("fx", {})
    新 = []
    for w in 結["警示"]:
        鍵 = "high" if "一年高點" in w else ("out" if "流出" in w else "in")
        上次 = 記.get(鍵)
        if 上次 and (今 - dt.date.fromisoformat(上次)).days < 5:
            continue
        記[鍵] = 今.isoformat()
        新.append(w)
    return (["", "💱 台幣與外資"] + 新) if 新 else []


def 領頭站回提醒(狀態):
    """data/leader_groups.csv 的領頭股今天站回月線（前 10 天都在月線下）就通知一次，附同組跟隨股。"""
    import engine
    組 = engine.讀取領頭連動()
    if 組.empty:
        return []
    代們 = set(組["領頭"]) | {c for x in 組["跟隨"] for c in x.split()}
    表 = engine.讀取資料庫(最近天數=60, 代號=list(代們))
    if 表 is None or not len(表):
        return []
    t = 表.rename(columns={"code": "代號", "close": "收盤"})[["代號", "date", "收盤"]]
    行們 = []
    日 = f"{pd.to_datetime(t['date']).max():%Y-%m-%d}"
    for 名, 頭, 跟 in engine.今日領頭站回(組, t):
        鍵 = f"領頭站回_{頭}"
        if 狀態.get(鍵) == 日:
            continue
        狀態[鍵] = 日
        行們 += ["", f"🚩 {名}：領頭股 {頭} 今天站回月線，同組 {跟} 可以留意是否跟上（只是連動觀察，不是買進訊號）"]
    return 行們


def 季線VIX提醒(狀態):
    """股癌 EP712：加權季線保衛戰狀態改變（等站上 → 站上第 N 天 → 站穩／又跌破）、VIX 單日跳升 ≥ 30% 時通知。
    季線狀態只在「燈」改變時通知（第一次執行只記錄）；VIX 同一天只通知一次。"""
    import engine
    行們 = []
    K = engine.讀取指數K線("TAIEX")
    狀 = engine.季線狀態(K)
    if 狀:
        舊 = 狀態.get("季線燈")
        狀態["季線燈"] = 狀["燈"]
        if 舊 and 舊 != 狀["燈"] and 狀["燈"] != "⚪":
            行們 += ["", f"📏 季線保衛戰：{狀['燈']} {狀['狀態']}（季線 {狀['季線']:,.0f}、乖離 {狀['乖離%']:+.1f}%）", 狀["說明"]]
    v = engine.讀取VIX長線()
    for d, 名, 值, 變 in engine.VIX今日觸發(v, 最近天數=1):
        鍵 = f"{d:%Y-%m-%d}"
        if 狀態.get("VIX跳升_最後") == 鍵:
            break
        狀態["VIX跳升_最後"] = 鍵
        f = engine.資料夾 / "sox_long.csv"
        話 = ""
        if f.exists():
            t = pd.read_csv(f, parse_dates=["date"])
            標 = t[t["symbol"] == "^GSPC"].set_index("date")["close"]
            表, _ = engine.VIX跳升統計(v, 標)
            r = 表[表["條件"] == 名]
            if len(r) and r["次數"].iloc[0]:
                r = r.iloc[0]
                話 = f"1994 年來（含這次）{r['次數']:.0f} 次，S&P 500 之後 20 日上漲 {r['20日上漲%']:.0f}%、平均 {r['20日平均%']:+.1f}%；250 日 {r['250日平均%']:+.1f}%"
        行們 += ["", f"😨 {d:%m/%d} {名}：VIX {值:.1f}（單日 {變:+.0f}%）", 話 or "短線常是好買點，但先想清楚是做反彈還是長抱。"]
        break
    return 行們


def 營收新高提醒(代號們, 狀態):
    """庫存、自選股公布月營收就通知（每檔每個月只通知一次），創近 5 年新高的加 🏆。
    月初上個月和上上個月都可能還在公布，兩個月都看。第一次執行只記下已公布的，不通知，免得一次洗版。"""
    import engine
    _, 月份們 = engine.月營收總表()
    初次 = "營收公布_啟用" not in 狀態
    今天 = dt.datetime.now(台北).strftime("%Y-%m-%d")
    行們 = []
    for 月 in 月份們[:2 if dt.datetime.now(台北).day <= 12 else 1]:
        t, _ = engine.月營收總表(月)
        for c in dict.fromkeys(代號們):
            鍵 = f"營收公布_{c}_{月}"
            if c not in t.index or 鍵 in 狀態 or f"營收新高_{c}_{月}" in 狀態:
                continue
            狀態[鍵] = 今天
            if 初次:
                continue
            r = t.loc[c]
            def 幅(v, 低):
                return "—" if pd.isna(v) or 低 else f"{v:+.1f}%"
            新高 = bool(r["五年新高"])
            行們.append(f"{'🏆' if 新高 else '•'} {c} {月[5:]} 月 {r['營收'] / 1e5:,.1f} 億，"
                       f"月增 {幅(r['月增'], r['月增基期低'])}、年增 {幅(r['年增'], r['年增基期低'])}"
                       + ("，近 5 年新高" if 新高 else ""))
    狀態["營收公布_啟用"] = 狀態.get("營收公布_啟用", 今天)
    return (["", "💰 月營收公布（庫存＋自選）"] + 行們) if 行們 else []


def 條件訂閱提醒(狀態, 最多=15):
    """網站「04 選股」訂閱的條件：跟上次比，新符合、剛剔除的股票。第一次只記名單不通知。"""
    import engine
    訂閱, _ = 讀設定("subscriptions.json")
    if not 訂閱:
        return []
    指標 = engine.計算指標(engine.讀取資料庫(最近天數=130))
    最新 = 指標["date"].max()
    今日 = engine.加基本面(指標[指標["date"] == 最新], engine.讀取基本面())
    try:  # 選股條件可能用到預估本益比（網站今日表也有加）
        預 = engine.預估EPS表()
        if 預 is not None:
            今日 = engine.加預估本益比(今日.join(預, on="代號"))
    except Exception as e:
        print("預估 EPS 加入失敗：", repr(e))
    名 = dict(zip(今日["代號"], 今日["名稱"]))
    日 = f"{最新:%Y-%m-%d}"
    行們 = []
    for n, v in 訂閱.items():
        鍵 = f"訂閱_{n}"
        if 狀態.get(鍵, {}).get("日期") == 日:
            continue
        條件 = {k: (tuple(x) if k in ("股價區間", "RSI區間") and isinstance(x, list) else x) for k, x in v.get("條件", {}).items()}
        現 = engine.選股(今日, 條件)["代號"].tolist()
        舊 = 狀態.get(鍵, {}).get("名單")
        狀態[鍵] = {"日期": 日, "名單": 現}
        if 舊 is None:
            continue
        新 = [c for c in 現 if c not in 舊]
        出 = [c for c in 舊 if c not in 現]
        if 新 or 出:
            行們.append(f"【{n}】共 {len(現)} 檔")
            if 新:
                行們.append("　🆕 新符合：" + "、".join(f"{c} {名.get(c, '')}" for c in 新[:最多]) + (f" 等 {len(新)} 檔" if len(新) > 最多 else ""))
            if 出:
                行們.append("　👋 剛剔除：" + "、".join(f"{c} {名.get(c, '')}" for c in 出[:最多]) + (f" 等 {len(出)} 檔" if len(出) > 最多 else ""))
    return (["", "🔔 選股訂閱變動"] + 行們) if 行們 else []


def 預估修正提醒(代號們, 狀態, 門檻=5.0, 最多=15):
    """上傳新一份預估 EPS 快照後，庫存＋自選股的今年預估跟上一份比上修／下修超過 門檻% 就通知（每份快照只通知一次）。"""
    import engine
    t = engine.預估EPS表()
    if t is None or "預估修正%" not in t.columns:
        return []
    日 = f"{pd.Timestamp(t['預估資料日'].iloc[0]):%Y-%m-%d}"
    if 狀態.get("預估修正_日") == 日:
        return []
    狀態["預估修正_日"] = 日
    t = t.reindex([c for c in dict.fromkeys(代號們) if c in t.index])
    修 = t["預估修正%"].dropna()
    下, 上 = 修[修 <= -門檻].sort_values(), 修[修 >= 門檻].sort_values(ascending=False)
    if not len(下) and not len(上):
        return []
    try:
        _, 行情 = 最新行情()
        名表 = dict(zip(行情["code"], 行情["name"]))
    except Exception:
        名表 = {}
    前 = pd.Timestamp(t["前期資料日"].dropna().iloc[0]) if t["前期資料日"].notna().any() else None
    def 行(c, v):
        r = t.loc[c]
        return f"{'🔻' if v < 0 else '🔺'} {c} {名表.get(c, '')} 今年預估 EPS {r['前期預估EPS今年']:.2f} → {r['預估EPS今年']:.2f}（{v:+.1f}%）"
    行們 = ["", f"📐 預估 EPS 修正（庫存＋自選，{前:%m/%d} → {日[5:].replace('-', '/')}）" if 前 else "📐 預估 EPS 修正（庫存＋自選）"]
    行們 += [行(c, v) for c, v in 下.head(最多).items()] + [行(c, v) for c, v in 上.head(最多).items()]
    return 行們


def 跌深融資提醒(狀態, 冷卻天數=30):
    """0050 成分股（跌深榜）剛出現「🧹 融資洗完」就通知，同一檔 30 天內只通知一次；第一次執行只記錄不通知。
    融資約 21:00 才公布，收盤摘要用的是最近一次公布的融資。"""
    import engine
    指標 = engine.計算指標(engine.讀取資料庫(最近天數=300))   # 融資成本要夠長的歷史才估得準
    最新 = 指標["date"].max()
    今日 = engine.加基本面(指標[指標["date"] == 最新], engine.讀取基本面())
    榜, _ = engine.跌深榜(今日)
    初次 = "跌深_啟用" not in 狀態
    今天 = pd.Timestamp(dt.datetime.now(台北).date())
    行們 = []
    for _, r in 榜[榜["融資洗完"].astype(bool)].iterrows():
        鍵 = f"跌深洗完_{r['代號']}"
        if 鍵 in 狀態 and (今天 - pd.Timestamp(狀態[鍵])).days < 冷卻天數:
            continue
        狀態[鍵] = f"{今天:%Y-%m-%d}"
        if not 初次:
            行們.append(f"🧹 {r['代號']} {r['名稱']} 距今年高點 {r['距今年高點']:+.1f}%、融資維持率約 {r['融資維持率']:.0f}%、"
                       f"融資 20 日 {r['融資20日增減']:+.1f}%")
    狀態["跌深_啟用"] = 狀態.get("跌深_啟用", f"{今天:%Y-%m-%d}")
    return (["", "📉 0050 跌深股融資洗完（實測比單純跌深好，仍要設停損）"] + 行們) if 行們 else []


def 大盤融資洗盤提醒(狀態, 門檻=-1.5):
    """大盤融資單日減少超過 1.5%（融資洗盤日）就通知一次，附 5 年回測與融資維持率離 165%／130% 還多遠。
    融資約 21:00 才公布，所以通常隔天的收盤摘要才看得到前一天的洗盤。"""
    import engine
    表 = engine.讀取資料庫(最近天數=6)
    變 = engine.大盤融資變化(表)
    if not len(變):
        return []
    日, v = 變.index[-1], float(變.iloc[-1])
    if v > 門檻 or 狀態.get("融資洗盤_最後") == f"{日:%Y-%m-%d}":
        return []
    狀態["融資洗盤_最後"] = f"{日:%Y-%m-%d}"
    行們 = ["", f"🧹 大盤融資洗盤日 {日:%m/%d}：融資單日 {v:+.2f}%（門檻 {門檻}%）"]
    洗 = engine.讀取大盤融資洗盤() or {}
    for r in 洗.get("洗盤", {}).get("統計", []):
        if r["天數"] == 20 and r.get("次數"):
            行們.append(f"過去 {r['次數']} 次，20 日後上漲 {r['上漲機率%']}%、平均 {r['平均%']:+.1f}%（一般日子 {r['基準平均%']:+.1f}%）")
    try:
        指 = engine.計算指標(engine.讀取資料庫(最近天數=3))
        維 = engine.融資維持率(指)
        K = engine.讀取指數K線("TAIEX")
        if 維 is not None and len(維) and K is not None:
            收 = K.set_index("date")["close"].asof(維.index[-1])
            點們 = engine.維持率警戒點位(float(維.iloc[-1]), float(收))
            if 點們:
                行們.append(f"上市融資維持率約 {維.iloc[-1]:.0f}%（網站估算）；" + "、".join(f"到 {a}% 加權約 {b:,.0f}" for a, b, _ in 點們[:2]))
    except Exception as e:
        print("維持率估算失敗：", repr(e))
    try:
        減 = engine.融資金額減幅(engine.讀取融資金額(), engine.讀取指數K線("TAIEX"))
        if 減 and 減["比例"]:
            行們.append(f"融資金額從 {減['融資高點日']:%m/%d} 高點減 {減['融資減幅%']:+.1f}%，加權同期 {減['指數跌幅%']:+.1f}%（比例 {減['比例']:.0%}）；"
                       "減得比指數多不代表一定反彈，2022 空頭時常常還在跌")
    except Exception as e:
        print("融資金額減幅失敗：", repr(e))
    行們.append("洗盤後偏多但不保證，還是要等止跌訊號、設停損。")
    return 行們


def 斷頭年線提醒():
    """2026-11-22 盤勢文查核：跌破年線、維持率接近歷史底部、第二波斷頭處分日、崩跌期外資連買偏弱。
    併在收盤摘要同一則（不另外推播、不多花額度）；條件都不成立就不寫。"""
    import engine
    維 = None
    try:
        v = engine.融資維持率(engine.計算指標(engine.讀取資料庫(最近天數=3)))
        維 = float(v.iloc[-1]) if v is not None and len(v) else None
    except Exception as e:
        print("維持率估算失敗：", repr(e))
    行們 = engine.斷頭年線摘要(engine.讀取指數K線("TAIEX"), 維)
    return (["", "🧯 斷頭／年線"] + [f"・{x}" for x in 行們]) if 行們 else []


def 集體升降評提醒(狀態):
    """近 3 天 3 家以上券商同方向改目標價（同一檔同方向只通知一次）。"""
    import engine
    報告們 = (讀設定("broker_reports.json")[0] or {}).get("報告", [])
    行們 = []
    for 代, 名, 方向, 家, 名們 in engine.集體升降評(報告們):
        鍵 = f"集體_{代}_{方向}"
        if 狀態.get(鍵) != 家:
            狀態[鍵] = 家
            行們.append(f"{代} {名}：{家} 家{方向}目標價（{名們[:40]}）")
    return ["", "📣 券商集體調整目標價（近 3 天）"] + 行們 if 行們 else []


def 董監轉讓提醒(代號們, 狀態):
    """庫存、自選股的董監大股東申報轉讓（同一筆只通知一次）。"""
    import engine
    轉 = engine.讀取內部人轉讓()
    if 轉 is None or not len(轉):
        return []
    轉 = 轉[(轉["date"] >= 轉["date"].max() - pd.Timedelta(days=3)) & 轉["code"].isin(set(代號們))]
    行們 = []
    for _, x in 轉.iterrows():
        鍵 = f"轉讓_{x['code']}_{x['date']:%Y%m%d}_{x['姓名']}"
        if 狀態.get(鍵):
            continue
        狀態[鍵] = 1
        比 = f"，佔其持股 {x['股數'] / x['持股'] * 100:.0f}%" if x["持股"] else ""
        行們.append(f"{x['code']} {x['身分']} {x['姓名']}：{str(x['方式']).split('(')[0]} {x['股數'] / 1000:,.0f} 張{比}")
    return ["", "🧾 董監申報轉讓（庫存／自選）"] + 行們 if 行們 else []


def 網紅條件提醒(狀態, 天數=30):
    """網紅影片裡看得懂的「如果…就…」條件，從「還沒」變成「成立」時通知一次。"""
    import engine
    import hashlib
    影片們 = (讀設定("influencer_notes.json")[0] or {}).get("影片", [])
    if not 影片們:
        return []
    最新 = engine.讀取資料庫(最近天數=7)
    名表 = {}
    if 最新 is not None and "name" in 最新:
        最新 = 最新[最新["date"] == 最新["date"].max()]
        名表 = dict(zip(最新["name"], 最新["code"]))
    清單 = engine.網紅條件清單(影片們, 天數=天數, 名表=名表)
    代們 = sorted({r["代號"] for r in 清單 if r["代號"] and r["代號"] != "TAIEX"})
    價 = engine.讀取資料庫(最近天數=200, 代號=代們) if 代們 else None
    K加, 匯 = engine.讀取指數K線("TAIEX"), engine.讀取匯率()
    行們 = []
    for r in 清單:
        K = K加 if r["代號"] == "TAIEX" else (價[價["code"] == r["代號"]].sort_values("date")
                                            if 價 is not None and r["代號"] else None)
        狀, 說 = engine.檢查條件(r["條件"], r["標的"] or "", K, 匯, None)
        if not 狀:
            continue
        鍵 = "網紅條件_" + hashlib.md5(f"{r['頻道']}{r['條件']}".encode()).hexdigest()[:10]
        if 狀態.get(鍵) == "未成立" and 狀 == "成立":
            行們.append(f"{r['頻道']}（{r['日期']:%m/%d}）：{r['條件'][:50]}\n  → {說}")
        狀態[鍵] = 狀
    return ["", "🎬 網紅條件成立了"] + 行們[:8] if 行們 else []


def 興櫃承銷提醒(代號們, 狀態):
    """庫存／自選的推薦券商變動，以及所有公司新的申請上市櫃、審議通過重大訊息（同一則只通知一次）。"""
    import engine
    行們 = []
    變 = engine.讀取推薦變動()
    if 變 is not None and len(變):
        近 = 變[(變["date"] >= 變["date"].max() - pd.Timedelta(days=3)) & 變["code"].isin(set(代號們))]
        for _, x in 近.iterrows():
            鍵 = f"推薦_{x['code']}_{x['dealer']}_{x['change']}"
            if not 狀態.get(鍵):
                狀態[鍵] = 1
                行們.append(f"{x['code']} {x.get('name', '')}：{x['dealer']} {x['change']}")
    訊 = engine.讀取重大訊息()
    if 訊 is not None and len(訊):
        近 = 訊[(訊["date"] >= 訊["date"].max() - pd.Timedelta(days=3)) & 訊["subject"].str.contains(engine.掛牌字, na=False)]
        for _, x in 近.tail(8).iterrows():
            鍵 = f"重訊_{x['code']}_{x['date']:%Y%m%d}_{str(x['subject'])[:12]}"
            if not 狀態.get(鍵):
                狀態[鍵] = 1
                行們.append(f"{x['code']} {x['name']}：{str(x['subject'])[:50]}")
    return ["", "🌱 興櫃推薦券商／掛牌消息"] + 行們 if 行們 else []


def 自選重訊提醒(代號們, 狀態, 上限=10):
    """庫存、自選股近 3 天的重大訊息（公開資訊觀測站全部重訊，同一則只通知一次）。"""
    import engine
    訊 = engine.讀取全部重訊(天數=5)
    if 訊 is None or not 代號們:
        return []
    近 = 訊[(訊["date"] >= 訊["date"].max() - pd.Timedelta(days=3)) & 訊["code"].isin(set(代號們))]
    期限 = f"{pd.Timestamp.now() - pd.Timedelta(days=30):%Y%m%d}"
    for k in [k for k in 狀態 if k.startswith("自選重訊_") and k.split("_")[2] < 期限]:
        del 狀態[k]   # 一個月前的不用記了，免得狀態檔越來越大
    行們 = []
    for _, x in 近.sort_values(["date", "time"]).iterrows():
        鍵 = f"自選重訊_{x['code']}_{x['date']:%Y%m%d}_{str(x['subject'])[:12]}"
        if 狀態.get(鍵):
            continue
        狀態[鍵] = 1
        行們.append(f"{x['code']} {x['name']}（{x['date']:%m/%d}）：{str(x['subject'])[:50]}")
    if not 行們:
        return []
    多 = len(行們) - 上限
    return ["", "📢 自選股重大訊息"] + 行們[:上限] + ([f"…還有 {多} 則，到網站個股頁看"] if 多 > 0 else [])


def ETF共識提醒(代號們, 狀態, 門檻=3):
    """最新一天有 門檻 家以上主動式 ETF 一起新增／加碼的股票（每個資料日只通知一次）。"""
    import etf_data
    持股 = etf_data.讀持股(天數=8)
    if 持股.empty:
        return []
    變 = etf_data.每日變化(持股, etf_data.讀資訊())
    if 變.empty:
        return []
    日 = 變["date"].max()
    鍵 = f"ETF共識_{日:%Y%m%d}"
    if 鍵 in 狀態:
        return []
    今 = 變[變["date"] == 日]
    買 = 今[今["type"].isin(["新增", "加碼"])].groupby("code").agg(家數=("etf", "nunique"), 名稱=("name", "first"),
                                                              金額=("adj_amount", "sum"))
    賣 = 今[今["type"].isin(["減碼", "出清"])].groupby("code")["etf"].nunique()
    買["淨家數"] = 買["家數"] - 賣.reindex(買.index).fillna(0)
    共識 = 買[買["家數"] >= 門檻].sort_values(["家數", "金額"], ascending=False).head(8)
    狀態[鍵] = dt.datetime.now(台北).strftime("%Y-%m-%d")
    if 共識.empty:
        return []
    自選 = set(代號們)
    return ["", f"🏦 主動式 ETF 共識加碼（{日:%m/%d}，{門檻} 家以上）"] + [
        f"{'⭐' if c in 自選 else ''}{c} {r['名稱']} {r['家數']:.0f} 家" + (f"（{r['金額'] / 1e8:+.1f} 億）" if pd.notna(r["金額"]) else "")
        for c, r in 共識.iterrows()]


黃金記錄檔 = "golden_log.json"


def 烏賊高分提醒(指標, 分):
    """🏅 黃金組合（總分 ≥ 80 且在強勢類策略名單）＋⭐ 烏賊多方策略 × 高分／分數大增（併入評分摘要，不另外花推播額度）。
    黃金組合每天順便存進 ai-reports 的 golden_log.json，網站用它追蹤「當時真的看到的」名單之後的表現。"""
    import engine
    今 = 指標[指標["date"] == 指標["date"].max()]
    今 = engine.加基本面(今, engine.讀取基本面())
    補 = engine.籌碼補充表(指標)
    for b in (engine.財報體質表(), engine.合約負債表(), engine.預估EPS表()):
        if b is not None:
            補 = 補.join(b, how="outer")
    今 = engine.加預估本益比(engine.加融資佔股本(今.join(補, on="代號")))
    行們 = []
    金 = engine.黃金組合(今, 分)
    if not 金.empty:
        行們 += ["", f"🏅 黃金組合（總分 ≥ 80 ＋ 強勢類策略，{len(金)} 檔）："] + [
            f"{r['代號']} {r['名稱']} {r['收盤']:,.2f}（{r['漲跌幅']:+.2f}%）{r['總分']:.0f} 分，停損 {r['停損價']:,.2f}、停利 {r['停利價1']:,.2f}／{r['停利價2']:,.2f}｜{r['符合策略']}"
            for _, r in 金.head(10).iterrows()] + ["（" + engine.黃金風險提示 + "）"]
        try:
            日 = 指標["date"].max().strftime("%Y-%m-%d")
            記錄, sha = 讀設定(黃金記錄檔)
            記錄 = dict(記錄 or {})
            記錄[日] = {r["代號"]: [r["名稱"], round(float(r["收盤"]), 2), round(float(r["總分"]), 1), r["符合策略"]] for _, r in 金.iterrows()}
            記錄 = {k: 記錄[k] for k in sorted(記錄)[-250:]}
            寫設定(黃金記錄檔, 記錄, sha)
        except Exception as e:
            print("黃金組合記錄失敗：", repr(e))
    累 = engine.評分累計變化(指標[指標["date"] >= 指標["date"].max() - pd.Timedelta(days=20)], engine.讀取基本面(), engine.讀取加權指數())
    表 = engine.烏賊多方高分重疊(今, 分, 累, 略過=("（二）",))   # 條件（二）回測幾乎沒優勢，LINE 不提醒
    表 = 表[~表["代號"].isin(金["代號"])]
    if not 表.empty:
        行們 += ["", f"⭐ 烏賊多方策略 × 高分／分數大增（{len(表)} 檔）："] + [
            f"{r['代號']} {r['名稱']} {r['收盤']:,.2f}（{r['漲跌幅']:+.2f}%）{r['總分']:.0f} 分（{r['原因']}）{r['符合策略']}" for _, r in 表.head(10).iterrows()]
    return 行們


def 評分摘要(持股, 自選們=()):
    """大盤分數、庫存每檔分數、高分榜前 5（規則計分，跟網站「每日評分」頁同一套）。"""
    import engine
    原始 = engine.讀取資料庫(最近天數=260)  # 52 週高點要用到約一年的資料
    指標 = engine.計算指標(原始)
    del 原始
    分, 細, 大 = engine.今昨評分(指標[指標["date"] >= 指標["date"].max() - pd.Timedelta(days=20)],
                           engine.讀取基本面(), engine.讀取加權指數())
    變 = lambda v: "" if pd.isna(v) or v == 0 else f"{符號(v)}{abs(v):.0f}"
    行們 = ["", f"🧮 今日評分（滿分 100，50 為中性）", f"大盤 {大['分數']} 分 {大['看法']} {變(大.get('較昨日'))}".rstrip()]
    if 大.get("崩跌模式"):
        行們.append(f"⚠️ 崩跌模式：加權近 20 日跌 {abs(大['數字'].get('漲20日', 0)):.1f}%，評分「外資連買」加分已由 +10 減半為 "
                  f"+{engine.外資連買崩跌加分}（崩跌期外資連買多是抗跌股，之後未必比較強）")
    if 大.get("盤勢") and 大["盤勢"] != "不明":
        w = engine.盤勢權重(大)
        行們.append(f"🧭 盤勢{大['盤勢']}：評分權重 技術{w['技術'] * 100:.0f}／籌碼{w['籌碼'] * 100:.0f}／基本{w['基本'] * 100:.0f}／市場{w['市場'] * 100:.0f}"
                  + ("（強多頭才計市場面）" if 大["盤勢"] != "強多頭" else "（強多頭：強勢股易續強，市場面佔 20%）"))
    if 持股:
        h = pd.read_csv(io.StringIO(持股), dtype={"代號": str})
        庫 = 分.reindex(h["代號"].str.strip().unique()).dropna(subset=["總分"]).sort_values("總分", ascending=False)
        if len(庫):
            行們.append("💼 庫存：")
            行們 += [f"{r['名稱']} {r['總分']:.1f} {r['看法']} {變(r['較昨日'])}".rstrip() for _, r in 庫.iterrows()]
    庫存們 = pd.read_csv(io.StringIO(持股), dtype={"代號": str})["代號"].str.strip().tolist() if 持股 else []
    大變 = 分.reindex(list(dict.fromkeys(庫存們 + list(自選們)))).dropna(subset=["總分", "較昨日"])
    大變 = 大變[大變["較昨日"].abs() >= 10].sort_values("較昨日")
    if len(大變):
        行們.append("📈 評分大變動（一天 ±10 分以上）：" + "、".join(
            f"{r['名稱']} {r['總分'] - r['較昨日']:.1f}→{r['總分']:.1f}" for _, r in 大變.iterrows()))
    可 = 分[(分["5日均量"] >= 500) & ~分.index.str.startswith("00")]
    新 = 可[(可["總分"] >= 75) & ((可["總分"] - 可["較昨日"].fillna(0)) < 75)].sort_values("總分", ascending=False)
    if len(新):
        行們.append("🆕 新進 75 分以上：" + "、".join(f"{r['名稱']} {r['總分']:.1f}" for _, r in 新.head(15).iterrows()))
    高 = 可.sort_values("總分", ascending=False).head(10)
    行們.append("🔝 高分前 10：" + "、".join(f"{r['名稱']} {r['總分']:.1f}" for _, r in 高.iterrows()))
    try:
        行們 += 烏賊高分提醒(指標, 分)
    except Exception as e:
        print("烏賊高分提醒失敗：", repr(e))
    try:
        行們 += 八十分名單(engine.三步篩選(分, 細)[0], 分, 庫存們, list(自選們), 大.get("日期"),
                       門檻=engine.三步篩選門檻, 標題="🎯 三步篩選名單（總分 ≥ {門檻}＋站上 20 日線）")
    except Exception as e:
        print("三步篩選名單失敗：", repr(e))
    行們.append("（規則計分，僅供參考，非投資建議）")
    return 行們


高分門檻 = 80
高分名單檔 = "score80_list.json"


最多列出 = 20


def 高分名單變化(分, 日期, 存檔, 門檻=高分門檻, 庫存們=(), 自選們=(), 全=None, 價=None, 價說明="收盤", 標題=None):
    """總分 ≥ 門檻 的名單，跟「前一交易日推播的名單」比對新增與剔除。
    存檔 = {"日期", "名單": {代號: [名稱, 總分]}, "前一日": {...}}；同一天重跑時跟「前一日」比，不會把自己當成昨天。
    沒有存檔（第一次跑）就用評分的「較昨日」推算昨天分數。分＝有入選資格的股票，全＝全部（查剔除股現在幾分）。
    價＝{代號: (股價, 漲跌幅%)}，沒給就用評分表的收盤、漲跌幅。回傳 (訊息行們, 新存檔)。"""
    日 = f"{pd.Timestamp(日期):%Y-%m-%d}"
    今 = 分[分["總分"] >= 門檻].sort_values("總分", ascending=False)
    今名單 = {c: [str(r["名稱"]), round(float(r["總分"]), 1)] for c, r in 今.iterrows()}
    前 = None
    if 存檔.get("日期") and 存檔["日期"] < 日:
        前 = 存檔
    elif 存檔.get("日期") == 日 and 存檔.get("前一日"):
        前 = 存檔["前一日"]
    if 前 is not None:
        前名單, 前日 = 前.get("名單", {}), 前.get("日期", "")
    else:   # 第一次：用今昨評分推回昨天的分數
        昨分 = 分["總分"] - 分["較昨日"]
        前名單 = {c: [str(分.at[c, "名稱"]), round(float(v), 1)] for c, v in 昨分.items() if pd.notna(v) and v >= 門檻}
        前日 = ""
    標 = lambda c: ("💼" if c in 庫存們 else "⭐" if c in 自選們 else "")
    新增 = [c for c in 今名單 if c not in 前名單]
    剔除 = sorted((c for c in 前名單 if c not in 今名單), key=lambda c: -前名單[c][1])
    比對 = f"（比 {前日[5:].replace('-', '/')}）" if 前日 else "（比前一交易日）"
    表 = 分 if 全 is None else 全
    價 = dict(價 or {})
    for c in list(今名單) + 剔除:
        if c not in 價 and c in 表.index and "收盤" in 表.columns:
            價[c] = (表.at[c, "收盤"], 表.at[c, "漲跌幅"] if "漲跌幅" in 表.columns else np.nan)
    def 價字(c):
        p, f = 價.get(c, (np.nan, np.nan))
        if pd.isna(p):
            return ""
        return f"｜{p:,.2f}" + (f" {符號(f)}{abs(f):.2f}%" if pd.notna(f) else "")
    行們 = ["", (標題.format(門檻=門檻) if 標題 else f"🏅 {門檻} 分以上") + f" {len(今名單)} 檔（股價：{價說明}）"]
    列 = list(今名單.items())
    # 名單太長時只列前 最多列出 檔（庫存、自選一定列），其餘到網站看，免得 LINE 訊息被切成好幾則
    顯 = [x for i, x in enumerate(列) if i < 最多列出 or x[0] in 庫存們 or x[0] in 自選們]
    行們 += [f"{標(c)}{c} {v[0]} {v[1]:.1f}分{價字(c)}" for c, v in 顯]
    if len(顯) < len(列):
        行們.append(f"…其餘 {len(列) - len(顯)} 檔到網站「07 評分」看")
    行們.append(f"🟢 新增 {len(新增)} 檔{比對}" + ("：" + "、".join(
        f"{標(c)}{今名單[c][0]}" for c in 新增[:最多列出]) + ("…" if len(新增) > 最多列出 else "") if 新增 else ""))
    def 剔(c):
        現 = 表["總分"].get(c)
        return (f"{標(c)}{c} {前名單[c][0]} {前名單[c][1]:.1f}→" + (f"{現:.1f}分" if pd.notna(現) else "無資料")
                + 價字(c))
    行們.append(f"🔴 剔除 {len(剔除)} 檔{比對}" + ("：" if 剔除 else ""))
    行們 += [剔(c) for c in 剔除]
    新存檔 = {"日期": 日, "門檻": 門檻, "名單": 今名單}
    if 前 is not None:
        新存檔["前一日"] = {"日期": 前.get("日期", ""), "名單": 前.get("名單", {})}
    return 行們, 新存檔


def 即時價們(分, 代號們):
    """證交所即時報價（延遲約 5～20 秒；收盤後就是收盤價）→ ({代號: (股價, 漲跌幅%)}, 說明)。抓不到就回空的，改用收盤。"""
    代號們 = list(dict.fromkeys(c for c in 代號們 if c))
    if not 代號們:
        return {}, "收盤"
    try:
        import engine
        市場 = 分["上市櫃"].to_dict() if "上市櫃" in 分.columns else {}
        即 = engine.即時報價(代號們, 市場).dropna(subset=["close"])
    except Exception as e:
        print("即時報價抓不到，改用收盤價：", repr(e))
        return {}, "收盤"
    if 即.empty:
        return {}, "收盤"
    昨 = 即["close"] - 即["change"]
    即 = 即.assign(幅=(即["change"] / 昨 * 100).where(昨 > 0))
    價 = {r["code"]: (r["close"], r["幅"]) for _, r in 即.iterrows()}
    時 = 即["time"].dropna().max() if "time" in 即 else None
    日 = 即["date"].dropna().max() if "date" in 即 else None
    說明 = "即時報價" + (f" {日:%m/%d}" if pd.notna(日) else "") + (f" {str(時)[:5]}" if 時 else "")
    return 價, 說明


def 八十分名單(可, 全, 庫存們, 自選們, 日期, 門檻=高分門檻, 標題=None):
    """收盤摘要的名單（2026-11-22 起傳入三步篩選結果，門檻 75）。存檔記下門檻，換門檻後第一天不跟舊名單比。"""
    存檔, sha = 讀設定(高分名單檔)
    存檔 = 存檔 or {}
    if 存檔.get("門檻") not in (None, 門檻) or (標題 and not 存檔.get("三步")):
        存檔 = {}   # 名單規則改了：改用分數推算昨天，避免把整份舊名單當成「剔除」
    價, 說明 = 即時價們(全, 可.index.tolist() + list(存檔.get("名單", {})))
    行們, 新存檔 = 高分名單變化(可, 日期 if 日期 is not None else dt.date.today(), 存檔,
                       門檻=門檻, 庫存們=set(庫存們), 自選們=set(自選們), 全=全, 價=價, 價說明=說明, 標題=標題)
    if 標題:
        新存檔["三步"] = True
    try:
        寫設定(高分名單檔, 新存檔, sha)
    except Exception as e:
        print("80 分名單存檔失敗（明天會改用分數推算比對）：", repr(e))
    return 行們


def 盤中價位提醒(狀態, 今天):
    """加權、櫃買盤中跌破或站回重要價位（月線、季線、半年線、年線、共振區、黑 K 一半）：
    把即時價當成今天的收盤接在日 K 後面判斷，同一個價位一天只通知一次。"""
    import engine
    try:
        即 = engine.即時報價(["t00", "o00"], {"o00": "上櫃"})
    except Exception as e:
        print("即時指數抓不到：", repr(e))
        return []
    訊息 = []
    for 代, 碼, 名 in (("TAIEX", "t00", "加權"), ("TPEX", "o00", "櫃買")):
        K = engine.讀取指數K線(代)
        r = 即[即["code"] == 碼]
        if K is None or r.empty or pd.isna(r["close"].iloc[0]):
            continue
        r = r.iloc[0]
        if K["date"].iloc[-1].strftime("%Y-%m-%d") == 今天:   # 已經有今天的收盤（理論上盤中不會），不重複
            continue
        今K = pd.DataFrame([{"date": pd.Timestamp(今天), "open": r["close"], "high": r["high"], "low": r["low"],
                            "close": r["close"]}]).fillna(r["close"])
        for 動, 價名, 價 in engine.跌破站回(pd.concat([K, 今K], ignore_index=True)):
            鍵 = f"盤中_{代}_{動}_{價名}"
            if 狀態.get(鍵) != 今天:
                狀態[鍵] = 今天
                訊息.append(f"{'⚠️' if 動 == '跌破' else '✅'} {名}盤中{動}{價名}"
                          + ("" if "共振區" in 價名 else f" {價:,.2f}") + f"（現在 {r['close']:,.2f}，{r['time']}）")
    return 訊息


def 盤中提醒():
    現在 = dt.datetime.now(台北)
    if 現在.weekday() >= 5 or not (dt.time(9, 0) <= 現在.time() <= dt.time(13, 35)):
        print("不在盤中時間，略過")
        return
    今天 = 現在.strftime("%Y-%m-%d")
    狀態, sha = 讀設定("alert_state.json")
    價位訊息 = 盤中價位提醒(狀態, 今天)
    提醒, _ = 讀設定("alerts.json")
    try:
        for c, 停 in 停損們().items():
            提醒.setdefault(c, {})["停損"] = 停
    except Exception as e:
        print("讀停損失敗：", repr(e))
    if not 提醒:
        if 價位訊息:
            推播("📍 大盤盤中關鍵價位\n" + "\n".join(價位訊息), "盤中大盤價位")
            寫設定("alert_state.json", 狀態, sha)
        else:
            print("沒有設定到價提醒，大盤也沒有跌破／站回")
        return
    _, t = 最新行情()
    市場 = dict(zip(t["code"], t.get("market", pd.Series("上市", index=t.index))))
    頻道 = "|".join(f"{'otc' if 市場.get(c) == '上櫃' else 'tse'}_{c}.tw" for c in 提醒)
    r = requests.get("https://mis.twse.com.tw/stock/api/getStockInfo.jsp?json=1&delay=0&ex_ch=" + 頻道,
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    訊息 = []
    for m in r.json().get("msgArray", []):
        c = m.get("c")
        try:
            價 = float(m.get("z"))
        except (TypeError, ValueError):
            try:
                價 = float(str(m.get("b", "")).split("_")[0])
            except ValueError:
                continue
        設 = 提醒.get(c, {})
        for 方向, 條件 in (("上", lambda: 設.get("上") and 價 >= 設["上"]), ("下", lambda: 設.get("下") and 價 <= 設["下"])):
            鍵 = f"{c}_{方向}"
            if 條件() and 狀態.get(鍵) != 今天:
                字 = "漲到" if 方向 == "上" else "跌到"
                訊息.append(f"🔔 {m.get('n', c)} {字} {價:,.2f}（提醒價 {設[方向]:g}）{m.get('t', '')}")
                狀態[鍵] = 今天
        if 設.get("停損") and 價 <= 設["停損"] and 狀態.get(f"{c}_停損") != 今天:
            訊息.append(f"🛑 {m.get('n', c)} 跌破交易日記停損 {設['停損']:g}（現在 {價:,.2f}）{m.get('t', '')}")
            狀態[f"{c}_停損"] = 今天
    類別 = "到價提醒" if 訊息 else "盤中大盤價位"   # 只有大盤價位時算低優先，額度不夠就只在網站顯示
    if 價位訊息:
        訊息 = ["📍 大盤盤中關鍵價位"] + 價位訊息 + ([""] if 訊息 else []) + 訊息
    if 訊息:
        推播("\n".join(訊息), 類別)
        寫設定("alert_state.json", 狀態, sha)
    else:
        print("沒有觸發的提醒")


def _最新檔日(子):
    檔們 = [f.name[:8] for f in (資料夾 / 子).glob("**/*.csv.gz")]
    return pd.Timestamp(max(檔們)).date() if 檔們 else None


def _法人缺漏(天數=8, 比例=0.7):
    """最近幾個籌碼檔，外資有數字的檔數少於其他天中位數的 比例 → 回傳日期清單（mm/dd）。"""
    檔們 = sorted((資料夾 / "chips").glob("*/*.csv.gz"))[-天數:]
    數 = {}
    for f in 檔們:
        try:
            t = pd.read_csv(f, usecols=lambda c: c in ("code", "foreign"))
            數[f.name[:8]] = int(t["foreign"].notna().sum()) if "foreign" in t else 0
        except Exception:
            數[f.name[:8]] = 0
    if len(數) < 3:
        return []
    中 = float(pd.Series(list(數.values())).median())
    return [f"{pd.Timestamp(d):%m/%d}（{n}/{中:.0f} 檔）" for d, n in 數.items() if 中 and n < 中 * 比例]


def 健康檢查():
    """每天更新完檢查一次：今天有開盤卻沒抓到、每週每月資料太久沒更新、網站即時查詢的來源連不上，就 LINE 通知。"""
    import engine
    問題 = []
    今天 = dt.datetime.now(台北).date()
    if os.environ.get("UPDATE_OUTCOME") == "failure":
        問題.append("資料更新程式執行失敗（到 GitHub Actions 看錯誤訊息）")
    # 今天有沒有開盤：問證交所即時行情，加權指數的資料日期是不是今天
    開盤 = None
    最後錯誤 = None
    for 次 in range(3):   # 證交所即時行情偶爾回空白或擋掉（非 JSON），等幾秒重試
        try:
            r = requests.get("https://mis.twse.com.tw/stock/api/getStockInfo.jsp",
                             params={"ex_ch": "tse_t00.tw", "json": 1, "delay": 0},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            開盤 = r.json()["msgArray"][0]["d"] == 今天.strftime("%Y%m%d")
            break
        except Exception as e:
            最後錯誤 = e
            time.sleep(5 * (次 + 1))
    if 開盤 is None:
        print("證交所即時行情連不上，改用股價檔判斷：", repr(最後錯誤))
    價 = _最新檔日("prices")
    if 開盤 is None and 價 == 今天:
        開盤 = True    # 股價檔已經有今天的資料，一定有開盤，即時行情連不上就不用告警
    elif 開盤 is None and 今天.weekday() >= 5:
        開盤 = False   # 週末本來就休市
    elif 開盤 is None:   # 連不上、股價檔也沒有今天：可能是休市日，也可能是來源異常
        問題.append(f"證交所即時行情連不上（{type(最後錯誤).__name__}），股價檔也沒有今天的資料，無法確認今天有沒有開盤")
    print(f"今天 {今天}，{'有' if 開盤 else '沒有' if 開盤 is False else '不確定有沒有'}開盤，股價最新 {價}")
    if 開盤 and 價 != 今天:
        問題.append(f"今天有開盤，但股價資料沒抓到（最新 {價:%m/%d}）")
    籌 = _最新檔日("chips")
    if 價 and (籌 is None or 籌 < 價):
        問題.append(f"三大法人／融資資料落後（最新 {籌:%m/%d}，股價 {價:%m/%d}）" if 籌 else "沒有三大法人／融資資料")

    # 融資約 21:00 才公布，22:23 會補抓；今天以前的籌碼檔還缺融資就是補抓失敗
    缺融 = []
    for f in sorted((資料夾 / "chips").glob("*/*.csv.gz"))[-8:]:
        if pd.Timestamp(f.name[:8]).date() >= 今天:
            continue
        欄 = pd.read_csv(f, nrows=200)
        if "margin" not in 欄.columns or 欄["margin"].notna().sum() < 50:
            缺融.append(f"{pd.Timestamp(f.name[:8]):%m/%d}")
    if 缺融:
        問題.append("融資融券缺漏：" + "、".join(缺融) + "（晚上 22:23 補抓沒成功，可到 Actions 手動跑「補融資融券」）")
    # 三大法人只抓到一部分（例如 11/17 上市法人漏抓，外資只有平常的 4 成）：跟最近幾天比，少於 7 成就報
    缺法 = _法人缺漏()
    if 缺法:
        問題.append("三大法人只抓到一部分：" + "、".join(缺法) + "（晚上「補融資融券」會補上市法人，隔天還在就到 Actions 手動跑）")
    # 券商報告讀不到（例如檔案超過 1MB 時 GitHub 一般格式不給內容）：網站、AI、記分板會全部變成 0 份
    try:
        券, _ = 讀設定("broker_reports.json")
        if os.environ.get("GITHUB_TOKEN") and not (券 or {}).get("報告"):
            問題.append("券商報告讀到 0 份（ai-reports 的 broker_reports.json 讀不到或是空的）")
    except Exception as e:
        問題.append(f"券商報告讀取失敗（{type(e).__name__}）")
    公司 = 資料夾 / "company_profile.csv"
    if 公司.exists():
        更 = pd.read_csv(公司, usecols=["更新日"])["更新日"].dropna()
        # 輪抓是補空缺、每 60 天更新一輪，跑完一輪後最新更新日本來就會停很久；只在最舊的一筆快超過 60 天還沒輪到時才報
        if len(更) and (今天 - pd.Timestamp(更.min()).date()).days > 75:
            問題.append(f"公司介紹資料：最舊一筆更新於 {pd.Timestamp(更.min()):%m/%d}，已超過 75 天沒輪抓")

    def 太舊(名稱, 最新, 容許天數):
        if 最新 is None:
            問題.append(f"{名稱}：沒有資料")
        elif (今天 - 最新).days > 容許天數:
            問題.append(f"{名稱}：最新是 {最新:%Y/%m/%d}，已經 {(今天 - 最新).days} 天沒更新")

    def 讀(檔, 欄):
        f = 資料夾 / 檔
        return pd.read_csv(f, usecols=[欄])[欄].astype(str).max() if f.exists() else None

    太舊("集保股權分散（每週）", _最新檔日("tdcc"), 10)
    # 借券賣出（TWT93U、櫃買 sbl）和融資一樣約 21:00 後才公布，18:17 更新時只會有前一個交易日，
    # 22:23「補融資融券」會補當天的；所以落後一個交易日是正常，落後兩個交易日以上才算抓取失敗
    借 = _最新檔日("sbl")
    交易日們 = sorted({pd.Timestamp(f.name[:8]).date() for f in (資料夾 / "prices").glob("*/*.csv.gz")})
    前一交易日 = 交易日們[-2] if len(交易日們) >= 2 else 價
    if 價 and 借 is None:
        問題.append("沒有借券賣出資料")
    elif 價 and 借 < 前一交易日:
        問題.append(f"借券賣出資料落後（最新 {借:%m/%d}，股價 {價:%m/%d}；晚上 22:23 補抓也沒補到，"
                    "可到 Actions 手動跑「補融資融券」）")
    for 名稱, 檔 in (("融資金額（融資維持率用）", "margin_total.csv"), ("外資台指期未平倉", "futures_oi.csv"),
                     ("外資持股比", "qfii.csv.gz"), ("上市個股當沖", "daytrade.csv.gz"), ("選擇權籌碼", "options_pc.csv")):
        最新 = 讀(檔, "date")
        if 價 and 最新 and (價 - pd.Timestamp(最新).date()).days > 4:
            問題.append(f"{名稱}落後（最新 {pd.Timestamp(最新):%m/%d}，股價 {價:%m/%d}）")
    fx = 讀("fx.csv", "date")
    太舊("美元匯率", fx and pd.Timestamp(fx).date(), 5)
    # 月營收次月 10 日前公布、內部人持股次月 15 日前、季報最晚季後 75～90 天
    營 = 讀("fundamental/revenue.csv", "month")
    太舊("月營收", 營 and (pd.Period(營, "M") + 1).to_timestamp().date(), 45)
    內 = 讀("fundamental/insider.csv", "month")
    太舊("內部人持股", 內 and (pd.Period(內, "M") + 1).to_timestamp().date(), 50)
    季 = 讀("fundamental/eps.csv", "quarter")
    太舊("季報 EPS", 季 and (pd.Period(季, "Q") + 1).to_timestamp().date(), 140)

    # 網站點個股時才即時查的來源
    for 名稱, 查 in (("集保結算所歷史查詢（FLOW、HOLDERS 用）", lambda: engine.集保歷史("2330", 週數=2)),
                   ("公開資訊觀測站內部人查詢（INSIDER 用）", lambda: engine.內部人歷史("2330", 月數=2))):
        try:
            結果 = 查()
            for 次 in range(2):   # 觀測站偶爾回空白或限流，隔一會兒再查一次
                if 結果 is not None and len(結果) > 0:
                    break
                time.sleep(20 * (次 + 1))
                結果 = 查()
            if 結果 is None or len(結果) == 0:
                問題.append(f"{名稱}：查不到資料，網頁格式可能改了")
        except Exception as e:
            問題.append(f"{名稱}：連不上（{type(e).__name__}）")

    try:  # LINE 免費推播額度：照目前速度會超過上限，每個月提醒一次
        額度提醒()
    except Exception as e:
        print("LINE 額度檢查失敗：", repr(e))

    try:
        錯 = 網站錯誤()
    except Exception as e:
        print("網站錯誤紀錄讀取失敗：", repr(e))
        錯 = []
    if 錯:
        推播("🐞 台股觀測實驗室：網站有新的錯誤\n" + "\n".join(f"・{x}" for x in 錯)
             + "\n\n可以把這段訊息貼給 Claude 修。", "網站錯誤")
    if 問題:
        推播("⚠️ 台股觀測實驗室：資料來源異常\n" + "\n".join(f"・{x}" for x in 問題)
             + "\n\n網站其他功能照常，可以到 GitHub Actions 看「更新資料庫」的紀錄。", "資料異常")
    else:
        print("資料來源全部正常")


def 額度提醒(比例=0.8):
    """本月已用超過上限 比例、或照目前速度月底會超過上限時，每月只提醒一次（記在 alert_state.json「額度已提醒」）。"""
    import feedback
    額 = feedback.LINE推播額度()
    if not 額 or not 額.get("上限"):
        return
    今 = dt.datetime.now(台北)
    估 = 額["已用"] / max(今.day, 1) * pd.Timestamp(今.date()).days_in_month
    if 額["已用"] < 額["上限"] * 比例 and 估 <= 額["上限"]:
        return
    狀態, sha = 讀設定("alert_state.json")
    if 狀態.get("額度已提醒") == f"{今:%Y-%m}":
        return
    推播(feedback.額度文字(額) + "\n可以到網站 09 頁「LINE 推播額度」看哪些功能推最多；傳代號查詢的回覆不算額度。\n"
         "已自動開啟節省模式：低優先的通知（新片提醒、盤中大盤價位、ETF 斷線、網站錯誤）改成只在網站顯示，"
         "傳「新片」可以隨時用回覆（不算額度）拿到最新影片清單。", "額度提醒")
    狀態["額度已提醒"] = f"{今:%Y-%m}"
    if os.environ.get("GITHUB_TOKEN"):
        寫設定("alert_state.json", 狀態, sha)


def 網站錯誤():
    """網站 errors.json 裡上次通知之後新發生（或又發生）的錯誤。"""
    紀錄, _ = 讀設定("errors.json")
    if not 紀錄:
        return []
    狀態, sha = 讀設定("alert_state.json")
    已通知 = 狀態.get("網站錯誤已通知", {})
    # 只看最近 4 天內還有發生的錯誤（涵蓋週末）：已經修好、不再發生的舊錯誤，
    # 就算通知紀錄沒存成功（例如沒有 GITHUB_TOKEN），也不會每天重複推播
    界線 = (dt.datetime.now(台北) - dt.timedelta(days=4)).strftime("%Y-%m-%d %H:%M")
    新 = [(k, v) for k, v in 紀錄.items()
         if v.get("次數", 0) > 已通知.get(k, 0) and str(v.get("最近", "")) >= 界線]
    if not 新:
        return []
    狀態["網站錯誤已通知"] = {**已通知, **{k: v["次數"] for k, v in 新}}
    try:
        寫設定("alert_state.json", 狀態, sha)
    except Exception as e:
        print("⚠️ 網站錯誤的通知紀錄存檔失敗，下次可能重複通知：", repr(e))
    return [f"{v['頁面']}：{v['類型']} {v['訊息'][:80]}（{v.get('位置', '')}，共 {v['次數']} 次，最近 {v['最近']}）" for _, v in 新]


def 主動ETF月報(迄):
    """上個月、今年以來，主動式 ETF 對同 beta 組合（台股型＝0050＋正 2）的超額前 3、後 3 名。"""
    import engine
    import etf_perf
    月起 = (迄.replace(day=1) - pd.DateOffset(months=1)).normalize()
    月迄 = 迄.replace(day=1) - pd.Timedelta(days=1)
    年起 = pd.Timestamp(f"{月迄.year}-01-01")
    原始 = engine.讀取資料庫(起日=min(年起, 月起) - pd.Timedelta(days=30))
    指標 = engine.計算指標(原始)
    del 原始
    主 = etf_perf.主動式代號(指標["code"].unique())
    寬 = etf_perf.報酬寬表(指標, 主 + ["0050", etf_perf.正2代號] + sorted(set(etf_perf.基準名) - {"0050"}))
    名 = 指標.drop_duplicates("code", keep="last").set_index("code")["名稱"].str.replace("主動", "", regex=False).to_dict()
    行們 = etf_perf.月報文字(寬, 主, 月起, 月迄, 年起, 名)
    if 行們:
        行們[1] = 行們[1].replace("📊 主動式 ETF", f"📊 主動式 ETF {月起:%m} 月報")
    return 行們


def 週報():
    """這週（最近 5 個交易日）的大盤、庫存、自選股表現，主動式 ETF 一週加減碼，下週日程。"""
    import engine
    檔們 = sorted((資料夾 / "prices").glob("*/*.csv.gz"))[-6:]
    if len(檔們) < 2:
        print("資料不夠，不傳週報")
        return
    讀 = lambda f: pd.read_csv(f, dtype={"code": str}, usecols=["code", "name", "close"]).set_index("code")
    本週, 上週 = 讀(檔們[-1]), 讀(檔們[0])
    起, 迄 = pd.Timestamp(檔們[1].name[:8]), pd.Timestamp(檔們[-1].name[:8])
    週漲 = (本週["close"] / 上週["close"].reindex(本週.index) - 1) * 100
    行們 = [f"🗓 台股週報 {起:%m/%d}～{迄:%m/%d}"]
    指數 = pd.concat(pd.read_csv(f) for f in sorted((資料夾 / "index").glob("*.csv"))[-2:]).drop_duplicates("date")
    指數 = 指數.set_index("date")["close"]
    基 = 指數[指數.index < f"{起:%Y-%m-%d}"]
    if len(基):
        行們.append(f"加權 {指數.iloc[-1]:,.0f}，本週 {(指數.iloc[-1] / 基.iloc[-1] - 1) * 100:+.2f}%")
    上 = 週漲.dropna()
    上 = 上[上.index.str.fullmatch(r"\d{4}")]
    行們.append(f"本週上漲 {(上 > 0).sum()} 檔／下跌 {(上 < 0).sum()} 檔")

    持股 = 持股文字().strip()
    庫存們 = []
    if 持股:
        h = pd.read_csv(io.StringIO(持股), dtype={"代號": str})
        h["代號"] = h["代號"].str.strip()
        h = h.join(本週["close"].rename("今"), on="代號").join(上週["close"].rename("前"), on="代號").dropna(subset=["今", "前"])
        庫存們 = h["代號"].tolist()
        損益 = ((h["今"] - h["前"]) * h["股數"]).sum()
        行們 += ["", f"💼 庫存本週 {損益:+,.0f} 元（{損益 / (h['前'] * h['股數']).sum() * 100:+.2f}%）"]
        g = h.assign(幅=(h["今"] / h["前"] - 1) * 100).groupby("代號")["幅"].first().sort_values(ascending=False)
        行們.append("　" + "、".join(f"{本週.at[c, 'name']} {v:+.1f}%" for c, v in g.items()))

    自選, _ = 讀設定("watchlist.json")
    群們 = {k: v for k, v in 自選.items() if not k.startswith("_")}
    自選們 = list(dict.fromkeys(c for v in 群們.values() for c in v))
    if 自選們:
        行們 += ["", "⭐ 自選股本週"]
        for 群, v in 群們.items():
            幅 = 週漲.reindex(v).dropna()
            if len(幅):
                強 = 幅.sort_values(ascending=False)
                行們.append(f"{群}（平均 {幅.mean():+.1f}%）：" + "、".join(f"{本週.at[c, 'name']} {x:+.1f}%" for c, x in 強.head(8).items()))

    try:  # 投資論點檢查（網站自選股頁寫的論點）
        論 = (自選 or {}).get("_加入紀錄", {})
        論 = {c: v for c, v in 論.items() if c in 自選們}
        文 = engine.論點檢查文字(engine.論點檢查(論))
        if 文:
            行們 += ["", 文]
    except Exception as e:
        print("論點檢查失敗：", repr(e))

    try:
        import etf_data
        變 = etf_data.每日變化(etf_data.讀持股(天數=8), etf_data.讀資訊())
        週 = 變[(變["date"] >= 起) & (變["date"] <= 迄)] if not 變.empty else 變
        if not 週.empty:
            金 = 週.groupby("code").agg(名稱=("name", "first"), 金額=("adj_amount", "sum")).dropna()
            加 = 金.nlargest(5, "金額")
            減 = 金.nsmallest(5, "金額")
            行們 += ["", "🏦 主動式 ETF 本週合計（扣除申贖）",
                    "加碼：" + "、".join(f"{c} {r['名稱']} {r['金額'] / 1e8:+.1f} 億" for c, r in 加.iterrows() if r["金額"] > 0),
                    "減碼：" + "、".join(f"{c} {r['名稱']} {r['金額'] / 1e8:+.1f} 億" for c, r in 減.iterrows() if r["金額"] < 0)]
    except Exception as e:
        print("ETF 週統計失敗：", repr(e))

    if 迄.day <= 7 or os.environ.get("ETF_MONTHLY") == "1":   # 每月第一份週報附上個月主動式 ETF 績效（月報）
        try:
            行們 += 主動ETF月報(迄)
        except Exception as e:
            print("主動式 ETF 月報失敗：", repr(e))

    try:  # F7 AI 自我檢討、F6 推播額度
        import feedback
        行們 += feedback.週報自我檢討(起, 迄)
        額 = feedback.額度文字(feedback.LINE推播額度())
        if 額:
            行們 += ["", 額]
    except Exception as e:
        print("AI 自我檢討失敗：", repr(e))
    if 迄.day <= 7 or os.environ.get("RULE_MONTHLY") == "1":   # F4 每月第一份週報附規則體檢
        try:
            import feedback
            行們 += feedback.規則體檢文字()
        except Exception as e:
            print("規則體檢月報失敗：", repr(e))

    日程 = engine.關注日程(set(庫存們 + 自選們), 天數=9)
    if len(日程):
        行們 += ["", "📅 下週日程"] + [f"{r['日期']:%m/%d} {r['類型']} {r['股票'] if r['代號'] else ''} {r['說明'][:40]}".replace("  ", " ")
                                     for _, r in 日程.iterrows()]
    行們.append("（僅供參考，非投資建議）")
    推播("\n".join(行們), "週報")


def 大盤解讀(模式):
    """AI 大盤解讀：整理網站同一套大盤數據＋即時國際行情，請 AI 寫成白話解讀，存到 ai-reports 分支 briefs.json 並傳 LINE。"""
    import re
    import engine
    設定 = {k: os.environ.get(k, "") for k in ("GEMINI_API_KEY", "GEMINI_MODEL", "ANTHROPIC_API_KEY", "AI_MODEL", "GITHUB_TOKEN") + 免費備援鍵}
    設定 = {k: v for k, v in 設定.items() if v}
    設定["AI_REPO"] = 倉庫
    if not any(設定.get(k) for k in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY") + 免費備援鍵[:2]):
        print("沒有設定 GEMINI_API_KEY 或 ANTHROPIC_API_KEY，略過 AI 大盤解讀")
        return
    現在 = dt.datetime.now(台北)
    if os.environ.get("BRIEF_AUTO") == "1":  # 排程或外部定時觸發：已寫過、或時間太晚就不重複發
        if f"{現在:%Y-%m-%d}_{模式}" in engine.讀取大盤解讀(設定):
            print(f"今天的{模式}解讀已經寫過，略過")
            return
        太晚 = {"盤前": 現在.time() > dt.time(9, 30), "夜盤": 現在.hour < 12}.get(模式, False)
        if 太晚:
            print(f"排程延遲到 {現在:%H:%M} 才執行，{模式}解讀已失去時效，略過")
            return
    if 模式 == "收盤":
        日期, _ = 最新行情()
        if 日期.date() != dt.datetime.now(台北).date():
            print(f"最新資料是 {日期:%m/%d}，今天休市，不寫收盤解讀")
            return
    原始 = engine.讀取資料庫(最近天數=130)
    指標 = engine.計算指標(原始)
    del 原始
    try:
        國際, 期貨 = engine.國際行情(), engine.台指期()
    except Exception as e:
        print("國際行情失敗：", repr(e))
        國際, 期貨 = {}, {}
    摘要 = engine.大盤摘要(指標, engine.讀取加權指數(), 國際, 期貨, 設定)
    報紙 = ""
    if 模式 == "盤前":  # 兩大報頭條＋網站資料對照：給 AI 參考，也附在 LINE 同一則（不多花額度）
        try:
            報紙 = engine.報紙重點文字(engine.報紙重點(), 筆數=10)
        except Exception as e:
            print("兩大報頭條失敗：", repr(e))
        if 報紙:
            摘要 = f"{摘要}\n\n今天經濟日報、工商時報的頭條（↳ 後面是網站資料庫對照，報導數字以資料庫為準）：\n{報紙}"
        try:  # 晨報第三段：庫存與自選股的事件、論點檢查
            摘要 = f"{摘要}\n\n{庫存自選事件文字()}"
        except Exception as e:
            print("庫存自選事件失敗：", repr(e))
        try:  # 12/17：今日／明日事件、美股重點數字（同一則 LINE 附上，不多花額度）
            import daily_extras
            事件LINE, 美股LINE = daily_extras.今明事件文字(), daily_extras.美股重點文字()
            if 美股LINE:
                摘要 = f"{摘要}\n\n{美股LINE}（下面「昨晚」段的數字以這裡為準）"
            if 事件LINE:
                摘要 = f"{摘要}\n\n今天與明天的事件（晨報「今天要看什麼」只能用這裡與庫存自選股的事件）：\n{事件LINE}"
        except Exception as e:
            print("今明事件／美股重點失敗：", repr(e))
    print(摘要)
    內容, 模型 = engine.AI大盤解讀(摘要, 模式, 設定)
    try:
        engine.AI用量紀錄(設定, "大盤解讀")
    except Exception as e:
        print("用量紀錄失敗：", repr(e))
    try:
        engine.儲存大盤解讀(設定, 模式, 內容, 模型)
    except Exception as e:
        print("存檔失敗：", repr(e))
    文字 = 解讀排版(engine.拆解解讀條件(內容)[0])
    if 模式 == "盤前":
        try:
            import daily_extras
            額外 = "\n\n".join(x for x in (daily_extras.今明事件文字(), daily_extras.美股重點文字()) if x)
        except Exception as e:
            print("今明事件／美股重點排版失敗：", repr(e))
            額外 = ""
        if 額外:
            文字 = f"{文字}\n\n━━━━━━━━━━\n{額外}"
    try:
        報紙LINE = engine.報紙重點LINE(engine.報紙重點(), 筆數=10) if 報紙 else ""
    except Exception as e:
        print("兩大報排版失敗：", repr(e))
        報紙LINE = 報紙
    推播(f"🧠 {模式}大盤解讀（{dt.datetime.now(台北):%m/%d %H:%M}）\n\n{文字}" + (f"\n\n{報紙LINE}" if 報紙LINE else ""), "大盤解讀")


def 解讀排版(內容):
    """AI 解讀 Markdown → LINE 手機排版：標題換成圖示＋分隔線、條列用「・」、拿掉粗體符號、壓掉多餘空行。只改排版不改內容。"""
    import re
    圖示 = [("一句話結論", "🎯"), ("昨晚", "🌙"), ("今天要看的條件", "✅"), ("今天要看", "👀"), ("劇本", "🎬"), ("庫存", "📦"), ("自選", "📦"),
          ("風險", "⚠️"), ("收盤對答案", "📝"), ("結論", "🎯"), ("條件", "✅")]
    行們 = []
    for 行 in str(內容).replace("**", "").split("\n"):
        配 = re.match(r"^#+\s*(.+?)\s*$", 行)
        if 配:
            標 = re.sub(r"^[一二三四五六七八九十]+、\s*", "", 配.group(1))
            示 = next((i for k, i in 圖示 if k in 標), "▍")
            行們 += ["", "━━━━━━━━━━", f"{示} {標}"]
            continue
        行 = re.sub(r"^(\s*)[-*•]\s+", lambda m: ("　" if m.group(1) else "") + "・", 行.rstrip())
        行們.append(行)
    文 = "\n".join(行們)
    文 = re.sub(r"\n{3,}", "\n\n", 文).strip()
    return 文[len("━━━━━━━━━━"):].strip() if 文.startswith("━") else 文


def 庫存自選事件文字(天數=3):
    """給晨報 AI 的「庫存與自選股」段：未來 天數 天的法說會／除權息／大事，加上論點打破、到目標價、該複查。"""
    import engine
    代號們 = 關注代號們()
    行們 = ["庫存與自選股（晨報第三段只能用這裡的內容）："]
    日 = engine.關注日程(代號們, 天數)
    日 = 日[日["代號"].astype(str) != ""] if len(日) else 日
    行們 += [f"- {r['日期']:%m/%d} {r['類型']} {r['股票']} {str(r['說明'])[:50]}" for _, r in 日.iterrows()] or ["- 近幾天沒有法說會、除權息或大事"]
    try:
        自選, _ = 讀設定("watchlist.json")
        t = engine.論點檢查((自選 or {}).get("_加入紀錄", {}))
        要 = t[t["狀態"] != "✅ 論點還在"] if len(t) else t
        行們 += [f"- {r['狀態']} {r['代號']} {r['名稱']}：{r['原因']}" for _, r in 要.iterrows()]
    except Exception as e:
        print("論點檢查失敗：", repr(e))
    return "\n".join(行們)


def 報紙查詢():
    """LINE 打「報紙」：用回覆（不算額度）傳經濟日報、工商時報近一天頭條＋網站資料對照。"""
    import engine
    try:
        文字 = engine.報紙重點LINE(engine.報紙重點(), 筆數=15)
    except Exception as e:
        文字 = f"⚠️ 抓不到兩大報頭條：{str(e)[:120]}"
    送出([{"type": "text", "text": t} for t in 切段(文字 or "📰 近一天沒有抓到兩大報頭條。")][:5], "個股查詢")


def 個股查詢(問, 完整=True):
    """LINE 打字查詢：代號或名稱 → 股價、評分、基本面、籌碼、技術、支撐壓力、券商共識、董監轉讓、網紅點名；
    完整=True 再附 AI 分析、PDF 第 1 頁圖片與 PDF 下載連結（約多 1～2 分鐘，第二批訊息）。"""
    import engine
    問 = str(問 or "").strip()
    最新 = engine.讀取資料庫(最近天數=7)
    最新 = 最新[最新["date"] == 最新["date"].max()]
    列 = 最新[(最新["code"] == 問) | (最新["name"] == 問)]
    if not len(列):
        列 = 最新[最新["name"].astype(str).str.contains(問, regex=False)] if 問 else 列
    if not len(列):
        送出([{"type": "text", "text": f"🔍 找不到「{問}」，請輸入股票代號（例如 2330）或完整名稱。"}])
        return
    r = 列.iloc[0]
    代, 名 = str(r["code"]), str(r["name"])
    import line_report
    今, 個股史 = line_report.準備(代)
    即時 = None
    if 今 is not None:   # 盤中（或收盤後到晚上更新前）用證交所即時價，AI 報告與 PDF 也跟著用
        今, 即時 = engine.套用即時價(今, 代, r["date"])
    指標 = 個股史.tail(400) if 個股史 is not None else engine.計算指標(engine.讀取資料庫(最近天數=400, 代號=[代]))
    if 即時:
        行們 = [f"🔍 {代} {名}　{即時}", f"現價 {今['收盤']:,.2f}（{符號(今['漲跌'])}{abs(今['漲跌']):,.2f}，{今['漲跌幅']:+.2f}%）"
              + (f"，本益比 {今['本益比']:.1f}" if pd.notna(今.get("本益比")) and 今["本益比"] > 0 else "")
              + f"\n（籌碼、評分、技術是 {r['date']:%m/%d} 收盤資料）"]
    else:
        行們 = [f"🔍 {代} {名}　{r['date']:%m/%d}", f"收盤 {r['close']:,.2f}（{符號(r['change'])}{abs(r['change']):,.2f}）"
              + (f"，本益比 {r['pe']:.1f}" if pd.notna(r.get("pe")) and r["pe"] > 0 else "")]
    try:
        全 = engine.計算指標(engine.讀取資料庫(最近天數=40))
        分, _, _ = engine.今昨評分(全, engine.讀取基本面(), engine.讀取加權指數())
        if 代 in 分.index:
            行們.append(f"🧮 評分 {分.at[代, '總分']:.1f}　{分.at[代, '看法']}")
    except Exception as e:
        print("評分失敗：", repr(e))
    if 今 is not None:
        try:
            行們 += line_report.重點行們(代, 今, 個股史)
        except Exception as e:
            print("重點失敗：", repr(e))
    K = engine.還原K線(指標)
    if K is not None:
        sr = engine.支撐壓力(K, 量=指標.set_index("date")["成交值億"])
        位 = sr["價位"]
        壓 = 位[位["角色"] == "壓力"].sort_values("價位").head(2)
        撐 = 位[位["角色"] == "支撐"].sort_values("價位", ascending=False).head(2)
        if len(壓):
            行們.append("⬆️ 壓力 " + "、".join(f"{x['價位']:,.2f}（{x['名稱']}）" for _, x in 壓.iterrows()))
        if len(撐):
            行們.append("⬇️ 支撐 " + "、".join(f"{x['價位']:,.2f}（{x['名稱']}）" for _, x in 撐.iterrows()))
    try:
        報告們 = [x for x in (讀設定("broker_reports.json")[0] or {}).get("報告", []) if str(x.get("代號")) == 代]
        字 = engine.共識文字(engine.券商共識(報告們, float(今["收盤"] if 即時 else r["close"])))
        if 字:
            import feedback
            行們.append("🏦 " + 字 + feedback.LINE券商紀錄短句([x.get("券商") for x in 報告們]))
    except Exception as e:
        print("券商共識失敗：", repr(e))
    try:
        行們 += line_report.公司新聞文字(line_report.公司資料(代), line_report.近期新聞(代, 名, 筆數=4))
    except Exception as e:
        print("公司介紹／新聞失敗：", repr(e))
    轉 = engine.讀取內部人轉讓()
    if 轉 is not None:
        近 = 轉[(轉["code"] == 代) & (轉["date"] >= 轉["date"].max() - pd.Timedelta(days=30))]
        if len(近):
            行們.append(f"🧾 近 30 天董監申報轉讓 {len(近)} 筆，共 {近['股數'].sum() / 1000:,.0f} 張")
    try:
        片 = (讀設定("influencer_notes.json")[0] or {}).get("影片", [])
        說 = [(v["頻道"], x["看法"]) for v in 片 for x in v.get("股票", []) if str(x.get("代號")) == 代
             and str(v.get("日期") or "") >= f"{dt.date.today() - dt.timedelta(days=30)}"]
        if 說:
            多 = sum(1 for _, k in 說 if k == "看多")
            import feedback
            行們.append(f"🎬 近 30 天 {len({c for c, _ in 說})} 個頻道提到（看多 {多}、看空 {sum(1 for _, k in 說 if k == '看空')}）"
                      + feedback.LINE網紅記分短句([c for c, _ in 說]))
    except Exception as e:
        print("網紅失敗：", repr(e))
    設定 = {k: os.environ.get(k, "") for k in ("GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_SEARCH", "GITHUB_TOKEN") + 免費備援鍵}
    設定 = {k: v for k, v in 設定.items() if v}
    設定["AI_REPO"] = 倉庫
    要完整 = 完整 and 今 is not None
    行們.append("（規則計分，僅供參考，非投資建議）")
    摘要 = {"type": "text", "text": "\n".join(行們)[:4900]}
    if not 要完整:
        送出([摘要], "個股查詢")
        return
    # 摘要和 AI／PDF 報告等全部做好，用同一次「回覆」送出（回覆不算額度；以前報告分第二批用推播，每查一次就用掉 1 則）
    try:
        報告 = line_report.完整報告(代, 今, 個股史, 設定)
    except Exception as e:
        print("完整報告失敗：", repr(e))
        報告 = [{"type": "text", "text": f"⚠️ {代} {名} 的 AI／PDF 報告產生失敗：{str(e)[:150]}\n可到網站個股頁查看：{line_report.網站}/?s={代}"}]
    送出([摘要] + list(報告)[:4], "個股查詢")


def 新片查詢():
    """LINE 打「新片」：用回覆（不算額度）傳近 2 天還沒整理的影片清單＋整理指令。"""
    import auto_intake
    設 = auto_intake._設定()
    表 = auto_intake.engine.讀取設定檔(設, "intake_seen.json") or {}
    新 = auto_intake.影片清單(設, set(表.get("影片", [])), 天數=2, 略過直播=False, 略過已整理=True)[:40]
    略 = auto_intake.略過數[0]
    if not 新:
        送出([{"type": "text", "text": "🎬 近 2 天沒有還沒整理的新影片。" + (f"（雲端資料夾已整理 {略} 支，已略過）" if 略 else "")}], "新片提醒")
        return
    新.sort(key=lambda v: auto_intake.發布排序.get(v[0], v[3]), reverse=True)
    來源 = auto_intake.engine.讀取設定檔(設, "video_sources.json") or {}
    訊息們 = auto_intake.提醒訊息(新, 來源.get("雲端資料夾") or auto_intake.預設雲端資料夾)
    if 略:
        訊息們[0] = f"（雲端資料夾已整理 {略} 支，已略過）\n" + 訊息們[0]
    送出([{"type": "text", "text": t} for t in 訊息們[:5]], "新片提醒")
    表["已通知"] = sorted(set(表.get("已通知", [])) | {v[0] for v in 新})[-1000:]
    auto_intake.engine.儲存設定檔(設, "intake_seen.json", 表, f"新片查詢 {len(新)} 支")


def 解讀查詢():
    """LINE 打「解讀」：用回覆傳最新一篇 AI 大盤解讀（節省模式沒推播時可以自己拿）。"""
    import re
    import engine
    設定 = {"GITHUB_TOKEN": os.environ.get("GITHUB_TOKEN", ""), "AI_REPO": 倉庫}
    全 = engine.讀取大盤解讀(設定) or {}
    if not 全:
        送出([{"type": "text", "text": "🧠 還沒有 AI 大盤解讀。"}], "大盤解讀")
        return
    鍵 = max(全, key=lambda k: (全[k].get("時間", "") if isinstance(全[k], dict) else "", k))
    篇 = 全[鍵]
    內容 = 篇.get("內容", "") if isinstance(篇, dict) else str(篇)
    文字 = re.sub(r"^#+\s*", "▍", engine.拆解解讀條件(內容)[0], flags=re.M).replace("**", "")
    送出([{"type": "text", "text": t} for t in 切段(f"🧠 {鍵.replace('_', ' ')}大盤解讀\n\n{文字}")][:5], "大盤解讀")


def 額度查詢():
    import feedback
    額 = feedback.LINE推播額度()
    模式 = {"省": "\n目前是節省模式：低優先通知只在網站顯示。", "緊": "\n目前額度很緊：只推重要通知（收盤摘要、到價、停損）。"}.get(節省模式(額), "")
    送出([{"type": "text", "text": (feedback.額度文字(額) or "查不到 LINE 額度") + 模式}], "額度提醒")


def 高分明細查詢(門檻=80):
    """LINE 打「80分以上」（也可打「75分以上」等）：用回覆（不算額度）傳目前總分 ≥ 門檻 的個股明細，
    同時符合烏賊多方策略的排在前面並標註策略名稱。排除 ETF 與 5 日均量 < 500 張的股票（跟收盤摘要的高分榜同口徑）。"""
    import engine
    原始 = engine.讀取資料庫(最近天數=260)
    指標 = engine.計算指標(原始)
    del 原始
    分, 細, 大 = engine.今昨評分(指標[指標["date"] >= 指標["date"].max() - pd.Timedelta(days=20)],
                           engine.讀取基本面(), engine.讀取加權指數())
    可 = 分[(分["5日均量"] >= 500) & ~分.index.astype(str).str.startswith("00")].dropna(subset=["總分"])
    高 = 可[可["總分"] >= 門檻].sort_values("總分", ascending=False)
    日 = 大.get("日期")
    日字 = f"{pd.Timestamp(日):%m/%d}" if 日 is not None else ""
    if 高.empty:
        送出([{"type": "text", "text": f"📊 {日字} 目前沒有總分 ≥ {門檻} 的個股（已排除 ETF 與量太小）。"}], "個股查詢")
        return
    策略們 = {}
    try:
        今 = 指標[指標["date"] == 指標["date"].max()]
        今 = engine.加基本面(今, engine.讀取基本面())
        補 = engine.籌碼補充表(指標)
        for b in (engine.財報體質表(), engine.合約負債表(), engine.預估EPS表()):
            if b is not None:
                補 = 補.join(b, how="outer")
        今 = engine.加預估本益比(engine.加融資佔股本(今.join(補, on="代號")))
        for 名, 設 in engine.烏賊條件.items():
            if 設["方向"] != "多":
                continue
            for 代 in engine.選股(今, dict(設["條件"], 排除ETF=True))["代號"].astype(str):
                策略們.setdefault(代, []).append(名.replace("烏賊", ""))
    except Exception as e:
        print("烏賊策略比對失敗：", repr(e))
    變 = lambda v: "" if pd.isna(v) or round(v) == 0 else f"（{符號(v)}{abs(v):.0f}）"
    def 行(c, r):
        價 = f"｜{r['收盤']:,.2f} {符號(r['漲跌幅'])}{abs(r['漲跌幅']):.2f}%" if pd.notna(r.get("收盤")) and pd.notna(r.get("漲跌幅")) else ""
        return f"{c} {r['名稱']} {r['總分']:.1f}分{變(r.get('較昨日'))}{價}" + (f"\n　　🦑 {'、'.join(策略們[c])}" if c in 策略們 else "")
    烏賊中 = [c for c in 高.index if c in 策略們]
    其他 = [c for c in 高.index if c not in 策略們]
    行們 = [f"📊 {日字} 總分 ≥ {門檻} 的個股 {len(高)} 檔（括號＝較昨日分數變化）"]
    if 烏賊中:
        行們 += ["", f"🦑 同時符合烏賊多方策略 {len(烏賊中)} 檔："] + [行(c, 高.loc[c]) for c in 烏賊中]
    if 其他:
        行們 += ["", f"其他 {len(其他)} 檔："] + [行(c, 高.loc[c]) for c in 其他]
    行們.append("\n（規則計分，僅供參考，非投資建議）")
    段們 = 切段("\n".join(行們))
    if len(段們) > 5:   # LINE 一次回覆最多 5 個訊息框
        段們 = 段們[:5]
        段們[-1] = 段們[-1][:4800] + "\n…名單太長，其餘到網站「07 評分」看"
    送出([{"type": "text", "text": t} for t in 段們], "個股查詢")


def 個股行情表(代號們):
    """LINE 清單用：這些股票最新收盤、漲跌幅、三大法人買賣超（張）、法人 5 日合計、規則總分與較昨日（跟網站每日評分同一套）。"""
    import engine
    原始 = engine.讀取資料庫(最近天數=260)
    指標 = engine.計算指標(原始)
    del 原始
    最新 = 指標["date"].max()
    今 = 指標[指標["date"] == 最新].drop_duplicates("代號").set_index("代號")
    欄 = [c for c in ("收盤", "漲跌幅", "外資買超", "投信買超", "自營買超", "法人買超", "法人5日買超") if c in 今.columns]
    表 = 今.reindex(list(代號們))[欄]
    try:
        分, _, _ = engine.今昨評分(指標[指標["date"] >= 最新 - pd.Timedelta(days=20)], engine.讀取基本面(), engine.讀取加權指數())
        表 = 表.join(分[["總分", "較昨日", "看法"]], how="left")
    except Exception as e:
        print("庫藏股清單評分失敗：", repr(e))
    表.attrs["日期"] = f"{最新:%m/%d}"
    return 表


def 庫藏股查詢():
    """LINE 打「庫藏股」：用回覆（不算額度）傳近 3 個交易日新決議的庫藏股清單，每檔附收盤、漲跌幅、法人、總分。"""
    import engine
    新 = engine.最新庫藏股新決議(3)
    行情 = None
    if not 新.empty:
        try:
            行情 = 個股行情表(新["code"].unique())
        except Exception as e:
            print("庫藏股清單行情失敗：", repr(e))
    文字 = engine.庫藏股新決議文字(新, 行情=行情) or "近 3 個交易日沒有新決議的庫藏股。"
    try:
        文字 += engine.興櫃庫藏股文字(engine.最新興櫃庫藏股(3))
    except Exception as e:
        print("興櫃庫藏股失敗：", repr(e))
    送出([{"type": "text", "text": t} for t in 切段(文字)][:5], "個股查詢")


def 關注代號們():
    """庫存＋自選股的代號（去重、保持順序）。"""
    們 = []
    try:
        持股 = 持股文字().strip()
        if 持股:
            們 += pd.read_csv(io.StringIO(持股), dtype={"代號": str})["代號"].str.strip().tolist()
    except Exception as e:
        print("讀庫存失敗：", repr(e))
    try:
        自選, _ = 讀設定("watchlist.json")
        們 += [c for k, v in (自選 or {}).items() if not k.startswith("_") for c in v]
    except Exception as e:
        print("讀自選股失敗：", repr(e))
    return list(dict.fromkeys(們))


def 行事曆文字(天數=14):
    """未來 天數 天：庫存、自選股的法說會／除權息／大事＋月營收財報期限，再加國內外重要大事（高重要性）。"""
    import engine
    關 = engine.關注日程(關注代號們(), 天數)
    段們 = [engine.日程文字(關, f"📅 庫存、自選股未來 {天數} 天") or f"📅 庫存、自選股未來 {天數} 天沒有法說會、除權息或大事。"]
    try:
        大 = engine.經濟日程(天數=天數)
        大 = 大[(大["重要性"] == "高") & ~大["類別"].isin(["月營收", "財報"])]
        if len(大):
            段們.append("🌐 國內外重要大事\n" + "\n".join(
                f"{r['日期']:%m/%d}（{'一二三四五六日'[r['日期'].weekday()]}）{r['時間']} {r['事件']}".replace("  ", " ")
                for _, r in 大.head(15).iterrows()))
    except Exception as e:
        print("國際行事曆失敗：", repr(e))
    return "\n\n".join(段們)


def 行事曆查詢():
    """LINE 打「行事曆」：用回覆（不算額度）傳未來兩週的事件表。"""
    try:
        文字 = 行事曆文字()
    except Exception as e:
        文字 = f"⚠️ 行事曆暫時讀不到：{str(e)[:120]}"
    送出([{"type": "text", "text": t} for t in 切段(文字)][:5], "個股查詢")


def 庫藏股摘要():
    """收盤摘要用：今天（資料最新交易日）董事會新決議的庫藏股，最多花大的前 5 件，附收盤、漲跌幅、法人、總分。"""
    import engine
    新 = engine.最新庫藏股新決議(1)
    if 新.empty:
        return []
    try:
        行情 = 個股行情表(新["code"].head(5))
    except Exception as e:
        print("庫藏股摘要行情失敗：", repr(e))
        行情 = None
    行們 = ["", f"🛒 今日庫藏股新決議 {len(新)} 件（打「庫藏股」看近 3 日）"]
    for _, r in 新.head(5).iterrows():
        佔 = f"，佔市值 {r['佔市值%']:.1f}%" if pd.notna(r["佔市值%"]) else ""
        行們.append(f"{r['name']} {r['code']} {r['目的']} {r['張數']:,.0f} 張，最多 {r['最多花億']:.2f} 億{佔}")
        if 行情 is not None and r["code"] in 行情.index:
            情 = engine.庫藏股個股行情(行情.loc[r["code"]])
            if 情:
                行們.append(f"　　{情}")
    return 行們


def 題材查詢():
    """LINE 打「題材」：用回覆（不算額度）傳最近的熱門題材（依概念股 5 日平均漲幅排序）＋近 7 日網紅常提到的個股。"""
    import json
    檔們 = sorted((資料夾 / "prices").glob("*/*.csv.gz"))[-21:]
    框 = [pd.read_csv(f, dtype={"code": str}, usecols=["code", "name", "close"]).assign(日=f.name[:8]) for f in 檔們]
    價 = pd.concat(框).pivot_table(index="日", columns="code", values="close")
    名 = pd.concat(框).drop_duplicates("code", keep="last").set_index("code")["name"]
    幅 = pd.DataFrame({"日": 價.iloc[-1] / 價.iloc[-2] - 1, "週": 價.iloc[-1] / 價.iloc[-6] - 1, "月": 價.iloc[-1] / 價.iloc[0] - 1}) * 100
    import engine
    概 = engine.讀取概念()
    列 = []
    for 名稱_, g in 概.groupby("concept"):
        h = 幅.reindex(g["code"]).dropna()
        if len(h) >= 5:
            列.append((名稱_, h, h["週"].mean()))
    列.sort(key=lambda x: -x[2])
    行們 = [f"🔥 近期熱門題材（{價.index[-1][4:6]}/{價.index[-1][6:]} 收盤，依 5 日平均漲幅）"]
    for 名稱_, h, _ in 列[:8]:
        領 = h.sort_values("週", ascending=False).head(3)
        領文 = "、".join(f"{名.get(c, c)}{r['週']:+.0f}%" for c, r in 領.iterrows())
        行們.append(f"■ {名稱_}｜今日{h['日'].mean():+.1f}% 5日{h['週'].mean():+.1f}% 20日{h['月'].mean():+.1f}%（{len(h)}檔）\n　領漲：{領文}")
    try:
        影片 = (json.loads((資料夾.parent / "influencer_notes.json").read_text(encoding="utf-8")) if (資料夾.parent / "influencer_notes.json").exists() else {}).get("影片", [])
    except Exception:
        影片 = []
    if not 影片:
        try:
            影片 = (讀設定("influencer_notes.json")[0] or {}).get("影片", [])
        except Exception:
            影片 = []
    起 = (pd.Timestamp(價.index[-1]) - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
    次 = {}
    for v in 影片:
        if str(v.get("日期", "")) >= 起:
            for x in v.get("股票", []):
                if x.get("代號"):
                    次[x["代號"]] = 次.get(x["代號"], 0) + 1
    if 次:
        前 = sorted(次.items(), key=lambda kv: -kv[1])[:8]
        行們.append("🎬 近 7 日網紅常提：" + "、".join(f"{名.get(c, c)}×{n}" for c, n in 前))
    行們.append("（概念股 5 日平均漲幅只是熱度參考，追熱度回測不可靠）")
    送出([{"type": "text", "text": t} for t in 切段("\n".join(行們))][:5], "個股查詢")


文字指令 = {"題材": 題材查詢, "熱門題材": 題材查詢, "庫藏股": 庫藏股查詢, "新片": 新片查詢, "影片": 新片查詢, "新影片": 新片查詢, "解讀": 解讀查詢, "大盤": 解讀查詢, "額度": 額度查詢, "報紙": 報紙查詢, "兩大報": 報紙查詢, "新聞": 報紙查詢, "行事曆": 行事曆查詢, "日程": 行事曆查詢, "事件": 行事曆查詢}


# ---------- 排程看門狗：該跑的排程沒跑（或被 GitHub 停用）就 LINE 通知 ----------
排程表 = [  # (workflow 檔, 名稱, 台灣時間, 星期幾（0=週一）)
    ("update.yml", "更新資料庫", "18:17", range(0, 5)),
    ("margin.yml", "補融資融券", "22:23", range(0, 5)),
    ("etf.yml", "主動式 ETF 持股", "18:40", range(0, 5)),
    ("brief.yml", "AI 大盤解讀", "08:07", range(0, 5)),
    ("warmup.yml", "網站預熱", "08:20", range(0, 5)),
    ("alert.yml", "盤中到價提醒", "13:45", range(0, 5)),
    ("weekly.yml", "LINE 週報", "10:00", (5,)),
]


def 上次應跑(時刻, 星期們, 現在, 寬限分=90):
    """現在往前推：最近一次「應該已經跑完」的排程時間（台灣時間）。"""
    時, 分 = map(int, 時刻.split(":"))
    截 = 現在 - dt.timedelta(minutes=寬限分)
    d = 截.replace(hour=時, minute=分, second=0, microsecond=0)
    if d > 截:
        d -= dt.timedelta(days=1)
    for _ in range(8):
        if d.weekday() in 星期們:
            return d
        d -= dt.timedelta(days=1)
    return None


def 排程問題(查詢, 現在=None):
    """查詢(檔) → (狀態, 最後成功時間 datetime 或 None)。回傳問題文字清單。"""
    現在 = 現在 or dt.datetime.now(台北)
    問題 = []
    for 檔, 名, 時刻, 星期們 in 排程表:
        try:
            狀態, 最後 = 查詢(檔)
        except Exception as e:
            問題.append(f"{名}：查不到執行紀錄（{type(e).__name__}）")
            continue
        if 狀態 and 狀態 != "active":
            問題.append(f"{名}：排程被 GitHub 停用了（{狀態}），到 Actions 頁面按 Enable workflow")
            continue
        應 = 上次應跑(時刻, 星期們, 現在)
        if 應 and (最後 is None or 最後 < 應 - dt.timedelta(minutes=30)):
            問題.append(f"{名}：{應:%m/%d %H:%M} 那次沒有成功跑完（最後成功 {最後.astimezone(台北):%m/%d %H:%M}）" if 最後
                        else f"{名}：找不到成功紀錄")
    return 問題


def _查排程(檔):
    基 = f"https://api.github.com/repos/{倉庫}/actions/workflows/{檔}"
    狀態 = requests.get(基, headers=_gh標頭(), timeout=15).json().get("state")
    r = requests.get(基 + "/runs", params={"status": "success", "per_page": 1}, headers=_gh標頭(), timeout=15).json()
    跑 = r.get("workflow_runs") or []
    return 狀態, (dt.datetime.fromisoformat(跑[0]["updated_at"].replace("Z", "+00:00")) if 跑 else None)


def 排程檢查():
    問題 = 排程問題(_查排程)
    print("排程檢查：", 問題 or "全部正常")
    if 問題:
        推播("⏰ 台股觀測實驗室：有排程沒有照時間跑\n" + "\n".join(f"・{x}" for x in 問題)
             + "\n\n可以到 GitHub Actions 手動按 Run workflow 補跑。", "資料異常")


if __name__ == "__main__":
    模式 = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if 模式 == "check":
        設 = bool(os.environ.get("SITE_PASSWORD", "").strip())
        包, _ = 讀設定("journal.json")
        日 = 讀日記()
        if not 設:
            結果 = "❌ 還沒有設定 SITE_PASSWORD"
        elif 包 and 包.get("加密") and not 日:
            結果 = "⚠️ 有設定 SITE_PASSWORD，但解不開交易日記，密碼可能跟網站不一樣"
        else:
            庫 = 持股文字().strip().count("\n")
            結果 = f"✅ SITE_PASSWORD 設定正確，讀到網站庫存 {庫} 檔"
        print(結果)
        推播("🔧 設定檢查：" + 結果, "設定測試")
    elif 模式 == "test":
        推播("✅ 台股觀測實驗室：LINE 推播設定成功！之後每個交易日收盤後會傳摘要給你。", "設定測試")
    elif 模式 == "alert":
        盤中提醒()
    elif 模式 == "health":
        健康檢查()
    elif 模式 == "watchdog":
        排程檢查()
    elif 模式 == "weekly":
        週報()
    elif 模式 == "query":
        問 = " ".join(sys.argv[2:]).strip()
        if 問 in 文字指令:
            文字指令[問]()
            sys.exit(0)
        分數指令 = re.fullmatch(r"(\d{2,3})分以上", 問.replace(" ", ""))
        if 分數指令:
            高分明細查詢(int(分數指令.group(1)))
            sys.exit(0)
        簡 = 問.endswith(("快", "簡")) and len(問) > 2   # 「2330快」只要文字摘要，不做 AI 與 PDF
        個股查詢(問[:-1].strip() if 簡 else 問, 完整=not 簡)
    elif 模式 == "flush":
        送出待送()
    elif 模式 == "brief":
        大盤解讀(sys.argv[2] if len(sys.argv) > 2 else "收盤")
    else:
        收盤摘要(強制=模式 == "daily-force")
