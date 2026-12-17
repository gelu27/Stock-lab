"""晨報與個股頁的補充資料（2026-12-17 券商收件建議四項）。
  今明事件文字：LINE 盤前解讀的「今日／明日事件」（來源：手動大事、ETF 事件、美股財報、國際高重要性數據）
  美股重點文字：盤前解讀的美股重點數字（費半、美國公債 10 年期殖利率、VIX…；PMI 等無法自動抓的放 data/us_key_notes.csv）
  報告對照公司說法：個股頁「報告 vs 公司說法」，把公司端說法（company_notes.csv）和近期券商目標價調整放在一起看
全部只讀 data/ 與傳入的清單，不連網。"""
import datetime as dt
from pathlib import Path

import pandas as pd

資料夾 = Path(__file__).resolve().parent / "data"
台北 = dt.timezone(dt.timedelta(hours=8))
星期 = "一二三四五六日"


def _讀(檔, **kw):
    f = 資料夾 / 檔
    return pd.read_csv(f, dtype=str, **kw).fillna("") if f.exists() else pd.DataFrame()


def 今明事件(今天=None):
    """回傳 DataFrame（日期、時間、類別、事件），只含今天與明天（台北時間），依日期時間排序。"""
    今 = pd.Timestamp(今天 or dt.datetime.now(台北).date()).normalize()
    日們 = {今, 今 + pd.Timedelta(days=1)}
    列 = []
    手動 = _讀("manual_events.csv")
    手動文字 = ""
    if len(手動):
        手動["date"] = pd.to_datetime(手動["date"], errors="coerce")
        for _, r in 手動[手動["date"].isin(日們)].iterrows():
            列.append({"日期": r["date"], "時間": "", "類別": "大事", "事件": r["事件"]})
            手動文字 += r["事件"]
    etf = _讀("etf_events.csv")
    if len(etf):
        etf["日期"] = pd.to_datetime(etf["日期"], errors="coerce")
        for _, r in etf[etf["日期"].isin(日們)].iterrows():
            列.append({"日期": r["日期"], "時間": "", "類別": "ETF", "事件": f"{r['代號']} {r['名稱']} {r['事件']}"})
    財報 = _讀("us_earnings.csv")
    if len(財報):
        財報["date"] = pd.to_datetime(財報["date"], errors="coerce")
        for _, r in 財報.iterrows():
            盤後 = r["time"] == "盤後"
            台日 = r["date"] + pd.Timedelta(days=1) if 盤後 else r["date"]   # 美股盤後＝台北隔天清晨
            if 台日 not in 日們 or r["name"] in 手動文字 or r["symbol"] in 手動文字:
                continue   # 手動大事已經寫過（例如美光）就不重複列
            列.append({"日期": 台日, "時間": "清晨" if 盤後 else "", "類別": "美股財報",
                     "事件": f"{r['name']}（{r['symbol']}）財報（美股{r['time'] or '時段未定'}，台北{台日:%m/%d}{'清晨' if 盤後 else ''}看結果）"})
    經濟 = _讀("econ_calendar.csv")
    if len(經濟):
        經濟["date"] = pd.to_datetime(經濟["date"], errors="coerce")
        for _, r in 經濟[(經濟["impact"] == "High") & 經濟["date"].isin(日們) & 經濟["country"].isin(["USD", "CNY", "JPY", "EUR"])
                       & ~經濟["title"].str.contains("Press Conference|Statement|Speaks", regex=True)].iterrows():
            說 = "　".join(x for x in (f"預估 {r['forecast']}" if r["forecast"] else "", f"前值 {r['previous']}" if r["previous"] else "") if x)
            列.append({"日期": r["date"], "時間": r["time"], "類別": "國際數據", "事件": f"{r['country']} {r['title']}" + (f"（{說}）" if 說 else "")})
    表 = pd.DataFrame(列, columns=["日期", "時間", "類別", "事件"])
    return 表.sort_values(["日期", "時間"], ignore_index=True)


def 今明事件文字(今天=None, 最多=8):
    """LINE 與 AI 共用的一段文字；沒有事件回空字串。"""
    今 = pd.Timestamp(今天 or dt.datetime.now(台北).date()).normalize()
    表 = 今明事件(今)
    if 表.empty:
        return ""
    行 = ["📅 今日／明日事件"]
    for 標, 日 in (("今天", 今), ("明天", 今 + pd.Timedelta(days=1))):
        t = 表[表["日期"] == 日].head(最多)
        if t.empty:
            continue
        行.append(f"{標} {日:%m/%d}（{星期[日.weekday()]}）")
        行 += [f"・{(r['時間'] + ' ') if r['時間'] else ''}{r['事件'][:70]}" for _, r in t.iterrows()]
    return "\n".join(行)


美股項目 = (("^SOX", "費城半導體", "點"), ("^IXIC", "那斯達克", "點"), ("^GSPC", "S&P 500", "點"), ("^DJI", "道瓊", "點"),
          ("^TNX", "美國 10 年期公債殖利率", "%"), ("^VIX", "VIX", ""))


def 美股重點(今天=None):
    """回傳 (資料日期, [(名稱, 收盤, 變動, 單位)], [自填數字行])。變動：指數用 %，殖利率用 bp，VIX 用點。"""
    t = _讀("us_daily.csv")
    if t.empty:
        return None, [], []
    t["date"] = pd.to_datetime(t["date"], errors="coerce")
    t["close"] = pd.to_numeric(t["close"], errors="coerce")
    項 = []
    最新 = None
    for 代, 名, 單位 in 美股項目:
        s = t[t["symbol"] == 代].dropna(subset=["close"]).sort_values("date")
        if len(s) < 2:
            continue
        現, 前 = s["close"].iloc[-1], s["close"].iloc[-2]
        最新 = max(最新, s["date"].iloc[-1]) if 最新 is not None else s["date"].iloc[-1]
        變 = (現 - 前) * 100 if 代 == "^TNX" else (現 - 前) if 代 == "^VIX" else (現 / 前 - 1) * 100
        項.append((名, 現, 變, 單位, 代, s["date"].iloc[-1]))
    今 = pd.Timestamp(今天 or dt.datetime.now(台北).date()).normalize()
    自填 = []
    筆 = _讀("us_key_notes.csv")   # date, 項目, 數字, 說明：PMI 等沒有資料源的數字，由收件流程從美股重點整理
    if len(筆):
        筆["date"] = pd.to_datetime(筆["date"], errors="coerce")
        for _, r in 筆[(筆["date"] >= 今 - pd.Timedelta(days=3)) & (筆["date"] <= 今)].iterrows():
            自填.append(f"{r['項目']} {r['數字']}" + (f"（{r['說明']}）" if r["說明"] else ""))
    return 最新, 項, 自填


def 美股重點文字(今天=None):
    最新, 項, 自填 = 美股重點(今天)
    if not 項 and not 自填:
        return ""
    行 = [f"🇺🇸 美股重點數字（{最新:%m/%d} 收盤）" if 最新 is not None else "🇺🇸 美股重點數字"]
    for 名, 現, 變, 單位, 代, _ in 項:
        if 代 == "^TNX":
            行.append(f"・{名} {現:.3f}%（{變:+.1f} bp）")
        elif 代 == "^VIX":
            行.append(f"・{名} {現:.2f}（{變:+.2f}）")
        else:
            行.append(f"・{名} {現:,.0f}（{變:+.2f}%）")
    行 += [f"・{x}" for x in 自填]
    return "\n".join(行)


def 報告對照公司說法(代號, 報告們, 筆記表, 今天=None, 報告天數=14, 筆記天數=90):
    """個股頁用。筆記表＝engine.讀取個股筆記(代號)；報告們＝這檔的券商報告清單。
    回傳 dict(公司說法=[(日期, 來源, 重點, 驗證點)], 報告=dict(家數, 上修, 下修, 無前次, 中位數, 下修明細, 日期範圍), 提示=str)；兩邊都沒有回 None。"""
    import engine
    今 = pd.Timestamp(今天 or dt.datetime.now(台北).date()).normalize()
    公司 = []
    if 筆記表 is not None and len(筆記表):
        for _, r in 筆記表.iterrows():
            d = pd.to_datetime(r["日期"], errors="coerce")
            if pd.notna(d) and (今 - d).days <= 筆記天數:
                公司.append((r["日期"], r["來源"], r["重點"], r.get("驗證點", "")))
    表 = engine.券商報告表(報告們) if 報告們 else pd.DataFrame()
    報 = None
    if len(表):
        近 = 表[(表["日期"] >= 今 - pd.Timedelta(days=報告天數)) & (表["日期"] <= 今)]
        if len(近):
            最新 = 近.sort_values("日期").groupby(近["券商"].astype(str).str[:2]).tail(1)   # 同券商（前兩字）只取最新一份
            下 = 最新[最新["目標價修正"] == "下修"]
            報 = {"家數": len(最新), "上修": int((最新["目標價修正"] == "上修").sum()), "下修": len(下),
                "無前次": int((~最新["目標價修正"].isin(["上修", "下修", "持平"])).sum()),
                "中位數": float(最新["目標價"].median()) if 最新["目標價"].notna().any() else None,
                "下修明細": [f"{r['券商']} {r['前次目標價']:g}→{r['目標價']:g}" for _, r in 下.iterrows() if pd.notna(r["前次目標價"]) and pd.notna(r["目標價"])],
                "日期範圍": f"{最新['日期'].min():%m/%d}～{最新['日期'].max():%m/%d}"}
    if not 公司 and not 報:
        return None
    提示 = ""
    if 公司 and 報 and 報["下修"] >= 2 and 報["下修"] * 2 >= max(1, 報["家數"] - 報["無前次"]):
        提示 = (f"公司端的說法和券商的調整方向不同步：近 {報告天數} 天 {報['家數']} 家券商中 {報['下修']} 家下修目標價。"
              "先看是「降本益比倍數」還是「下修獲利」（04 券商報告的目標價拆解），再對照左邊的驗證點，不要只看其中一邊。")
    return {"公司說法": 公司, "報告": 報, "提示": 提示}
