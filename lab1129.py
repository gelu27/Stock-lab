"""2026-11-27 網紅摘要建議（11/29 TAi 要求全做）：
1 爆量換手「防守價／突破價」標註、2 紅吞黑＋3 天不破低追蹤、3 資安蹺蹺板回測、
4 手動事件日曆＋AWS 供應鏈事件前後報酬、5 低軌衛星鏈補兩檔（改 data/chain_notes.csv）。
純函式，不碰 streamlit；回測結果由 `python lab1129.py` 寫入 data/lab1129_backtest.json（靜態，要更新需重跑）。"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

資料夾 = Path(__file__).parent / "data"
資安名單 = {"7765": "中華資安", "6690": "安碁資訊", "3029": "零壹", "6416": "瑞祺電通"}
AWS鏈 = {"3661": "世芯-KY", "3665": "貿聯-KY", "6223": "旺矽", "2368": "金像電", "2383": "台光電", "6669": "緯穎"}
# AWS re:Invent 歷年第一天（週一，依公開日程；2026 年日期以官網為準）
AWS歷年 = ["2022-11-28", "2023-11-27", "2024-12-02", "2025-12-01"]


def _股票(價):
    d = 價[價["code"].astype(str).str.fullmatch(r"\d{4}")].copy()
    d["code"] = d["code"].astype(str)
    return d.sort_values(["code", "date"])


def 換手防守價(價, 看幾天=10, 量倍數=1.5, 成交值門檻億=5.0, 最多=40):
    """爆量換手日：成交量 ≥ 前 20 日均量 × 量倍數、成交值夠大，且（長下影線收在上半，或紅吞黑）。
    防守價＝當日最低、突破價＝當日最高。狀態：跌破（之後有收盤低於防守價）／守住／已突破（之後有收盤高於突破價）。
    價：date, code, name, open, high, low, close, volume, value（元）。回傳 DataFrame。"""
    d = _股票(價)
    g = d.groupby("code")
    d["均量20"] = g["volume"].transform(lambda s: s.shift(1).rolling(20, min_periods=15).mean())
    d["昨開"], d["昨收"] = g["open"].shift(1), g["close"].shift(1)
    全距 = (d["high"] - d["low"]).replace(0, np.nan)
    d["下影比"] = (np.minimum(d["open"], d["close"]) - d["low"]) / 全距
    長下影 = (d["下影比"] >= 0.4) & (d["close"] >= (d["high"] + d["low"]) / 2)
    吞 = (d["close"] > d["open"]) & (d["昨收"] < d["昨開"]) & (d["open"] <= d["昨收"]) & (d["close"] >= d["昨開"])
    d["型態"] = np.where(吞 & 長下影, "紅吞黑＋長下影", np.where(吞, "紅吞黑", np.where(長下影, "長下影", "")))
    d["爆量"] = d["volume"] >= d["均量20"] * 量倍數
    d["成交值億"] = d["value"] / 1e8
    事件 = d[d["爆量"] & (d["型態"] != "") & (d["成交值億"] >= 成交值門檻億)]
    最新日 = d["date"].max()
    日們 = sorted(d["date"].unique())
    起 = 日們[-看幾天] if len(日們) >= 看幾天 else 日們[0]
    事件 = 事件[事件["date"] >= 起]
    列 = []
    for r in 事件.itertuples():
        後 = d[(d["code"] == r.code) & (d["date"] > r.date)]
        現 = d[(d["code"] == r.code) & (d["date"] == 最新日)]
        if 現.empty:
            continue
        現價 = float(現["close"].iloc[0])
        if len(後) and (後["close"] < r.low).any():
            狀 = "🔴 跌破防守價"
        elif len(後) and (後["close"] > r.high).any():
            狀 = "🟢 已突破"
        else:
            狀 = "🟡 守住" if len(後) else "⚪ 剛出現"
        列.append({"代號": r.code, "名稱": r.name, "換手日": r.date, "型態": r.型態, "量倍數": r.volume / r.均量20,
                  "防守價": r.low, "突破價": r.high, "現價": 現價, "距防守%": (現價 / r.low - 1) * 100, "狀態": 狀, "成交值億": r.成交值億})
    if not 列:
        return pd.DataFrame()
    return pd.DataFrame(列).sort_values(["換手日", "成交值億"], ascending=False).head(最多).reset_index(drop=True)


def 紅吞黑追蹤(價, 看幾天=8, 成交值門檻億=5.0, 最多=40):
    """最近 看幾天 內出現紅吞黑（前一天黑 K、當天紅 K 開在昨收以下、收在昨開以上）的股票，追蹤 3 天內是否跌破吞噬日最低點。
    狀態：觀察中（x/3 天）／✅ 3 天沒破低／❌ 已破低。"""
    d = _股票(價)
    g = d.groupby("code")
    d["昨開"], d["昨收"] = g["open"].shift(1), g["close"].shift(1)
    d["成交值億"] = d["value"] / 1e8
    吞 = (d["close"] > d["open"]) & (d["昨收"] < d["昨開"]) & (d["open"] <= d["昨收"]) & (d["close"] >= d["昨開"]) & (d["成交值億"] >= 成交值門檻億)
    日們 = sorted(d["date"].unique())
    起 = 日們[-看幾天] if len(日們) >= 看幾天 else 日們[0]
    列 = []
    for r in d[吞 & (d["date"] >= 起)].itertuples():
        後 = d[(d["code"] == r.code) & (d["date"] > r.date)].head(3)
        破 = bool(len(後) and (後["low"] < r.low).any())
        if 破:
            狀 = "❌ 已破低"
        elif len(後) >= 3:
            狀 = "✅ 3 天沒破低"
        else:
            狀 = f"🟡 觀察中（{len(後)}/3 天）"
        現 = d[(d["code"] == r.code)].iloc[-1]
        列.append({"代號": r.code, "名稱": r.name, "吞噬日": r.date, "吞噬日低點": r.low, "現價": float(現["close"]),
                  "距低點%": (float(現["close"]) / r.low - 1) * 100, "狀態": 狀, "成交值億": r.成交值億})
    if not 列:
        return pd.DataFrame()
    return pd.DataFrame(列).sort_values(["吞噬日", "成交值億"], ascending=False).head(最多).reset_index(drop=True)


def 等權報酬(價, 代號們):
    """代號們的每日等權平均報酬（%），index＝date。"""
    d = 價[價["code"].astype(str).isin(代號們)].sort_values(["code", "date"]).copy()
    d["r"] = d.groupby("code")["close"].pct_change() * 100
    return d.groupby("date")["r"].mean().dropna()


def 大盤報酬():
    f = 資料夾 / "index_ohlc.csv"
    x = pd.read_csv(f)
    x = x[x["symbol"] == "TAIEX"].copy()
    x["date"] = pd.to_datetime(x["date"])
    return (x.set_index("date")["close"].pct_change() * 100).dropna()


def 資安蹺蹺板(價, 大盤, 門檻=2.0):
    """資安股（等權）在加權大跌／大漲日的表現，以及大漲日隔天表現。回傳 dict。"""
    r = 等權報酬(價, list(資安名單))
    df = pd.concat({"資安": r, "大盤": 大盤}, axis=1).dropna()
    if len(df) < 60:
        return {}
    跌 = df[df["大盤"] <= -門檻]
    漲 = df[df["大盤"] >= 門檻]
    隔 = df.shift(-1).loc[漲.index].dropna()
    return {"樣本天數": int(len(df)), "起": str(df.index[0].date()), "迄": str(df.index[-1].date()),
            "大盤跌超過": 門檻, "大跌日數": int(len(跌)), "大跌日資安均報酬": round(float(跌["資安"].mean()), 2),
            "大跌日資安勝大盤比": round(float((跌["資安"] > 跌["大盤"]).mean() * 100), 1),
            "大跌日資安上漲比": round(float((跌["資安"] > 0).mean() * 100), 1),
            "大漲日數": int(len(漲)), "大漲日資安均報酬": round(float(漲["資安"].mean()), 2),
            "大漲日資安勝大盤比": round(float((漲["資安"] > 漲["大盤"]).mean() * 100), 1),
            "大漲隔日資安均報酬": round(float(隔["資安"].mean()), 2) if len(隔) else None,
            "大漲隔日大盤均報酬": round(float(隔["大盤"].mean()), 2) if len(隔) else None,
            "全期間資安日均": round(float(df["資安"].mean()), 3), "全期間大盤日均": round(float(df["大盤"].mean()), 3)}


def 事件前後報酬(價, 大盤, 事件日們=AWS歷年, 代號們=None, 前=5, 後=5):
    """每個事件日：前 前 天累計（事件前一日收 vs 前−1 日收）與 後 後 天累計（事件前一日收 → 事件日起第 後 天收），
    對照同期加權。價：個股每日價。回傳 DataFrame。"""
    代號們 = 代號們 or list(AWS鏈)
    收 = 價[價["code"].astype(str).isin(代號們)].pivot_table(index="date", columns="code", values="close")
    大 = (1 + 大盤 / 100).cumprod()
    列 = []
    for s in 事件日們:
        t = pd.Timestamp(s)
        日 = 收.index[收.index < t]
        後日 = 收.index[收.index >= t]
        if len(日) <= 前 or len(後日) < 後:
            continue
        基 = 日[-1]
        前基 = 日[-1 - 前]
        終 = 後日[後 - 1]
        股前 = ((收.loc[基] / 收.loc[前基] - 1) * 100).mean()
        股後 = ((收.loc[終] / 收.loc[基] - 1) * 100).mean()
        盤前 = (大.loc[基] / 大.loc[前基] - 1) * 100 if 基 in 大.index and 前基 in 大.index else np.nan
        盤後 = (大.loc[終] / 大.loc[基] - 1) * 100 if 終 in 大.index and 基 in 大.index else np.nan
        列.append({"事件日": s, "AWS鏈前5日%": round(float(股前), 2), "加權前5日%": round(float(盤前), 2),
                  "AWS鏈後5日%": round(float(股後), 2), "加權後5日%": round(float(盤後), 2)})
    return pd.DataFrame(列)


def 讀事件():
    f = 資料夾 / "manual_events.csv"
    if not f.exists():
        return pd.DataFrame(columns=["date", "事件", "相關", "依據"])
    e = pd.read_csv(f, dtype=str).fillna("")
    e["date"] = pd.to_datetime(e["date"])
    return e.sort_values("date")


def 讀回測():
    f = 資料夾 / "lab1129_backtest.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def main():
    import engine
    價 = engine.讀取資料庫(起日=pd.Timestamp("2021-11-01"), 代號=list(資安名單) + list(AWS鏈))
    大 = 大盤報酬()
    結果 = {"產生日": str(pd.Timestamp.today().date()), "資安蹺蹺板": 資安蹺蹺板(價, 大)}
    事件 = 事件前後報酬(價, 大)
    結果["AWS事件"] = 事件.to_dict("records")
    if len(事件):
        結果["AWS事件平均"] = {c: round(float(事件[c].mean()), 2) for c in 事件.columns if c != "事件日"}
    (資料夾 / "lab1129_backtest.json").write_text(json.dumps(結果, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(結果, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
