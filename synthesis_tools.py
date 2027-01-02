# 網紅綜合報告的六項建議（2027-01-02）：純函式，不碰網路，方便測試
#   1 說法自動對答案（條件追蹤）  2 扣抵關鍵價位卡  3 爆量防守價追蹤
#   4 題材子族群  5 事件日曆（說法提到的日期）  6 EPS 共識偏離
import re

import numpy as np
import pandas as pd


def _收(K):
    """統一欄位：date、close（K 也可能叫 收盤）。"""
    if K is None or not len(K):
        return None
    k = K.copy()
    if "close" not in k.columns and "收盤" in k.columns:
        k = k.rename(columns={"收盤": "close"})
    k["date"] = pd.to_datetime(k["date"])
    return k.sort_values("date").reset_index(drop=True)


# ==================== 1. 說法自動對答案 ====================
均線字 = {"半年線": 120, "年線": 240, "季線": 60, "月線": 20, "週線": 5}
向上動作 = ("站上", "站回", "突破", "收復", "回到", "重返")
守住動作 = ("守住", "守在", "守穩")
向下動作 = ("跌破", "失守", "跌到", "跌回", "下探")
_動作 = "|".join(向上動作 + 守住動作 + 向下動作)
_均名 = "|".join(均線字)
_均線式 = re.compile(rf"({_動作})\s*(?:(\d{{1,3}})\s*(日|週|周|月)\s*(?:均線|線|均)|({_均名}))")
_價位式 = re.compile(rf"({_動作})\s*(\d{{2,6}}(?:\.\d+)?)\s*(點|元|塊)?")
_週期 = {"日": 1, "週": 5, "周": 5, "月": 20}


def _類型(動作):
    return "站上" if 動作 in 向上動作 else "守住" if 動作 in 守住動作 else "跌破"


否定字 = re.compile(r"(沒有|沒|未能|未|不能|不會|無法|不)\s*$")


def 解析條件(文字):
    """一句條件裡第一個看得懂的「動作＋價位或均線」。回傳 dict(動作, 類型, 價位 或 均線天數) 或 None。
    「沒有站上…」「不能守住…」這種否定句、講「個股」泛稱的句子不判斷（標的不明確）。"""
    文 = str(文字 or "")
    if "個股" in 文:
        return None
    最前 = None
    for m in _均線式.finditer(文):
        天 = int(m.group(2)) * _週期[m.group(3)] if m.group(2) else 均線字[m.group(4)]
        最前 = {"動作": m.group(1), "類型": _類型(m.group(1)), "均線天數": 天, "_位置": m.start()}
        break
    for m in _價位式.finditer(文):
        後 = 文[m.end(2):m.end(2) + 2]
        if re.match(r"\s*(日|週|周|月|年|倍|%|％|季)", 後):   # 「站上 20 日線」「跌破 5 週」不是價位
            continue
        if 最前 is None or m.start() < 最前["_位置"]:
            最前 = {"動作": m.group(1), "類型": _類型(m.group(1)), "價位": float(m.group(2)), "_位置": m.start()}
        break
    if 最前 and 否定字.search(文[max(0, 最前["_位置"] - 4):最前["_位置"]]):
        return None
    if 最前:
        最前.pop("_位置", None)
    return 最前


def 條件追蹤(條件, 標的, K, 影片日, 今天=None, 逾期天=30):
    """影片說了一句條件（站上／守住／跌破 某價或某均線），看影片日「之後」的收盤有沒有發生。
    只判斷條件的前半段，後半段（就會漲／跌）不判斷。回傳 dict(類型, 狀態, 日期, 天數, 現價, 依據) 或 None（看不懂或沒資料）。
    狀態：已發生／守住中／失守／尚未發生／逾期未發生。"""
    解 = 解析條件(條件)
    k = _收(K)
    起 = pd.to_datetime(影片日, errors="coerce")
    if 解 is None or k is None or pd.isna(起) or len(k) < 5:
        return None
    收 = k["close"].astype(float)
    現 = float(收.iloc[-1])
    if "價位" in 解:
        線 = pd.Series(解["價位"], index=收.index)
        if not (現 * 0.5 < 解["價位"] < 現 * 2):
            return None
        名 = f"{解['價位']:,.0f}" if 解["價位"] >= 1000 else f"{解['價位']:g}"
    else:
        n = 解["均線天數"]
        if len(收) < n + 1:
            return None
        線 = 收.rolling(n).mean()
        名 = f"{n} 日線"
    後 = (k["date"] > 起)
    if not 後.any():
        return None
    上 = (收 >= 線)[後]
    線後 = 線[後]
    日們 = k.loc[後, "date"]
    有效 = 線後.notna()
    上, 日們 = 上[有效], 日們[有效]
    if not len(上):
        return None
    天數 = len(上)
    今 = pd.Timestamp(今天) if 今天 is not None else k["date"].iloc[-1]
    過了 = (今 - 起).days
    類 = 解["類型"]
    if 類 == "站上":
        中 = 上[上]
        if len(中):
            狀, 日 = "已發生", 日們[中.index[0]]
            依 = f"{日:%m/%d} 收盤站上 {名}"
        else:
            狀, 日 = ("逾期未發生" if 過了 > 逾期天 else "尚未發生"), None
            依 = f"之後 {天數} 個交易日都沒有收在 {名} 之上（現價 {現:,.2f}）"
    elif 類 == "守住":
        破 = ~上
        if 破.any():
            日 = 日們[破[破].index[0]]
            狀, 依 = "失守", f"{日:%m/%d} 收盤跌到 {名} 之下"
        else:
            日 = None
            狀, 依 = "守住中", f"之後 {天數} 個交易日收盤都在 {名} 之上（現價 {現:,.2f}）"
    else:
        破 = ~上
        if 破.any():
            日 = 日們[破[破].index[0]]
            狀, 依 = "已發生", f"{日:%m/%d} 收盤跌破 {名}"
        else:
            日 = None
            狀 = "逾期未發生" if 過了 > 逾期天 else "尚未發生"
            依 = f"之後 {天數} 個交易日都沒有收在 {名} 之下（現價 {現:,.2f}）"
    return {"類型": 類, "動作": 解["動作"], "狀態": 狀, "日期": 日, "天數": 天數, "現價": 現, "依據": 依}


def 條件追蹤表(清單, 取K, 今天=None):
    """清單＝engine.網紅條件清單() 的結果（日期、頻道、條件、代號、標的）；取K(代號) 回傳日 K（date、close）。
    回傳 DataFrame：影片日、頻道、標的、條件、狀態、依據。"""
    列們, 快取 = [], {}
    for r in 清單:
        代 = r.get("代號")
        if not 代:
            continue
        if 代 not in 快取:
            try:
                快取[代] = 取K(代)
            except Exception:
                快取[代] = None
        t = 條件追蹤(r["條件"], r.get("標的"), 快取[代], r["日期"], 今天)
        if t:
            列們.append({"影片日": pd.Timestamp(r["日期"]), "頻道": r.get("頻道"), "標的": r.get("標的") or 代,
                       "條件": r["條件"], "狀態": t["狀態"], "類型": t["類型"], "依據": t["依據"]})
    return pd.DataFrame(列們, columns=["影片日", "頻道", "標的", "條件", "狀態", "類型", "依據"])


def 條件追蹤彙總(表):
    """依頻道數各種狀態幾則。守住中與已發生的站上算「成真」，失守與逾期未發生算「落空」；跌破類只看有沒有發生，不算對錯。"""
    if 表 is None or 表.empty:
        return pd.DataFrame()
    t = 表.copy()
    t["成真"] = ((t["類型"] == "站上") & (t["狀態"] == "已發生")) | ((t["類型"] == "守住") & (t["狀態"] == "守住中"))
    t["落空"] = ((t["類型"] == "站上") & (t["狀態"] == "逾期未發生")) | ((t["類型"] == "守住") & (t["狀態"] == "失守"))
    g = t.groupby("頻道")
    彙 = pd.DataFrame({"則數": g.size(), "成真": g["成真"].sum(), "落空": g["落空"].sum(),
                      "跌破類已發生": g.apply(lambda x: int(((x["類型"] == "跌破") & (x["狀態"] == "已發生")).sum())),
                      "還在等": g.apply(lambda x: int((~(x["成真"] | x["落空"]) & (x["類型"] != "跌破")).sum()))})
    定 = 彙["成真"] + 彙["落空"]
    彙["成真率%"] = (彙["成真"] / 定.replace(0, np.nan) * 100).round(0)
    return 彙.sort_values("則數", ascending=False).astype({"成真": int, "落空": int})


# ==================== 2. 扣抵關鍵價位卡 ====================
def 扣抵價位(K, 均線們=(5, 10, 20, 60, 120, 240), 往後=3):
    """每條均線：今天的均價、明天起連續 往後 天要被扣掉的收盤（扣抵價）、均線是否上揚、現價離明天扣抵價多遠。
    明天收盤高於扣抵價，均線就會往上彎；接下來幾天扣抵價都比現價高（扣高）＝均線不容易翻揚。"""
    k = _收(K)
    if k is None:
        return pd.DataFrame()
    c = k["close"].astype(float).reset_index(drop=True)
    現 = float(c.iloc[-1])
    列們 = []
    for n in 均線們:
        if len(c) < n + 1:
            continue
        均 = float(c.tail(n).mean())
        昨均 = float(c.iloc[-n - 1:-1].mean())
        扣 = [float(v) for v in c.iloc[-n:-n + 往後]]
        高扣 = sum(v > 現 for v in 扣)
        if 現 >= 扣[0]:
            讀 = "現價在明天扣抵價之上，守得住均線就續揚" if 均 >= 昨均 else "現價已高於扣抵價，均線很快會翻揚"
        else:
            讀 = f"要漲 {(扣[0] / 現 - 1) * 100:.1f}% 收到扣抵價以上，均線才會翻揚" if 均 < 昨均 else \
                 f"現價低於扣抵價，均線會轉為下彎（差 {(1 - 現 / 扣[0]) * 100:.1f}%）"
        列們.append({"均線": f"{n} 日線", "天數": n, "均價": round(均, 2), "方向": "↑" if 均 > 昨均 else "↓" if 均 < 昨均 else "→",
                   **{f"扣抵價 T+{i + 1}": round(v, 2) for i, v in enumerate(扣)},
                   "現價距扣抵%": round((現 / 扣[0] - 1) * 100, 1), "扣高天數": f"{高扣}/{len(扣)}", "判讀": 讀})
    return pd.DataFrame(列們)


def 扣抵摘要(表, 名="這檔"):
    """一句話：哪幾條均線明天有機會翻揚、哪幾條扣高。"""
    if 表 is None or 表.empty:
        return ""
    翻 = [r["均線"] for _, r in 表.iterrows() if r["方向"] != "↑" and r["現價距扣抵%"] >= 0]
    壓 = [r["均線"] for _, r in 表.iterrows() if r["方向"] == "↑" and r["現價距扣抵%"] < 0]
    句 = []
    if 翻:
        句.append(f"{'、'.join(翻)}目前下彎或走平，但現價已高於扣抵價，明天收盤只要不低於扣抵價就會翻揚")
    if 壓:
        句.append(f"{'、'.join(壓)}目前上揚，但現價已低於扣抵價，收不回就會轉彎")
    return f"{名}：" + "；".join(句) + "。" if 句 else f"{名}：各條均線方向與扣抵價一致，沒有即將翻轉的。"


# ==================== 3. 爆量防守價追蹤 ====================
def 找爆量(K, 倍數=2.0, 最小漲幅=2.0, 均量天=20):
    """爆量長紅：成交量 ≥ 前 均量天 日均量的 倍數 倍、收紅、漲幅 ≥ 最小漲幅%。K 要有 date、open、high、low、close、volume。
    回傳爆量那幾天的 DataFrame（date、open、high、low、close、volume、量倍、漲幅%）。"""
    k = K.copy()
    k["date"] = pd.to_datetime(k["date"])
    k = k.sort_values("date").reset_index(drop=True)
    均 = k["volume"].astype(float).rolling(均量天, min_periods=10).mean().shift()
    k["量倍"] = (k["volume"] / 均.replace(0, np.nan)).round(2)
    k["漲幅%"] = (k["close"].pct_change() * 100).round(2)
    條件 = (k["量倍"] >= 倍數) & (k["close"] > k["open"]) & (k["漲幅%"] >= 最小漲幅)
    return k[條件]


def 追蹤防守(K, 爆, 防守="低"):
    """一根爆量長紅之後的狀態：防守價＝那天的最低價（防守＝'低'）或高低中點（'中'）；之後收盤跌破就是失守。
    回傳 dict(防守價, 狀態, 失守日, 天數, 現價, 距防守%, 之後最低收)。"""
    k = K.copy()
    k["date"] = pd.to_datetime(k["date"])
    k = k.sort_values("date").reset_index(drop=True)
    價 = float(爆["low"]) if 防守 == "低" else (float(爆["low"]) + float(爆["high"])) / 2
    後 = k[k["date"] > pd.Timestamp(爆["date"])]
    現 = float(k["close"].iloc[-1])
    破 = 後[後["close"] < 價]
    base = {"防守價": 價, "現價": 現, "距防守%": round((現 / 價 - 1) * 100, 1), "天數": len(後),
            "之後最低收": float(後["close"].min()) if len(後) else np.nan}
    if len(破):
        return {**base, "狀態": "已失守", "失守日": 破["date"].iloc[0]}
    return {**base, "狀態": "守住中" if len(後) else "剛爆量", "失守日": pd.NaT}


def 爆量防守追蹤(K, 回看=60, 倍數=2.0, 最小漲幅=2.0):
    """一檔股票（或指數）近 回看 個交易日內所有爆量長紅的防守價追蹤。"""
    if K is None or len(K) < 30 or not {"open", "high", "low", "close", "volume"} <= set(K.columns):
        return pd.DataFrame()
    k = K.sort_values("date").reset_index(drop=True)
    起 = pd.to_datetime(k["date"]).iloc[-回看] if len(k) > 回看 else pd.to_datetime(k["date"]).iloc[0]
    列們 = []
    for _, 爆 in 找爆量(k, 倍數, 最小漲幅).iterrows():
        if 爆["date"] < 起:
            continue
        t = 追蹤防守(k, 爆)
        列們.append({"爆量日": 爆["date"], "量倍": 爆["量倍"], "漲幅%": 爆["漲幅%"], "收盤": float(爆["close"]),
                   "防守價": round(t["防守價"], 2), "狀態": t["狀態"], "失守日": t["失守日"], "現價": round(t["現價"], 2),
                   "距防守%": t["距防守%"]})
    return pd.DataFrame(列們)


def 爆量防守全市場(指標, 回看=20, 倍數=2.0, 最小漲幅=3.0, 最小張數=1000):
    """全市場：近 回看 個交易日內出現爆量長紅的股票，目前防守價（爆量那天最低價）守住還是失守。
    指標＝engine.計算指標 的結果（code、date、open、high、low、收盤、volume）。只列一般股（四位數代號）、量夠大。"""
    需要 = ["代號", "date", "open", "high", "low", "收盤", "volume"]
    if 指標 is None or any(c not in 指標.columns for c in 需要):
        return pd.DataFrame()
    日們 = sorted(指標["date"].unique())
    if len(日們) < 40:
        return pd.DataFrame()
    起 = pd.Timestamp(日們[-回看])
    列們 = []
    個 = 指標[指標["代號"].astype(str).str.fullmatch(r"\d{4}")]
    for 代, h in 個.groupby("代號", sort=False):
        if len(h) < 40 or float(h["volume"].tail(20).mean()) / 1000 < 最小張數 / 4:
            continue
        K = h[["date", "open", "high", "low", "收盤", "volume"]].rename(columns={"收盤": "close"})
        for _, r in 爆量防守追蹤(K, 回看=回看, 倍數=倍數, 最小漲幅=最小漲幅).iterrows():
            if r["爆量日"] >= 起:
                列們.append({"代號": 代, "名稱": h["名稱"].iloc[-1] if "名稱" in h else "", **r.to_dict()})
    return pd.DataFrame(列們)


# ==================== 4. 題材子族群 ====================
def _分群(相關, 群數, 最小=3):
    """把相關係數矩陣的前幾個主要成分當座標，用 k-means（固定起點、不靠亂數）分群，再把不到 最小 檔的小群併進最近的群。
    回傳 list[list[欄位名]]，大群在前。"""
    欄 = list(相關.columns)
    值, 向 = np.linalg.eigh(相關.to_numpy())
    座 = 向[:, -群數:] * np.sqrt(np.clip(值[-群數:], 0, None))   # 主要成分座標（最大的幾個）
    # farthest-point 起點
    中心 = [int(np.argmax((座 ** 2).sum(axis=1)))]
    while len(中心) < 群數:
        距 = np.min([((座 - 座[i]) ** 2).sum(axis=1) for i in 中心], axis=0)
        中心.append(int(np.argmax(距)))
    圓 = 座[中心].copy()
    標 = np.zeros(len(欄), dtype=int)
    for _ in range(50):
        新 = np.argmin([((座 - c) ** 2).sum(axis=1) for c in 圓], axis=0)
        if (新 == 標).all() and _ > 0:
            break
        標 = 新
        for k in range(群數):
            if (標 == k).any():
                圓[k] = 座[標 == k].mean(axis=0)
    群 = {k: [欄[i] for i in np.where(標 == k)[0]] for k in range(群數) if (標 == k).any()}
    while len(群) > 1:   # 小群併進平均相關最高的大群
        小 = min(群, key=lambda k: len(群[k]))
        if len(群[小]) >= 最小:
            break
        其他 = [k for k in 群 if k != 小]
        最近 = max(其他, key=lambda k: float(相關.loc[群[小], 群[k]].to_numpy().mean()))
        群[最近] = 群[最近] + 群.pop(小)
    return sorted(群.values(), key=lambda g: -len(g))


def 題材子族群(指標, 成員們, 回看=60, 最少檔=8, 每群目標=8):
    """一個題材（成員代號清單）的成員，依近 回看 日日報酬的相關性分成幾個子族群，每群算 5／20 日平均漲幅與上漲比例。
    指標＝engine.計算指標 的結果（代號、date、日報酬、5日漲幅、20日漲幅、名稱、成交值億）。
    回傳 (群表, 明細)：群表＝每群一列（子族群、檔數、5日%、20日%、上漲比例%、相對題材20日%、代表股、成員）；明細＝每檔屬於哪一群。
    成員少於 最少檔 檔回傳空表，不硬分。"""
    成員們 = [str(c) for c in dict.fromkeys(成員們)]
    h = 指標[指標["代號"].isin(成員們)]
    if h.empty:
        return pd.DataFrame(), pd.DataFrame()
    日們 = sorted(h["date"].unique())[-回看:]
    寬 = h[h["date"].isin(日們)].pivot_table(index="date", columns="代號", values="日報酬")
    寬 = 寬.loc[:, 寬.notna().sum() >= 回看 * 0.8]
    if 寬.shape[1] < 最少檔:
        return pd.DataFrame(), pd.DataFrame()
    寬 = 寬.sub(寬.mean(axis=1), axis=0)   # 先扣掉題材當天的平均漲跌，剩下的相關才是群與群的差異
    相關 = 寬.corr().fillna(0)
    群數 = int(min(5, max(2, round(寬.shape[1] / 每群目標))))
    群們 = _分群(相關, 群數)
    最新 = h.sort_values("date").groupby("代號").tail(1).set_index("代號")
    總20 = float(最新.loc[寬.columns, "20日漲幅"].mean())
    列們, 細們 = [], []
    群們 = sorted(群們, key=lambda g: -len(g))
    for g in 群們:
        x = 最新.loc[g]
        王 = x["成交值億"].astype(float).idxmax() if "成交值億" in x else g[0]
        名 = f"{王} {x.at[王, '名稱']} 一群"
        列們.append({"子族群": 名, "檔數": len(g), "5日%": round(float(x["5日漲幅"].mean()), 1), "20日%": round(float(x["20日漲幅"].mean()), 1),
                   "上漲比例%": round(float((x["5日漲幅"] > 0).mean() * 100)), "相對題材20日%": round(float(x["20日漲幅"].mean()) - 總20, 1),
                   "群內平均相關": round(float(相關.loc[g, g].to_numpy()[np.triu_indices(len(g), 1)].mean()), 2) if len(g) > 1 else np.nan,
                   "成員": "、".join(f"{c} {x.at[c, '名稱']}" for c in sorted(g, key=lambda c: -float(x.at[c, "成交值億"]) if "成交值億" in x else 0)[:8])})
        for c in g:
            細們.append({"代號": c, "名稱": x.at[c, "名稱"], "子族群": 名, "5日%": x.at[c, "5日漲幅"], "20日%": x.at[c, "20日漲幅"]})
    return pd.DataFrame(列們).sort_values("20日%", ascending=False, ignore_index=True), pd.DataFrame(細們)


# ==================== 5. 事件日曆：說法提到的日期 ====================
事件字 = re.compile(r"財報|法說|升息|降息|利率|FOMC|聯準會|Fed|CPI|PPI|非農|就業|PCE|除息|除權|結算|到期|生效|公告|發布|發表|開幕|開議|會議|聽證|截止|交割|CES|GTC|展會|論壇|登場|停牌|掛牌|上市|生效")
_日期式 = re.compile(r"(?<![\d.])(?:(20\d{2})\s*[年/.-]\s*)?(\d{1,2})\s*[/月]\s*(\d{1,2})\s*(?:日|號|号)?(?![\d%])")


def _子句們(文):
    return [s.strip() for s in re.split(r"[。；;\n]", str(文 or "")) if s.strip()]


def 去除重複事件(新, 已有):
    """新的事件裡，跟已有日曆同一天、事件字（財報、法說、升息…）相同的拿掉，避免同一件事列兩次。"""
    if 已有 is None or not len(已有) or not len(新):
        return 新
    def 重複(r):
        同日 = 已有[已有["日期"] == r["日期"]]
        關 = 事件字.findall(str(r["事件"]))
        return bool(len(同日) and 關 and any(any(k in str(e) for k in 關) for e in 同日["事件"]))
    return 新[~新.apply(重複, axis=1)].reset_index(drop=True)


def 說法事件(影片們, 今天, 天數=30, 已有=None):
    """從影片的「條件」與股票理由裡，抓有日期又有事件關鍵字的句子，變成待確認的日曆事件（不寫人名與頻道）。
    日期只有月日時，年份取影片日所在年份；比影片日早 60 天以上就當成隔年。已有＝日曆 DataFrame（日期、事件），同日同關鍵字不重複。
    回傳欄位同 經濟日程：日期、時間、類別、市場、事件、重要性、說明。"""
    今 = pd.Timestamp(今天).normalize()
    迄 = 今 + pd.Timedelta(days=天數)
    找到 = {}
    for v in 影片們 or []:
        影日 = pd.to_datetime(v.get("日期"), errors="coerce")
        if pd.isna(影日):
            continue
        句們 = list(v.get("條件") or []) + [s for x in v.get("股票") or [] for s in _子句們(x.get("理由"))]
        for 句 in 句們:
            for 子 in re.split(r"[，,]", 句) if len(句) > 70 else [句]:
                關 = 事件字.search(子)
                if not 關 or re.search(r"https?:|\.com|\.tw/|報導標題", 子):
                    continue
                for m in _日期式.finditer(子):
                    年, 月, 日 = m.group(1), int(m.group(2)), int(m.group(3))
                    if not (1 <= 月 <= 12 and 1 <= 日 <= 31):
                        continue
                    try:
                        d = pd.Timestamp(int(年) if 年 else 影日.year, 月, 日)
                    except ValueError:
                        continue
                    if not 年 and d < 影日 - pd.Timedelta(days=60):
                        d = d + pd.DateOffset(years=1)
                    if not (今 <= d <= 迄):
                        continue
                    鍵 = (d, 關.group(0))
                    if 鍵 not in 找到:
                        找到[鍵] = {"日期": d, "時間": "", "類別": "說法提到", "市場": "", "事件": 子[:50],
                                  "重要性": "中", "說明": f"影片 {影日:%m/%d} 提到的日期，未經官方確認"}
    表 = pd.DataFrame(list(找到.values()), columns=["日期", "時間", "類別", "市場", "事件", "重要性", "說明"])
    表 = 去除重複事件(表, 已有)
    return 表.sort_values("日期", ignore_index=True)


def 手動大事(表, 今天, 天數=30):
    """data/manual_events.csv（date、事件、相關、依據）轉成日曆事件，類別「大事」。"""
    if 表 is None or not len(表):
        return pd.DataFrame(columns=["日期", "時間", "類別", "市場", "事件", "重要性", "說明"])
    今 = pd.Timestamp(今天).normalize()
    e = 表.copy()
    e["date"] = pd.to_datetime(e["date"], errors="coerce")
    e = e[(e["date"] >= 今) & (e["date"] <= 今 + pd.Timedelta(days=天數))]
    return pd.DataFrame({"日期": e["date"], "時間": "", "類別": "大事", "市場": "", "事件": e["事件"].str.slice(0, 60),
                        "重要性": "中", "說明": e["相關"].fillna("").str.slice(0, 50)}).reset_index(drop=True)


# ==================== 6. EPS 共識偏離 ====================
已公布字 = re.compile(r"前[一二三四兩]?[季]|上半年|累計|單季|Q[1-4]|第[一二三四]季|去年|前年|\d+\s*年?第?[1-4]季|已賺|已公布|實際")
_數 = r"(\d{1,3}(?:\.\d+)?)"
_EPS式 = re.compile(rf"(?:EPS|每股盈餘|每股稅後|賺進?到?)[^\d。；，,]{{0,8}}?{_數}(?:\s*(?:至|到|~|～|-)\s*{_數})?\s*元")
_估式 = re.compile(rf"(?:全年|今年|明年|明年度|今年度)[^\d。；，,]{{0,4}}?(?:估|預估|預期|預計|有機會|可望|上看)[^\d。；，,]{{0,4}}?{_數}(?:\s*(?:至|到|~|～|-)\s*{_數})?\s*元")


def 抽取EPS說法(理由, 影片年):
    """理由裡講的「預估 EPS」：EPS 出現在已公布字眼（前三季、Q3…）旁邊的不收；全年／今年／明年＋估 ＋ 數字，
    且前一個分句有 EPS、獲利、賺 的也收（排除股利、目標價）。回傳 [{年, 低, 高, 原文}]。"""
    結果 = []
    分句 = [s.strip() for s in re.split(r"[。；，,、]", str(理由 or "")) if s.strip()]
    for i, 句 in enumerate(分句):
        前 = 分句[i - 1] if i else ""
        if re.search(r"股利|殖利|目標價|股價|本益比", 句) and not re.search(r"EPS|每股盈餘", 句):
            continue
        for m in (_EPS式.search(句), _估式.search(句) if (re.search(r"EPS|獲利|賺|每股盈餘", 前) or re.search(r"EPS|每股盈餘", 句)) else None):
            if not m:
                continue
            前文 = 句[:m.start()]
            if "差" in 句[m.start():m.end()]:
                continue
            if 已公布字.search(前文[-8:]) and not re.search(r"全年|今年|明年", 句[m.start():m.end()]):
                continue
            低 = float(m.group(1))
            高 = float(m.group(2)) if m.group(2) else 低
            if 高 < 低:
                低, 高 = 高, 低
            上下 = 前文[-20:] + 句[m.start():m.end()]
            if re.search(r"若|如果|假設|假如|差|相差", 前文[-12:]):
                continue   # 假設句（若 EPS 達…）、比較句（差 1 元）不是預估
            if not re.search(r"全年|今年|明年|後年|20\d\d|11[4-8]\s*年", 上下):
                continue   # 沒講哪一年的 EPS（可能是已公布的單季或累計）不收
            if re.search(r"明年|2027|115年", 上下):
                年 = 影片年 + 1
            elif re.search(r"後年|2028", 上下):
                年 = 影片年 + 2
            else:
                年 = 影片年
            if (低, 高, 年) not in [(x["低"], x["高"], x["年"]) for x in 結果]:
                結果.append({"年": 年, "低": 低, "高": 高, "原文": 句[:40]})
    return 結果


def 共識EPS(預估, 代號, 年):
    """預估＝data/forecast 的一份快照（code、A_年、B_年、Y_年…）。回傳 dict(共識, 來源數, 分歧%) 或 None；共識＝A、B、Y 有值的中位數。"""
    if 預估 is None or not len(預估):
        return None
    t = 預估[預估["code"].astype(str) == str(代號)]
    if t.empty:
        return None
    r = t.iloc[-1]
    值 = [float(r[c]) for c in (f"A_{年}", f"B_{年}", f"Y_{年}") if c in t.columns and pd.notna(r[c])]
    if not 值:
        return None
    中 = float(np.median(值))
    分歧 = (max(值) - min(值)) / abs(中) * 100 if len(值) >= 2 and abs(中) > 0.3 else np.nan
    return {"共識": round(中, 2), "來源數": len(值), "分歧%": round(分歧, 0) if pd.notna(分歧) else np.nan}


def EPS偏離(影片們, 預估, 今天=None, 天數=60, 門檻=15, 名稱表=None, 極端=60):
    """影片理由裡講的預估 EPS，對照網站的共識（A、B、Y 中位數）。說的是區間時，共識落在區間內就算接近。
    偏離% ＝（說的 − 共識）÷｜共識｜；超過 ±門檻% 標偏樂觀／偏悲觀；超過 ±極端% 多半是口徑不同（單季、累計）或字幕聽錯（位數），標「差距極大」要回原影片確認。共識本身分歧超過 30% 時另外標註。
    名稱表＝{代號: 名稱}，影片寫的名稱跟資料庫對不上（Gemini 常配錯代號）就略過。"""
    今 = pd.Timestamp(今天 or pd.Timestamp.today()).normalize()
    列們 = []
    for v in 影片們 or []:
        d = pd.to_datetime(v.get("日期"), errors="coerce")
        if pd.isna(d) or d < 今 - pd.Timedelta(days=天數):
            continue
        for x in v.get("股票") or []:
            代 = str(x.get("代號") or "")
            if not re.fullmatch(r"\d{4}", 代):
                continue
            if 名稱表 and 代 in 名稱表 and x.get("名稱") and str(x["名稱"]).replace("-KY", "") not in 名稱表[代] and 名稱表[代] not in str(x["名稱"]):
                continue
            for 說 in 抽取EPS說法(x.get("理由"), d.year):
                c = 共識EPS(預估, 代, 說["年"])
                if not c:
                    continue
                中 = (說["低"] + 說["高"]) / 2
                if 說["低"] <= c["共識"] <= 說["高"]:
                    差 = 0.0
                else:
                    邊 = 說["低"] if c["共識"] < 說["低"] else 說["高"]
                    差 = (邊 - c["共識"]) / abs(c["共識"]) * 100 if abs(c["共識"]) > 0.3 else np.nan
                if pd.isna(差):
                    continue
                判 = ("差距極大" if abs(差) >= 極端 else "偏樂觀" if 差 >= 門檻 else "偏悲觀" if 差 <= -門檻 else "接近共識")
                列們.append({"影片日": d, "頻道": v.get("頻道"), "代號": 代, "名稱": x.get("名稱"), "年度": 說["年"],
                           "說的EPS": f"{說['低']:g}" + (f"～{說['高']:g}" if 說["高"] != 說["低"] else ""),
                           "共識EPS": c["共識"], "偏離%": round(差, 0), "判讀": 判,
                           "共識分歧%": c["分歧%"], "來源數": c["來源數"], "原文": 說["原文"]})
    return pd.DataFrame(列們, columns=["影片日", "頻道", "代號", "名稱", "年度", "說的EPS", "共識EPS", "偏離%", "判讀", "共識分歧%", "來源數", "原文"])
