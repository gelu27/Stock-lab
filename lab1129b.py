"""2026-11-29 集保大戶增持榜＋低軌衛星 10 檔圖卡查核：
1 每週大戶增持榜（千張以上藍榜、400 張以上紅榜，口徑與常見圖卡相同）＋「兩層是否同步」「當週已漲多少」提醒、
2 增持榜上榜後的追蹤（每週 TOP10 之後 5／10 日相對全體的超額，資料每週自己累積）、
3 產業鏈表的「關鍵數字」「下一個驗證點」（data/chain_notes.csv 新欄位）。
純函式，不碰 streamlit。"""
import numpy as np
import pandas as pd

層名 = {"big1000": "千張以上", "big400": "400 張以上"}


def _股票價(價):
    d = 價[價["code"].astype(str).str.fullmatch(r"[1-9]\d{3}")].copy()
    d["code"] = d["code"].astype(str)
    d["date"] = pd.to_datetime(d["date"])
    return d


def _排除(名稱):
    """創新板（名稱帶 -創）不列入。"""
    return 名稱.astype(str).str.contains("-創", regex=False)


def 增持榜(集保, 價, 層="big1000", 檔數=10, 均量門檻張=500, 週=None):
    """某一週（預設最新一週）大戶持股比例增加最多的股票。
    集保：集保週表()（code、date、big1000、big400，可能有 shares＝集保總股數）；價：每日行情（date, code, name, market, open, close, volume）。
    篩選：上市櫃 4 碼普通股、快照日前 5 個交易日日均量 ≥ 均量門檻張、排除創新板；兩週都有 shares 時，總股數變動（增資、減資、轉換）也排除。
    回傳：代號、名稱、市場、收盤、上週%、本週%、增加、另一層增加、同步、當週漲幅%。"""
    if 集保 is None or not len(集保) or 價 is None or not len(價):
        return pd.DataFrame()
    日們 = sorted(pd.to_datetime(集保["date"]).unique())
    if len(日們) < 2:
        return pd.DataFrame()
    d1 = pd.Timestamp(週) if 週 is not None else 日們[-1]
    if d1 not in 日們 or 日們.index(d1) == 0:
        return pd.DataFrame()
    d0 = 日們[日們.index(d1) - 1]
    集 = 集保.assign(date=pd.to_datetime(集保["date"]), code=集保["code"].astype(str))
    a = 集[集["date"] == d0].drop_duplicates("code").set_index("code")
    b = 集[集["date"] == d1].drop_duplicates("code").set_index("code")
    另 = "big400" if 層 == "big1000" else "big1000"
    x = pd.DataFrame({"上週%": a[層], "本週%": b[層], "另上": a[另], "另本": b[另]}).dropna()
    if "shares" in a.columns and "shares" in b.columns:
        股 = pd.DataFrame({"s0": a["shares"], "s1": b["shares"]}).dropna()
        股 = 股[(股["s0"] > 0) & (股["s1"] > 0)]
        變 = 股.index[(股["s0"] - 股["s1"]).abs() > 0]
        x = x.drop(index=x.index.intersection(變))
    p = _股票價(價)
    交易日 = sorted(p["date"].unique())
    前5 = [t for t in 交易日 if t <= d1][-5:]
    if not 前5:
        return pd.DataFrame()
    量 = p[p["date"].isin(前5)].groupby("code")["volume"].mean() / 1000
    末 = p[p["date"] == 前5[-1]].drop_duplicates("code").set_index("code")
    前 = [t for t in 交易日 if t <= d0]
    起 = p[p["date"] == 前[-1]].drop_duplicates("code").set_index("code")["close"] if 前 else pd.Series(dtype=float)
    x = x[x.index.isin(末.index)]
    x = x[(量.reindex(x.index).fillna(0) >= 均量門檻張).values]
    x = x[~_排除(末.loc[x.index, "name"]).values] if "name" in 末.columns else x
    x["增加"] = x["本週%"] - x["上週%"]
    x["另一層增加"] = x["另本"] - x["另上"]
    x = x.sort_values("增加", ascending=False).head(檔數)
    if x.empty:
        return pd.DataFrame()
    收 = 末.loc[x.index, "close"].astype(float)
    當 = (收 / 起.reindex(x.index) - 1) * 100
    全 = 末["close"].astype(float) / 起.reindex(末.index) - 1
    全均 = float(全.replace([np.inf, -np.inf], np.nan).dropna().mean() * 100) if len(全.dropna()) else 0.0
    out = pd.DataFrame({
        "代號": x.index, "名稱": 末.loc[x.index, "name"].values if "name" in 末.columns else "",
        "市場": 末.loc[x.index, "market"].values if "market" in 末.columns else "",
        "收盤": 收.values, "上週%": x["上週%"].round(2).values, "本週%": x["本週%"].round(2).values,
        "增加": x["增加"].round(2).values, "另一層增加": x["另一層增加"].round(2).values,
        "當週漲幅%": 當.round(1).values, "當週超額%": (當 - 全均).round(1).values})
    out["同步"] = np.where(out["另一層增加"] > 0.3, "✅ 兩層都增",
                         np.where(out["另一層增加"] < -0.3, "⚠️ 另一層減少", "－ 另一層持平"))
    out.attrs.update({"週": d1, "上週": d0, "層": 層})
    return out.reset_index(drop=True)


def 增持榜追蹤(集保, 價, 層="big1000", 檔數=10, 均量門檻張=500, 天數們=(5, 10)):
    """每一週 TOP 檔數 上榜後的表現：快照日後第一個交易日開盤買，持有 N 個交易日，扣掉同週全部符合條件股票的平均（超額）。
    集保資料每週累積一份，週數會自己變多。回傳每週一列：週、檔數、當週超額%、N日超額%、N日勝率%。"""
    if 集保 is None or not len(集保):
        return pd.DataFrame()
    p = _股票價(價)
    O = p.pivot_table(index="date", columns="code", values="open")
    C = p.pivot_table(index="date", columns="code", values="close")
    V = p.pivot_table(index="date", columns="code", values="volume") / 1000
    交易日 = C.index
    日們 = sorted(pd.to_datetime(集保["date"]).unique())
    列們 = []
    for d1 in 日們[1:]:
        榜 = 增持榜(集保, 價, 層, 檔數, 均量門檻張, 週=d1)
        if 榜.empty:
            continue
        後 = 交易日[交易日 > d1]
        前5 = 交易日[交易日 <= d1][-5:]
        if not len(前5):
            continue
        母 = V.loc[前5].mean()
        母 = 母[母 >= 均量門檻張].index
        列 = {"週": pd.Timestamp(d1).strftime("%Y-%m-%d"), "檔數": len(榜), "當週超額%": round(float(榜["當週超額%"].mean()), 1)}
        for n in 天數們:
            if len(後) < n:
                列[f"{n}日超額%"], 列[f"{n}日勝率%"] = np.nan, np.nan
                continue
            r = (C.loc[後[n - 1], 母] / O.loc[後[0], 母] - 1) * 100
            r = r.replace([np.inf, -np.inf], np.nan).dropna()
            超 = (r.reindex(榜["代號"]) - r.mean()).dropna()
            列[f"{n}日超額%"] = round(float(超.mean()), 2) if len(超) else np.nan
            列[f"{n}日勝率%"] = round(float((超 > 0).mean() * 100), 0) if len(超) else np.nan
        列們.append(列)
    return pd.DataFrame(列們)


def 追蹤摘要(追):
    """一句話：已有幾週、平均超額。"""
    if 追 is None or not len(追):
        return "還沒有可以追蹤的週。"
    句 = []
    for n in (5, 10):
        c = f"{n}日超額%"
        if c in 追 and 追[c].notna().any():
            s = 追[c].dropna()
            句.append(f"{n} 日：{len(s)} 週平均 {s.mean():+.2f}%（贏 {int((s > 0).sum())} 週）")
    return "；".join(句) if 句 else "上榜後還沒滿 5 個交易日。"
