# 自動更新資料庫：從臺灣證券交易所（上市）與櫃買中心（上櫃、興櫃）下載資料，存進 data/ 資料夾
# 由 GitHub Actions 每天收盤後自動執行，也可以手動執行：
#   python update_data.py                              （補到最新，近 5 年內缺的都會補）
#   python update_data.py --start 2022-01-01 --end 2022-12-31   （只抓某段期間，給分段下載用）
#
# 資料夾結構
#   data/prices/2026-10/20261022.csv.gz   每日行情（上市＋上櫃，含 ETF）、本益比、殖利率、淨值比
#   data/chips/2026-10/20261022.csv.gz    每日籌碼：外資、投信、自營商買賣超，融資融券餘額
#   data/index/2026-10.csv                加權指數每日收盤
#   data/status/2026-10.txt               哪些日期已經抓過（ok / closed）
#   data/intraday/20261022.csv            加權指數當日分時（保留最近 5 天）
#   data/esb/20261022.csv.gz              興櫃行情（櫃買只提供最新一天，每天累積）
#   data/fundamental/revenue.csv, eps.csv 最新月營收、最新一季 EPS（eps.csv 每季累積保留）
#   data/fundamental/revenue_history.csv   近 5 年每月營收（公開資訊觀測站），算「營收創新高」
#   data/fundamental/capital.csv           股本、發行股數、產業，算「週轉率」
#   data/fundamental/insider.csv           每月內部人（董監經理人、大股東）持股與質押合計，逐月累積
#   data/fundamental/dividend.csv          近 6 年除權息紀錄；dividend_upcoming.csv 除權息預告
#   data/tdcc/20261022.csv.gz             集保每週股權分散（千張大戶、400 張大戶、散戶比例），每週累積
#   data/fx.csv                           美元兌台幣匯率（近 2 年，恐慌溫度計看一年高低點用）
#   data/warning.csv                      處置股、注意股（交易所每日公告）
#   data/sbl/20261022.csv.gz              借券賣出餘額（上市＋上櫃，單位：張，保留約一年）
#   data/calendar.csv                     法說會日程（公開資訊觀測站，上月到下月，保留近 180 天）
#   data/index_ohlc.csv                   加權指數、櫃買指數每日開高低收（證交所、櫃買中心，近 5 年），畫支撐壓力用
#   data/options_pc.csv, options_inst.csv 臺指選擇權 P/C ratio、三大法人買賣權未平倉（期交所）
#   data/options_oi.csv                   臺指選擇權最近月份、最近一週各履約價未平倉量（保留 20 天）
#   data/ipo.csv                          新股公開申購抽籤日程（證交所，今年與去年）
#   data/daytrade.csv.gz, daytrade_market.csv 上市個股當沖成交股數、上市櫃整體當沖比重
#   data/fundamental/balance.csv, cashflow.csv 各季資產負債（季底）、現金流量（今年累計），千元
#   data/fundamental/contract.csv         各季合約負債（流動、非流動，千元；觀測站個別資產負債表，歷史用 FinMind 補）
#   data/buyback.csv                      庫藏股（買回自己公司股份）近一年；data/cb.csv 國內可轉債發行資料
#   data/qfii.csv.gz                      個股外資持股比率（證交所 MI_QFIIS、櫃買，每天累積約一年）
#   data/mtx_retail.csv                   小台散戶多空比（期交所三大法人小台淨部位、小台未平倉量）
#   data/us_daily.csv                     美股指數、VIX、台股供應鏈龍頭每日收盤（Yahoo，近 2 年）
#   data/econ_calendar.csv                國際經濟數據、央行會議（ForexFactory 本週與下週，逐週累積）
#   data/us_earnings.csv                  美股龍頭財報日（Nasdaq 財報行事曆，未來 5 週）
#   data/material_news/2026-11.csv.gz     公開資訊觀測站每天全部重大訊息（個股頁、自選股 LINE，留 400 天）

import argparse
import datetime as dt
import io
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

資料夾 = Path(__file__).parent / "data"
台北時區 = dt.timezone(dt.timedelta(hours=8))
標頭 = {"User-Agent": "Mozilla/5.0 (personal stock dashboard)"}
代號格式 = r"\d{4}|00\d{2,4}[A-Z]?"  # 一般股票與 ETF，不含權證


# ---------- 共用工具 ----------
def 轉數字(值):
    文字 = re.sub(r"<[^>]+>", "", str(值)).replace(",", "").strip()
    try:
        return float(文字)
    except ValueError:
        return float("nan")


def 漲跌正負(值):
    文字 = re.sub(r"<[^>]+>", "", str(值)).strip()
    if "-" in 文字:
        return -1.0
    if "+" in 文字:
        return 1.0
    if 文字 == "X":
        return float("nan")
    return 0.0


def 取得表格(回應):
    """交易所的 JSON 有新舊兩種格式，統一整理成 [(標題, 欄位, 資料)]。"""
    表格們 = []
    for 表 in 回應.get("tables", []) or []:
        if 表.get("fields") and 表.get("data"):
            表格們.append((表.get("title", ""), [str(f).strip() for f in 表["fields"]], 表["data"]))
    for 鍵 in 回應:
        if 鍵.startswith("fields"):
            編號 = 鍵[len("fields"):]
            資料 = 回應.get("data" + 編號)
            if 資料:
                表格們.append((回應.get("subtitle" + 編號, ""), [str(f).strip() for f in 回應[鍵]], 資料))
    return 表格們


class 下載器:
    """同一個網站的下載間隔至少 3 秒，避免被暫時封鎖。"""

    def __init__(self, 間隔=3.0):
        self.間隔, self.上次 = 間隔, 0.0

    def __call__(self, 網址):
        for 第幾次 in range(4):
            等待 = self.間隔 - (time.time() - self.上次)
            if 等待 > 0:
                time.sleep(等待)
            self.上次 = time.time()
            try:
                r = requests.get(網址, headers=標頭, timeout=30)
                r.raise_for_status()
                return r.json()
            except (requests.RequestException, json.JSONDecodeError) as 錯誤:
                print(f"  下載失敗（第 {第幾次 + 1} 次）：{網址[:80]} {錯誤}")
                time.sleep(15 * (第幾次 + 1))
        return None


證交所 = 下載器()
櫃買 = 下載器()


def 存壓縮檔(表, 檔案):
    檔案.parent.mkdir(parents=True, exist_ok=True)
    表 = 表.copy()
    for 欄 in 表.columns:
        if 欄 in ("volume", "value", "foreign", "trust", "dealer", "total", "margin", "short"):
            表[欄] = 表[欄].round().astype("Int64")
    表.round(2).to_csv(檔案, index=False, compression="gzip")


def 民國轉西元(文字):
    文字 = str(文字).strip()
    return f"{int(文字[:-4]) + 1911}-{文字[-4:-2]}-{文字[-2:]}"


# ---------- 上市（證交所） ----------
def 上市一天(日期):
    字串 = 日期.strftime("%Y%m%d")
    行情 = 證交所(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={字串}&type=ALLBUT0999&response=json")
    if 行情 is None:
        raise RuntimeError("證交所連線失敗")
    if 行情.get("stat") != "OK":
        return None, None, None
    個股, 指數 = None, None
    for _, 欄位, 資料 in 取得表格(行情):
        if "證券代號" in 欄位 and "收盤價" in 欄位:
            表 = pd.DataFrame(資料, columns=欄位)
            個股 = pd.DataFrame({
                "market": "上市",
                "code": 表["證券代號"].str.strip(), "name": 表["證券名稱"].str.strip(),
                "open": 表["開盤價"].map(轉數字), "high": 表["最高價"].map(轉數字),
                "low": 表["最低價"].map(轉數字), "close": 表["收盤價"].map(轉數字),
                "change": 表["漲跌(+/-)"].map(漲跌正負) * 表["漲跌價差"].map(轉數字),
                "volume": 表["成交股數"].map(轉數字), "value": 表["成交金額"].map(轉數字),
            })
        if "指數" in 欄位 and "收盤指數" in 欄位:
            for 列 in 資料:
                紀錄 = dict(zip(欄位, 列))
                if 紀錄["指數"].strip() == "發行量加權股價指數":
                    指數 = {"date": 日期.isoformat(), "close": 轉數字(紀錄["收盤指數"]),
                          "change": 漲跌正負(紀錄["漲跌(+/-)"]) * 轉數字(紀錄["漲跌點數"])}
    if 個股 is None:
        return None, None, None
    個股 = 個股[個股["code"].str.fullmatch(代號格式)].copy()

    估值 = 證交所(f"https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?date={字串}&selectType=ALL&response=json")
    個股 = 加估值(個股, 估值, "證券代號", {"本益比": "pe", "殖利率(%)": "dy", "股價淨值比": "pb"})

    籌碼 = [x for x in [上市法人(日期)] if x is not None]
    return 個股, 指數, 合併籌碼(籌碼, 上市融資(日期))


def 上市法人(日期):
    """證交所三大法人個股買賣超（T86）。回傳 DataFrame[code, foreign, trust, dealer, total] 或 None。"""
    字串 = f"{日期:%Y%m%d}"
    籌碼 = []
    法人 = 證交所(f"https://www.twse.com.tw/rwd/zh/fund/T86?date={字串}&selectType=ALLBUT0999&response=json")
    for _, 欄位, 資料 in 取得表格(法人 or {}):
        if "證券代號" in 欄位 and "投信買賣超股數" in 欄位:
            表 = pd.DataFrame(資料, columns=欄位)
            外資 = 表["外陸資買賣超股數(不含外資自營商)"].map(轉數字)
            if "外資自營商買賣超股數" in 表.columns:
                外資 = 外資 + 表["外資自營商買賣超股數"].map(轉數字).fillna(0)
            籌碼.append(pd.DataFrame({
                "code": 表["證券代號"].str.strip(), "foreign": 外資,
                "trust": 表["投信買賣超股數"].map(轉數字), "dealer": 表["自營商買賣超股數"].map(轉數字),
                "total": 表["三大法人買賣超股數"].map(轉數字),
            }))
    return pd.concat(籌碼) if 籌碼 else None


def 補上市法人(天數=10):
    """偶爾證交所 T86 當天沒抓到（例如 2026-11-17 上市 1,300 多檔外資、投信都是空的），外資連買天數會被切斷。
    檢查最近 天數 個籌碼檔，上市股票法人欄一半以上是空的就重抓 T86 補回去。"""
    檔們 = sorted((資料夾 / "chips").glob("*/*.csv.gz"))[-天數:]
    補了 = []
    for 檔 in 檔們:
        t = pd.read_csv(檔, dtype={"code": str})
        價檔 = 資料夾 / "prices" / 檔.parent.name / 檔.name
        if "foreign" not in t.columns or not 價檔.exists():
            continue
        市 = pd.read_csv(價檔, dtype={"code": str}, usecols=["code", "market"])
        上市碼 = set(市.loc[市["market"] == "上市", "code"])
        x = t[t["code"].isin(上市碼)]
        # 2026-12-02 上市整批沒抓到（檔裡只有上櫃），以前「沒有上市列」會直接跳過，這種也要補
        if len(x) >= 0.5 * len(上市碼) and x["foreign"].isna().mean() < 0.5:
            continue
        日期 = dt.datetime.strptime(檔.name[:8], "%Y%m%d").date()
        法 = 上市法人(日期)
        if 法 is None or not len(法):
            print(f"{日期} 上市法人還是抓不到")
            continue
        法 = 法[法["code"].str.fullmatch(代號格式)].drop_duplicates("code").set_index("code")
        t = t.merge(pd.DataFrame({"code": sorted(set(法.index) - set(t["code"]))}), on="code", how="outer")
        for 欄 in ("foreign", "trust", "dealer", "total"):
            新 = t["code"].map(法[欄])
            t[欄] = 新.where(新.notna(), t[欄]) if 欄 in t.columns else 新
        存壓縮檔(t.sort_values("code"), 檔)
        補了.append(f"{日期:%m/%d}")
    print("補上市法人：" + ("、".join(補了) if 補了 else "沒有缺的"))


def 上市融資(日期):
    """證交所個股融資融券餘額（每天約 21:00 後才公布）。回傳 DataFrame[code, margin, short] 或 None。"""
    融資 = 證交所(f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={日期:%Y%m%d}&selectType=ALL&response=json")
    融資表 = None
    for _, 欄位, 資料 in 取得表格(融資 or {}):
        if 欄位[:2] == ["代號", "名稱"] and len(欄位) >= 13:
            # 欄位名稱重複（融資、融券都叫「今日餘額」），用位置取：第 7 欄融資餘額、第 13 欄融券餘額
            融資表 = pd.DataFrame({"code": [str(r[0]).strip() for r in 資料],
                                "margin": [轉數字(r[6]) for r in 資料],
                                "short": [轉數字(r[12]) for r in 資料]})
    return 融資表


def 加估值(個股, 估值, 代號欄, 對照):
    for 英文 in 對照.values():
        個股[英文] = float("nan")
    if 估值 and str(估值.get("stat", "")).upper() == "OK":
        for _, 欄位, 資料 in 取得表格(估值):
            if 代號欄 not in 欄位:
                continue
            表 = pd.DataFrame(資料, columns=欄位)
            表["code"] = 表[代號欄].astype(str).str.strip()
            表 = 表.drop_duplicates("code").set_index("code")
            for 中文, 英文 in 對照.items():
                if 中文 in 表.columns:
                    個股[英文] = 個股["code"].map(表[中文].map(轉數字))
    return 個股


def 合併籌碼(籌碼們, 融資表):
    if not 籌碼們 and 融資表 is None:
        return None
    表 = pd.concat(籌碼們) if 籌碼們 else pd.DataFrame(columns=["code"])
    if 融資表 is not None:
        表 = 表.merge(融資表, on="code", how="outer")
    return 表[表["code"].str.fullmatch(代號格式)]


# ---------- 上櫃（櫃買中心） ----------
def 上櫃一天(日期):
    斜線 = 日期.strftime("%Y/%m/%d")
    行情 = 櫃買(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={斜線}&type=EW&id=&response=json")
    if 行情 is None:
        raise RuntimeError("櫃買中心連線失敗")
    if str(行情.get("stat", "")).lower() != "ok" or str(行情.get("date")) != 日期.strftime("%Y%m%d"):
        return None, None
    個股 = None
    for _, 欄位, 資料 in 取得表格(行情):
        if "代號" in 欄位 and "收盤" in 欄位:
            表 = pd.DataFrame(資料, columns=欄位)
            個股 = pd.DataFrame({
                "market": "上櫃",
                "code": 表["代號"].str.strip(), "name": 表["名稱"].str.strip(),
                "open": 表["開盤"].map(轉數字), "high": 表["最高"].map(轉數字),
                "low": 表["最低"].map(轉數字), "close": 表["收盤"].map(轉數字),
                "change": 表["漲跌"].map(轉數字),
                "volume": 表["成交股數"].map(轉數字), "value": 表["成交金額(元)"].map(轉數字),
            })
            break
    if 個股 is None or 個股.empty:
        return None, None
    個股 = 個股[個股["code"].str.fullmatch(代號格式)].copy()

    估值 = 櫃買(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate?date={斜線}&id=&response=json")
    個股 = 加估值(個股, 估值, "股票代號", {"本益比": "pe", "殖利率(%)": "dy", "股價淨值比": "pb"})

    籌碼 = []
    法人 = 櫃買(f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={斜線}&id=&response=json")
    for _, 欄位, 資料 in 取得表格(法人 or {}):
        if 欄位[:1] == ["代號"] and len(欄位) >= 24:
            # 欄位名稱重複，用位置取：外資合計、投信、自營商合計、三大法人合計
            籌碼.append(pd.DataFrame({
                "code": [str(r[0]).strip() for r in 資料],
                "foreign": [轉數字(r[10]) for r in 資料], "trust": [轉數字(r[13]) for r in 資料],
                "dealer": [轉數字(r[22]) for r in 資料], "total": [轉數字(r[23]) for r in 資料],
            }))
    return 個股, 合併籌碼(籌碼, 上櫃融資(日期))


def 上櫃融資(日期):
    融資 = 櫃買(f"https://www.tpex.org.tw/www/zh-tw/margin/balance?date={日期:%Y/%m/%d}&id=&response=json")
    融資表 = None
    for _, 欄位, 資料 in 取得表格(融資 or {}):
        if "資餘額" in 欄位 and "券餘額" in 欄位:
            表 = pd.DataFrame(資料, columns=欄位)
            融資表 = pd.DataFrame({"code": 表["代號"].str.strip(), "margin": 表["資餘額"].map(轉數字),
                                "short": 表["券餘額"].map(轉數字)})
    return 融資表


def 上市缺融資(t, 檔):
    """籌碼檔裡上市股票有融資餘額的不到 300 檔（正常約 1,000 檔）→ 上市整批漏抓（2026-12-02 只有上櫃）。"""
    價檔 = 資料夾 / "prices" / 檔.parent.name / 檔.name
    if not 價檔.exists():
        return False
    市 = pd.read_csv(價檔, dtype={"code": str}, usecols=["code", "market"])
    上市碼 = set(市.loc[市["market"] == "上市", "code"])
    return bool(上市碼) and t.loc[t["code"].isin(上市碼), "margin"].notna().sum() < 300


def 補融資(天數=10):
    """融資融券要晚上 9 點後才公布，傍晚更新時還抓不到；之後補進最近幾天缺融資的籌碼檔。"""
    檔們 = sorted((資料夾 / "chips").glob("*/*.csv.gz"))[-天數:]
    補了 = []
    for 檔 in 檔們:
        t = pd.read_csv(檔, dtype={"code": str})
        if "margin" in t.columns and t["margin"].notna().sum() > 100 and not 上市缺融資(t, 檔):
            continue
        日期 = dt.datetime.strptime(檔.name[:8], "%Y%m%d").date()
        融們 = [x for x in (上市融資(日期), 上櫃融資(日期)) if x is not None]
        if not 融們:
            print(f"{日期} 融資還沒公布")
            continue
        融 = pd.concat(融們).drop_duplicates("code")
        # 新抓到的蓋過去、沒抓到的（例如只抓到上市）保留原本的值
        t = t.merge(融, on="code", how="outer", suffixes=("_舊", ""))
        for 欄 in ("margin", "short"):
            if f"{欄}_舊" in t.columns:
                t[欄] = t[欄].combine_first(t.pop(f"{欄}_舊"))
        存壓縮檔(t[t["code"].str.fullmatch(代號格式)].sort_values("code"), 檔)
        補了.append(f"{日期:%m/%d}")
    print("補融資：" + ("、".join(補了) if 補了 else "沒有缺的"))


# ---------- 紀錄 ----------
def 讀狀態():
    紀錄 = {}
    for 檔案 in (資料夾 / "status").glob("*.txt"):
        for 行 in 檔案.read_text().split():
            日, 狀態 = 行.split(",")
            紀錄[日] = 狀態
    return 紀錄


def 寫狀態(日期, 狀態):
    檔案 = 資料夾 / "status" / f"{日期:%Y-%m}.txt"
    檔案.parent.mkdir(parents=True, exist_ok=True)
    舊 = dict(行.split(",") for 行 in 檔案.read_text().split()) if 檔案.exists() else {}
    舊[日期.strftime("%Y%m%d")] = 狀態
    檔案.write_text("\n".join(f"{k},{v}" for k, v in sorted(舊.items())) + "\n")


def 寫指數(指數):
    檔案 = 資料夾 / "index" / f"{指數['date'][:7]}.csv"
    檔案.parent.mkdir(parents=True, exist_ok=True)
    表 = pd.DataFrame([指數])
    if 檔案.exists():
        表 = pd.concat([pd.read_csv(檔案), 表])
    表.drop_duplicates("date", keep="last").sort_values("date").to_csv(檔案, index=False)


def 抓一天(日期):
    with ThreadPoolExecutor(3) as 池:  # 證交所與櫃買是不同網站，可以同時抓
        上市工作 = 池.submit(上市一天, 日期)
        上櫃工作 = 池.submit(上櫃一天, 日期)
        上市, 指數, 上市籌碼 = 上市工作.result()
        上櫃, 上櫃籌碼 = 上櫃工作.result()
    if 上市 is None:
        return False
    月 = f"{日期:%Y-%m}"
    名 = f"{日期:%Y%m%d}.csv.gz"
    行情 = pd.concat([上市, 上櫃]) if 上櫃 is not None else 上市
    存壓縮檔(行情.drop_duplicates("code").sort_values("code"), 資料夾 / "prices" / 月 / 名)
    籌碼 = [t for t in (上市籌碼, 上櫃籌碼) if t is not None]
    if 籌碼:
        存壓縮檔(pd.concat(籌碼).drop_duplicates("code").sort_values("code"), 資料夾 / "chips" / 月 / 名)
    if 指數:
        寫指數(指數)
    return True


# ---------- 只有最新一天的資料 ----------
def 抓分時():
    """加權指數當日走勢（證交所每 5 秒一筆，存成每分鐘一筆），保留最近 5 個交易日。"""
    今天 = dt.datetime.now(台北時區).date()
    資料夾.joinpath("intraday").mkdir(parents=True, exist_ok=True)
    已有 = {f.stem for f in (資料夾 / "intraday").glob("*.csv")}
    日 = 今天
    for _ in range(10):
        字串 = 日.strftime("%Y%m%d")
        if 日.weekday() < 5 and 字串 not in 已有:
            資料 = 證交所(f"https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_INDEX?date={字串}&response=json")
            if 資料 and 資料.get("stat") == "OK" and 資料.get("data"):
                表 = pd.DataFrame([[r[0], 轉數字(r[1])] for r in 資料["data"]], columns=["time", "taiex"])
                表 = 表[表["time"].str.endswith(":00")]
                表.to_csv(資料夾 / "intraday" / f"{字串}.csv", index=False)
                print(f"分時 {字串} 完成，{len(表)} 筆")
        日 -= dt.timedelta(days=1)
    for 檔案 in sorted((資料夾 / "intraday").glob("*.csv"))[:-5]:
        檔案.unlink()


def 抓興櫃():
    資料 = 櫃買("https://www.tpex.org.tw/openapi/v1/tpex_esb_latest_statistics")
    if not 資料:
        return
    表 = pd.DataFrame(資料)
    興櫃 = pd.DataFrame({
        "date": 表["Date"].map(民國轉西元), "market": "興櫃",
        "code": 表["SecuritiesCompanyCode"].str.strip(), "name": 表["CompanyName"].str.strip(),
        "high": 表["Highest"].map(轉數字), "low": 表["Lowest"].map(轉數字),
        "close": 表["LatestPrice"].map(轉數字), "average": 表["Average"].map(轉數字),
        "prev_average": 表["PreviousAveragePrice"].map(轉數字),
        "volume": 表["TransactionVolume"].map(轉數字),
    })
    # 興櫃沒有漲跌幅限制，漲跌以「最後成交價 − 前一日均價」計算
    興櫃["change"] = 興櫃["close"] - 興櫃["prev_average"]
    for 日, 這天 in 興櫃.groupby("date"):
        存壓縮檔(這天, 資料夾 / "esb" / f"{日.replace('-', '')}.csv.gz")
        print(f"興櫃 {日} 完成，{len(這天)} 檔")


def 抓基本面():
    資料夾.joinpath("fundamental").mkdir(parents=True, exist_ok=True)
    營收們 = []
    for 網址, 市場 in (("https://openapi.twse.com.tw/v1/opendata/t187ap05_L", "上市"),
                     ("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O", "上櫃")):
        資料 = (證交所 if 市場 == "上市" else 櫃買)(網址)
        if not 資料:
            continue
        表 = pd.DataFrame(資料)
        營收們.append(pd.DataFrame({
            "code": 表["公司代號"].str.strip(), "month": 表["資料年月"].map(lambda s: f"{int(s[:-2]) + 1911}-{s[-2:]}"),
            "revenue": 表["營業收入-當月營收"].map(轉數字),
            "rev_yoy": 表["營業收入-去年同月增減(%)"].map(轉數字),
            "rev_mom": 表["營業收入-上月比較增減(%)"].map(轉數字),
            "rev_cum_yoy": 表["累計營業收入-前期比較增減(%)"].map(轉數字),
        }))
    if 營收們:
        營收 = pd.concat(營收們).round(2)
        營收.to_csv(資料夾 / "fundamental" / "revenue.csv", index=False)
        記公告日(營收)
        print("月營收完成")
    EPS們 = []
    for 網址, 市場 in (("https://openapi.twse.com.tw/v1/opendata/t187ap14_L", "上市"),
                     ("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap14_O", "上櫃")):
        資料 = (證交所 if 市場 == "上市" else 櫃買)(網址)
        if not 資料:
            continue
        表 = pd.DataFrame(資料)
        代號 = 表.get("公司代號", 表.get("SecuritiesCompanyCode"))
        年度 = 表.get("年度", 表.get("Year"))
        EPS = 表.get("基本每股盈餘(元)", 表.get("基本每股盈餘"))
        EPS們.append(pd.DataFrame({
            "code": 代號.str.strip(), "quarter": (年度.astype(int) + 1911).astype(str) + "Q" + 表["季別"].astype(str),
            "eps": EPS.map(轉數字),
        }))
    if EPS們:
        檔案 = 資料夾 / "fundamental" / "eps.csv"
        表 = pd.concat(EPS們)
        if 檔案.exists():  # 保留以前各季，才能算「近三季 EPS 合計」
            表 = pd.concat([pd.read_csv(檔案, dtype={"code": str}), 表])
        表.drop_duplicates(["code", "quarter"], keep="last").sort_values(["code", "quarter"]).to_csv(檔案, index=False)
        print("EPS 完成")
    抓股本()
    抓內部人()
    抓歷史營收()
    抓損益表()
    抓財報()
    抓除權息()
    抓集保()


def 抓處置注意():
    """處置股（還在處置期間的）與今天的注意股 → data/warning.csv。"""
    今天 = dt.datetime.now(台北時區).date()
    列們 = []

    def 迄日(文字):
        日們 = re.findall(r"(\d{2,3})/?(\d{2})/?(\d{2})", str(文字).replace("～", "~"))
        return dt.date(int(日們[-1][0]) + 1911, int(日們[-1][1]), int(日們[-1][2])) if 日們 else None

    for r in 證交所("https://openapi.twse.com.tw/v1/announcement/punish") or []:
        if r.get("Code"):
            列們.append({"code": r["Code"].strip(), "type": "處置", "market": "上市", "date": 民國轉西元(r["Date"]),
                       "end": 迄日(r.get("DispositionPeriod")), "reason": f"{r.get('DispositionMeasures', '')}（{r.get('ReasonsOfDisposition', '')}）"})
    for r in 櫃買("https://www.tpex.org.tw/openapi/v1/tpex_disposal_information") or []:
        if r.get("SecuritiesCompanyCode"):
            列們.append({"code": r["SecuritiesCompanyCode"].strip(), "type": "處置", "market": "上櫃",
                       "date": 民國轉西元(r["Date"]), "end": 迄日(r.get("DispositionPeriod")),
                       "reason": r.get("DispositionReasons", "")})
    for r in 證交所("https://openapi.twse.com.tw/v1/announcement/notice") or []:
        if r.get("Code"):
            列們.append({"code": r["Code"].strip(), "type": "注意", "market": "上市", "date": 民國轉西元(r["Date"]),
                       "end": None, "reason": r.get("TradingInfoForAttention", "")})
    for r in 櫃買("https://www.tpex.org.tw/openapi/v1/tpex_trading_warning_information") or []:
        if r.get("SecuritiesCompanyCode"):
            列們.append({"code": r["SecuritiesCompanyCode"].strip(), "type": "注意", "market": "上櫃",
                       "date": 民國轉西元(r["Date"]), "end": None, "reason": r.get("TradingInformation", "")})
    表 = pd.DataFrame(列們, columns=["code", "type", "market", "date", "end", "reason"])
    表["end"] = pd.to_datetime(表["end"])
    表 = 表[表["code"].astype(str).str.fullmatch(代號格式) & (表["end"].isna() | (表["end"] >= pd.Timestamp(今天)))]
    表["reason"] = 表["reason"].astype(str).str.replace(r"\s+", " ", regex=True).str.slice(0, 120)
    表.to_csv(資料夾 / "warning.csv", index=False)
    print(f"處置／注意股完成：處置 {(表['type'] == '處置').sum()} 檔、注意 {(表['type'] == '注意').sum()} 檔")


def 抓借券(天數=60):
    """借券賣出餘額（信用額度總量管制餘額表的右半部）→ data/sbl/YYYYMMDD.csv.gz，缺的日子往回補到近 天數 個交易日。"""
    資料 = 資料夾 / "sbl"
    資料.mkdir(exist_ok=True)
    日們 = sorted({f.name[:8] for f in (資料夾 / "prices").glob("*/*.csv.gz")})[-天數:]
    for 日 in reversed(日們):
        if (資料 / f"{日}.csv.gz").exists():
            continue
        表們 = []
        for 網址, 下載 in ((f"https://www.twse.com.tw/rwd/zh/marginTrading/TWT93U?date={日}&response=json", 證交所),
                         (f"https://www.tpex.org.tw/www/zh-tw/margin/sbl?date={日[:4]}%2F{日[4:6]}%2F{日[6:]}&response=json", 櫃買)):
            回應 = 下載(網址)
            for _, 欄, 列 in 取得表格(回應 or {}):
                if len(欄) >= 14:
                    t = pd.DataFrame([x[:15] for x in 列])
                    表們.append(pd.DataFrame({"code": t[0].astype(str).str.strip(),
                                            "sbl_sell": t[9].map(轉數字) / 1000, "sbl_return": t[10].map(轉數字) / 1000,
                                            "sbl_balance": t[12].map(轉數字) / 1000, "sbl_limit": t[13].map(轉數字) / 1000}))
                    break
        if not 表們:
            print(f"借券 {日} 沒有資料")
            continue
        表 = pd.concat(表們)
        表 = 表[表["code"].str.fullmatch(代號格式)].round(1)
        存壓縮檔(表, 資料 / f"{日}.csv.gz")
        print(f"借券 {日} 完成（{len(表)} 檔）")
    for f in sorted(資料.glob("*.csv.gz"))[:-260]:  # 保留約一年
        f.unlink()


def 抓融資金額(天數=120):
    """上市融資金額（信用交易統計）→ data/margin_total.csv，網站拿來估算大盤融資維持率。缺的日子往回補。"""
    檔 = 資料夾 / "margin_total.csv"
    舊 = pd.read_csv(檔, dtype={"date": str}) if 檔.exists() else pd.DataFrame(columns=["date", "margin_lots", "margin_amount"])
    有 = set(舊["date"])
    日們 = sorted(d for d, 狀態 in 讀狀態().items() if 狀態 == "ok")[-天數:]
    新們 = []
    for 日 in reversed(日們):
        if f"{日[:4]}-{日[4:6]}-{日[6:]}" in 有:
            continue
        回應 = 證交所(f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={日}&selectType=MS&response=json")
        列們 = {}
        for _, 欄, 列 in 取得表格(回應 or {}):
            for x in 列:
                if x and str(x[0]).startswith(("融資(交易單位)", "融資金額")):
                    列們[str(x[0])[:4]] = 轉數字(x[-1])
        if "融資金額" in 列們:
            新們.append({"date": f"{日[:4]}-{日[4:6]}-{日[6:]}", "margin_lots": 列們.get("融資(交"), "margin_amount": 列們["融資金額"]})
        else:
            print(f"融資金額 {日} 沒有資料")
    if 新們:
        表 = pd.concat([舊, pd.DataFrame(新們)]).drop_duplicates("date", keep="last").sort_values("date")
        表.to_csv(檔, index=False)
        print(f"融資金額完成，新增 {len(新們)} 天")


def 抓期貨未平倉(天數=400):
    """期交所三大法人台指期（大台）未平倉 → data/futures_oi.csv。第一次補近 天數 天，之後只補新的日子。"""
    檔 = 資料夾 / "futures_oi.csv"
    舊 = pd.read_csv(檔) if 檔.exists() else pd.DataFrame()
    有資料 = [d for d, 狀態 in 讀狀態().items() if 狀態 == "ok"]
    if not 有資料:
        return
    今天 = pd.Timestamp(max(有資料)).date()  # 查詢區間超過最新交易日，期交所會回錯誤頁
    起 = (pd.Timestamp(舊["date"].max()).date() + dt.timedelta(days=1)) if len(舊) else 今天 - dt.timedelta(days=天數)
    列們 = []
    while 起 <= 今天:
        迄 = min(起 + dt.timedelta(days=30), 今天)
        t = None
        for 第幾次 in range(3):
            time.sleep(5 + 10 * 第幾次)
            try:
                r = requests.post("https://www.taifex.com.tw/cht/3/futContractsDateDown", headers=標頭, timeout=60,
                                  data={"queryStartDate": f"{起:%Y/%m/%d}", "queryEndDate": f"{迄:%Y/%m/%d}", "commodityId": "TXF"})
                r.encoding = "big5"
                if r.text.lstrip().startswith("日期"):
                    t = pd.read_csv(io.StringIO(r.text))
                    break
                print(f"期貨未平倉 {起}～{迄} 回傳不是資料：{r.text[:120]!r}")
            except Exception as 錯誤:
                print(f"期貨未平倉 {起}～{迄} 失敗：{錯誤}")
        if t is None:
            break  # 中間缺一段就先停，下次從缺的那天接著補，才不會留下空洞
        列們.append(t)
        起 = 迄 + dt.timedelta(days=1)
    if not 列們:
        print("期貨未平倉沒有新資料")
        return
    t = pd.concat(列們)
    t = t[t["商品名稱"].astype(str).str.contains("臺股期貨")]
    t["date"] = pd.to_datetime(t["日期"]).dt.strftime("%Y-%m-%d")
    身份 = {"外資及陸資": "foreign", "投信": "trust", "自營商": "dealer"}
    t["who"] = t["身份別"].astype(str).str.strip().map(身份)
    寬 = t.dropna(subset=["who"]).pivot_table(index="date", columns="who", values="多空未平倉口數淨額", aggfunc="sum")
    寬.columns = [f"{c}_oi" for c in 寬.columns]
    寬 = 寬.reset_index()
    表 = pd.concat([舊, 寬]).drop_duplicates("date", keep="last").sort_values("date")
    表.to_csv(檔, index=False)
    print(f"期貨未平倉完成，共 {len(表)} 天（最新 {表['date'].max()}）")


def 抓法說會():
    """公開資訊觀測站「法人說明會一覽表」本月與下月 → data/calendar.csv。"""
    今天 = dt.datetime.now(台北時區).date()
    上月 = (今天.replace(day=1) - dt.timedelta(days=1))
    月們 = [(上月.year, 上月.month), (今天.year, 今天.month), (今天.year + 今天.month // 12, 今天.month % 12 + 1)]
    列們 = []
    for 年, 月 in 月們:
        for 類 in ("sii", "otc"):
            try:
                r = requests.post("https://mopsov.twse.com.tw/mops/web/ajax_t100sb02_1", headers=標頭, timeout=30,
                                  data={"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "TYPEK": 類,
                                        "year": str(年 - 1911), "month": f"{月:02d}", "co_id": ""})
            except requests.RequestException as 錯誤:
                print(f"法說會 {年}-{月} {類} 失敗：{錯誤}")
                continue
            for 列 in re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S | re.I):
                格 = [re.sub(r"<[^>]+>|&nbsp;|\s+", " ", c).strip()
                     for c in re.findall(r"<td[^>]*>(.*?)</td>", 列, re.S | re.I)]
                if len(格) >= 6 and re.fullmatch(r"\d{4}", 格[0]) and re.fullmatch(r"\d{2,3}/\d{2}/\d{2}", 格[2]):
                    列們.append({"code": 格[0], "name": 格[1], "date": 民國轉西元(格[2].replace("/", "")),
                               "time": 格[3], "place": 格[4][:60], "summary": 格[5][:120]})
            time.sleep(3)
    if 列們:
        表 = pd.DataFrame(列們)
        舊檔 = 資料夾 / "calendar.csv"
        if 舊檔.exists():  # 保留已開過的法說會（算法說後反應用），只留近 180 天
            舊 = pd.read_csv(舊檔, dtype={"code": str})
            表 = pd.concat([舊, 表])
        起 = (今天 - dt.timedelta(days=180)).strftime("%Y-%m-%d")
        表 = (表[表["date"].astype(str) >= 起].drop_duplicates(["code", "date", "time"], keep="last")
             .sort_values(["date", "time", "code"]))
        表.to_csv(舊檔, index=False)
        print(f"法說會完成，共 {len(表)} 場")


def _民國日期(文字):
    """「114年01月02日」「114/01/02」「1140102」都轉成 2025-01-02，看不懂就回傳 None。"""
    數字 = re.sub(r"\D", "", str(文字))
    return 民國轉西元(數字) if len(數字) in (6, 7) else None


def 抓除權息(年數=6):
    """除權息歷史（交易所 TWT49U、櫃買 exDailyQ，一年抓一次）→ dividend.csv；
    之後的除權息預告 → dividend_upcoming.csv。今年和去年每次重抓，更早的已經有就不重抓。"""
    檔案 = 資料夾 / "fundamental" / "dividend.csv"
    舊 = pd.read_csv(檔案, dtype={"code": str}) if 檔案.exists() else pd.DataFrame()
    已有年 = set(舊["date"].str[:4]) if len(舊) else set()
    今年 = dt.date.today().year
    新們 = []
    for 年 in range(今年 - 年數 + 1, 今年 + 1):
        if str(年) in 已有年 and 年 < 今年 - 1:
            continue
        上市 = 證交所(f"https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate={年}0101&endDate={年}1231&response=json")
        for 標題, 欄, 資料 in 取得表格(上市 or {}):
            t = pd.DataFrame(資料, columns=欄)
            新們.append(pd.DataFrame({
                "code": t["股票代號"].str.strip(), "date": t["資料日期"].map(_民國日期),
                "type": t["權/息"].str.strip(), "value": t["權值+息值"].map(轉數字), "cash": float("nan"),
                "pre_close": t["除權息前收盤價"].map(轉數字), "ref": t["除權息參考價"].map(轉數字)}))
        try:
            time.sleep(3)
            r = requests.post("https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ", headers=標頭, timeout=30,
                              data={"startDate": f"{年}/01/01", "endDate": f"{年}/12/31", "response": "json"})
            for 標題, 欄, 資料 in 取得表格(r.json()):
                t = pd.DataFrame(資料, columns=欄)
                新們.append(pd.DataFrame({
                    "code": t["代號"].str.strip(), "date": t["除權息日期"].map(_民國日期),
                    "type": t["權/息"].str.replace("除", "").str.strip(), "value": t["權值+息值"].map(轉數字),
                    "cash": t["現金股利"].map(轉數字),
                    "pre_close": t["除權息前收盤價"].map(轉數字), "ref": t["除權息參考價"].map(轉數字)}))
        except Exception as 錯誤:
            print(f"  櫃買除權息 {年} 失敗：{錯誤}")
    if 新們:
        新 = pd.concat(新們)
        新 = 新[新["code"].str.fullmatch(代號格式) & 新["date"].notna()]
        新["date"] = pd.to_datetime(新["date"]).dt.strftime("%Y-%m-%d")
        表 = pd.concat([舊, 新]).drop_duplicates(["code", "date"], keep="last").sort_values(["code", "date"])
        表.round(4).to_csv(檔案, index=False)
        print(f"除權息歷史完成，共 {len(表)} 筆")
    預告 = []
    for 列 in 證交所("https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL") or []:
        預告.append({"code": 列.get("Code", "").strip(), "date": _民國日期(列.get("Date", "")),
                   "type": 列.get("Exdividend", "").strip(), "cash": 轉數字(列.get("CashDividend")),
                   "stock_ratio": 轉數字(列.get("StockDividendRatio"))})
    for 列 in 櫃買("https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost") or []:
        預告.append({"code": 列.get("SecuritiesCompanyCode", "").strip(),
                   "date": _民國日期(列.get("ExRrightsExDividendDate", "")),
                   "type": 列.get("ExRrightsExDividend", "").replace("除", "").strip(),
                   "cash": 轉數字(列.get("CashDividend")), "stock_ratio": 轉數字(列.get("StockDividendRatio"))})
    if 預告:
        表 = pd.DataFrame(預告).dropna(subset=["date"])
        表["date"] = pd.to_datetime(表["date"]).dt.strftime("%Y-%m-%d")
        表.to_csv(資料夾 / "fundamental" / "dividend_upcoming.csv", index=False)
        print(f"除權息預告完成，共 {len(表)} 筆")


def 抓集保():
    """集保結算所每週股權分散表（只有最新一週，每週累積一份）→ data/tdcc/YYYYMMDD.csv.gz。
    分級 1~15：1 張以下 … 15 為 1000 張以上；17 為合計。"""
    r = requests.get("https://opendata.tdcc.com.tw/getOD.ashx?id=1-5", headers=標頭, timeout=60)
    r.raise_for_status()
    t = pd.read_csv(io.StringIO(r.content.decode("utf-8-sig")), dtype={"證券代號": str})
    t.columns = ["date", "code", "level", "people", "shares", "pct"]
    t["code"] = t["code"].str.strip()
    t = t[t["code"].str.fullmatch(代號格式)]
    日期 = str(t["date"].iloc[0])
    樞 = t.pivot_table(index="code", columns="level", values="pct", aggfunc="sum").fillna(0)
    人 = t.pivot_table(index="code", columns="level", values="people", aggfunc="sum").fillna(0)
    股 = t.pivot_table(index="code", columns="level", values="shares", aggfunc="sum").fillna(0)
    結果 = pd.DataFrame({
        "big1000": 樞.get(15, 0),
        "big400": 樞[[c for c in (12, 13, 14, 15) if c in 樞]].sum(axis=1),
        "retail": 樞[[c for c in range(1, 9) if c in 樞]].sum(axis=1),   # 50 張以下
        "holders": 人.get(17, 0),
        "big1000_people": 人.get(15, 0),
        # 集保總股數（分級 17 合計）：兩週不同＝增資、減資或可轉債轉換，大戶增持榜要排除（比例變動不是真的買賣）
        "shares": 股.get(17, 0),
    }).round(2).reset_index()
    (資料夾 / "tdcc").mkdir(exist_ok=True)
    存壓縮檔(結果, 資料夾 / "tdcc" / f"{日期}.csv.gz")
    print(f"集保股權分散完成（{日期}，{len(結果)} 檔）")


def 抓內部人():
    列們 = []
    for 網址, 市場 in (("https://openapi.twse.com.tw/v1/opendata/t187ap11_L", "上市"),
                     ("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap11_O", "上櫃")):
        資料 = (證交所 if 市場 == "上市" else 櫃買)(網址)
        if 資料:
            列們.append(pd.DataFrame(資料))
    if not 列們:
        return
    表 = pd.concat(列們)
    表 = pd.DataFrame({
        "code": 表["公司代號"].str.strip(),
        "month": 表["資料年月"].map(lambda s: f"{int(s[:-2]) + 1911}-{s[-2:]}"),
        "董監": 表["職稱"].str.contains("董事|監察人"),
        "持股": 表["目前持股"].map(轉數字), "設質": 表["設質股數"].map(轉數字),
    })
    合計 = 表.groupby(["code", "month"]).agg(insider=("持股", "sum"), pledged=("設質", "sum"))
    合計["directors"] = 表[表["董監"]].groupby(["code", "month"])["持股"].sum()
    合計 = 合計.fillna(0).reset_index()
    檔案 = 資料夾 / "fundamental" / "insider.csv"
    if 檔案.exists():
        合計 = pd.concat([pd.read_csv(檔案, dtype={"code": str}), 合計])
    合計.drop_duplicates(["code", "month"], keep="last").sort_values(["code", "month"]).to_csv(檔案, index=False)
    print("內部人持股完成")


產業別名稱 = {
    "01": "水泥工業", "02": "食品工業", "03": "塑膠工業", "04": "紡織纖維", "05": "電機機械", "06": "電器電纜",
    "08": "玻璃陶瓷", "09": "造紙工業", "10": "鋼鐵工業", "11": "橡膠工業", "12": "汽車工業", "14": "建材營造",
    "15": "航運業", "16": "觀光餐旅", "17": "金融保險", "18": "貿易百貨", "19": "綜合", "20": "其他",
    "21": "化學工業", "22": "生技醫療", "23": "油電燃氣", "24": "半導體", "25": "電腦及週邊設備",
    "26": "光電", "27": "通信網路", "28": "電子零組件", "29": "電子通路", "30": "資訊服務",
    "31": "其他電子", "32": "文化創意", "33": "農業科技", "34": "電子商務", "35": "綠能環保",
    "36": "數位雲端", "37": "運動休閒", "38": "居家生活", "80": "管理股票", "91": "存託憑證",
}


def 抓股本():
    列們 = []
    for 網址, 市場 in (("https://openapi.twse.com.tw/v1/opendata/t187ap03_L", "上市"),
                     ("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O", "上櫃")):
        資料 = (證交所 if 市場 == "上市" else 櫃買)(網址)
        for 列 in 資料 or []:
            代號 = 列.get("公司代號", 列.get("SecuritiesCompanyCode", "")).strip()
            股本 = 轉數字(列.get("實收資本額", 列.get("Paidin.Capital.NTDollars")))
            面額 = 轉數字(re.sub(r"[^\d.]", "", str(列.get("普通股每股面額", 列.get("ParValueOfCommonStock", "")))))
            if not 面額 or 面額 != 面額:
                面額 = 10.0
            產業 = str(列.get("產業別", 列.get("SecuritiesIndustryCode", ""))).strip()
            列們.append({"code": 代號, "capital": 股本, "shares": 股本 / 面額, "industry": 產業別名稱.get(產業, 產業)})
    if 列們:
        pd.DataFrame(列們).round(0).to_csv(資料夾 / "fundamental" / "capital.csv", index=False)
        print("股本完成")


def 記公告日(營收):
    """官方沒有每家的公告日，改記「第一次抓到這家這個月營收」的日期（每天 18:00 更新，晚上才公布的會記成隔天）。"""
    檔案 = 資料夾 / "fundamental" / "revenue_announce.csv"
    舊 = pd.read_csv(檔案, dtype={"code": str}) if 檔案.exists() else pd.DataFrame(columns=["code", "month", "date"])
    新 = 營收.dropna(subset=["revenue"])[["code", "month"]].drop_duplicates()
    新 = 新.merge(舊[["code", "month"]], how="left", indicator=True)
    新 = 新[新["_merge"] == "left_only"].drop(columns="_merge")
    if len(新):
        # 第一次建檔時已經公布的不知道哪天公布，留空
        新["date"] = dt.datetime.now(台北時區).strftime("%Y-%m-%d") if 檔案.exists() else ""
        表 = pd.concat([舊, 新]).sort_values(["month", "date", "code"])
        表[表["month"] >= f"{int(表['month'].max()[:4]) - 1}-01"].to_csv(檔案, index=False)  # 只留近兩年
        print(f"營收公告日：新增 {len(新)} 筆")


def 抓歷史營收(月數=60):
    """公開資訊觀測站每月營收彙總 CSV；已經有的月份不重抓（最近 2 個月會重抓，因為有公司晚公布）。"""
    檔案 = 資料夾 / "fundamental" / "revenue_history.csv"
    舊 = pd.read_csv(檔案, dtype={"code": str}) if 檔案.exists() else pd.DataFrame(columns=["code", "month", "revenue"])
    家數 = 舊.groupby("month")["code"].nunique()
    已有 = set(家數[家數 >= 家數.median() * 0.9].index) if len(家數) else set()  # 家數明顯偏少（漏抓上市或上櫃）的月份重抓
    今天 = dt.date.today()
    年, 月 = 今天.year, 今天.month
    新們 = []
    for i in range(月數):
        月 -= 1
        if 月 == 0:
            年, 月 = 年 - 1, 12
        月份 = f"{年}-{月:02d}"
        if 月份 in 已有 and i >= 2:
            continue
        for 類 in ("sii", "otc"):
            time.sleep(3)
            try:
                r = requests.get(f"https://mopsov.twse.com.tw/nas/t21/{類}/t21sc03_{年 - 1911}_{月}.csv",
                                 headers=標頭, timeout=30)
                if r.status_code != 200 or "公司代號" not in r.content[:600].decode("utf-8-sig", "ignore"):
                    continue
                表 = pd.read_csv(io.StringIO(r.content.decode("utf-8-sig")), dtype=str)
                新們.append(pd.DataFrame({"code": 表["公司代號"].str.strip(), "month": 月份,
                                         "revenue": 表["營業收入-當月營收"].map(轉數字)}))
            except Exception as 錯誤:
                print(f"  歷史營收 {月份} {類} 失敗：{錯誤}")
    if 新們:
        表 = pd.concat([舊] + 新們).dropna(subset=["revenue"])
        表 = 表.drop_duplicates(["code", "month"], keep="last").sort_values(["code", "month"])
        表.to_csv(檔案, index=False)
        print(f"歷史營收完成，共 {表['month'].nunique()} 個月")


def _解析損益(html):
    """公開資訊觀測站「綜合損益表彙總」HTML → 代號、營收、毛利、營業利益（今年累計，千元）。"""
    import re
    去標籤 = lambda t: re.sub(r"<[^>]+>|&nbsp;|\s", "", t)
    列們 = []
    for 表 in re.findall(r"<table[^>]*>(.*?)</table>", html, re.S):
        標題 = [去標籤(t) for t in re.findall(r"<th[^>]*>(.*?)</th>", 表, re.S)]
        if "公司代號" not in 標題 or "基本每股盈餘（元）" not in 標題:
            continue
        # 金融業的表沒有營收、毛利，但有 EPS 和歸屬母公司淨利（ROE 會用到）
        淨利欄 = next((k for k in 標題 if k.startswith("淨利") and "母公司業主" in k), None)
        位 = {k: 標題.index(k) for k in ("公司代號", "營業收入", "營業毛利（毛損）淨額", "營業利益（損失）",
                                        "基本每股盈餘（元）") if k in 標題}
        if 淨利欄:
            位["淨利"] = 標題.index(淨利欄)
        # 業外收支、稅前淨利（採權益法認列的合資、轉投資損益在業外裡）；金融業的表欄名不同，抓不到就留空
        for 鍵, 開頭 in (("業外", "營業外收入及支出"), ("稅前", "稅前淨利")):
            欄 = next((k for k in 標題 if k.startswith(開頭)), None)
            if 欄:
                位[鍵] = 標題.index(欄)
        for 列 in re.findall(r"<tr[^>]*>(.*?)</tr>", 表, re.S):
            格 = [去標籤(t) for t in re.findall(r"<td[^>]*>(.*?)</td>", 列, re.S)]
            if len(格) != len(標題):
                continue
            取 = lambda k: 轉數字(格[位[k]]) if k in 位 else None
            列們.append({"code": 格[位["公司代號"]], "revenue": 取("營業收入"),
                        "gross": 取("營業毛利（毛損）淨額"), "opinc": 取("營業利益（損失）"),
                        "netinc": 取("淨利"), "eps": 取("基本每股盈餘（元）"),
                        "nonop": 取("業外"), "pretax": 取("稅前")})
    return pd.DataFrame(列們)


def 抓損益表(季數=22):  # 約 5 年，評分回測要用當時的 EPS、毛利率
    """各季綜合損益表（今年累計數），用來算毛利率；已經有的季度不重抓（最近 2 季會重抓）。"""
    檔案 = 資料夾 / "fundamental" / "income.csv"
    舊 = pd.read_csv(檔案, dtype={"code": str}) if 檔案.exists() else pd.DataFrame(
        columns=["code", "quarter", "revenue", "gross", "opinc", "netinc", "eps", "nonop", "pretax"])
    已有 = set(舊["quarter"]) if {"eps", "nonop"} <= set(舊.columns) else set()  # 舊檔沒有 EPS／業外欄位就全部重抓
    今天 = dt.date.today()
    年, 季 = 今天.year, (今天.month - 1) // 3 + 1
    新們 = []
    for i in range(季數):
        季 -= 1
        if 季 == 0:
            年, 季 = 年 - 1, 4
        季度 = f"{年}Q{季}"
        if 季度 in 已有 and i >= 2:
            continue
        for 類 in ("sii", "otc"):
            time.sleep(3)
            try:
                r = requests.post("https://mopsov.twse.com.tw/mops/web/ajax_t163sb04", headers=標頭, timeout=60,
                                  data={"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "isQuery": "Y",
                                        "TYPEK": 類, "year": str(年 - 1911), "season": f"{季:02d}"})
                表 = _解析損益(r.text)
                if len(表):
                    表["quarter"] = 季度
                    新們.append(表)
                    print(f"  損益表 {季度} {類}：{len(表)} 家")
            except Exception as 錯誤:
                print(f"  損益表 {季度} {類} 失敗：{錯誤}")
    if 新們:
        表 = pd.concat([舊] + 新們).dropna(subset=["revenue", "eps"], how="all")
        表 = 表.drop_duplicates(["code", "quarter"], keep="last").sort_values(["code", "quarter"])
        表.to_csv(檔案, index=False)
        print(f"損益表完成，共 {表['quarter'].nunique()} 季")


def 抓匯率():
    """美元兌台幣每日收盤匯率（數字變小代表台幣升值）。"""
    新資料 = []
    try:
        r = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/TWD=X?range=2y&interval=1d",
                         headers=標頭, timeout=30)
        結果 = r.json()["chart"]["result"][0]
        q = 結果["indicators"]["quote"][0]
        for i, (時間, 收盤) in enumerate(zip(結果["timestamp"], q["close"])):
            if 收盤:
                日 = dt.datetime.fromtimestamp(時間, 台北時區).strftime("%Y-%m-%d")
                列 = {"date": 日, "usdtwd": round(收盤, 4)}
                if all(q.get(k) and q[k][i] for k in ("open", "high", "low")):   # 開高低給網站畫匯率 K 線
                    列.update(open=round(q["open"][i], 4), high=round(q["high"][i], 4), low=round(q["low"][i], 4))
                新資料.append(列)
    except Exception as 錯誤:
        print(f"Yahoo 匯率失敗（{錯誤}），改用臺灣銀行")
    if not 新資料:
        r = requests.get("https://rate.bot.com.tw/xrt/flcsv/0/L3M/USD", headers=標頭, timeout=30)
        r.encoding = "utf-8-sig"
        for 行 in r.text.splitlines()[1:]:
            欄 = 行.split(",")
            try:
                新資料.append({"date": f"{欄[0][:4]}-{欄[0][4:6]}-{欄[0][6:8]}",
                            "usdtwd": round((float(欄[4]) + float(欄[14])) / 2, 4)})
            except (ValueError, IndexError):
                continue
    if not 新資料:
        print("匯率下載失敗，略過")
        return
    檔案 = 資料夾 / "fx.csv"
    表 = pd.DataFrame(新資料)
    if 檔案.exists():
        表 = pd.concat([pd.read_csv(檔案), 表])
    表.drop_duplicates("date", keep="last").sort_values("date").to_csv(檔案, index=False)
    print("匯率完成")


# ---------- 國際：美股日線、經濟行事曆、美股財報日 ----------
def _期交所下載(網址, 資料, 名稱):
    """期交所 CSV 下載（big5），重試 3 次；回傳 DataFrame 或 None。"""
    for 第幾次 in range(3):
        time.sleep(5 + 10 * 第幾次)
        try:
            r = requests.post(網址, headers=標頭, timeout=60, data=資料)
            r.encoding = "big5"
            文 = r.text.lstrip()
            if 文.startswith(("日期", "交易日期")):
                return pd.read_csv(io.StringIO(文), index_col=False)
            print(f"{名稱} 回傳不是資料：{文[:120]!r}")
        except Exception as 錯誤:
            print(f"{名稱} 失敗：{錯誤}")
    return None


def 抓小台散戶(天數=400):
    """小台指（MTX）散戶多空比 → data/mtx_retail.csv（date, inst_net, total_oi, ratio）。
    散戶淨部位＝ −（三大法人小台多空未平倉淨額）；多空比＝散戶淨部位 ÷ 全市場小台未平倉量 × 100。
    數字越大＝散戶越看多（常被當反向指標，宏爺說的「韭菜指數」）。"""
    檔 = 資料夾 / "mtx_retail.csv"
    舊 = pd.read_csv(檔) if 檔.exists() else pd.DataFrame()
    有資料 = [d for d, 狀態 in 讀狀態().items() if 狀態 == "ok"]
    if not 有資料:
        return
    今天 = pd.Timestamp(max(有資料)).date()
    起 = (pd.Timestamp(舊["date"].max()).date() + dt.timedelta(days=1)) if len(舊) else 今天 - dt.timedelta(days=天數)
    列們 = []
    while 起 <= 今天:
        迄 = min(起 + dt.timedelta(days=27), 今天)   # 期交所一次最多查一個月（2 月只有 28 天，超過會回錯誤頁）
        區間 = {"queryStartDate": f"{起:%Y/%m/%d}", "queryEndDate": f"{迄:%Y/%m/%d}"}
        法 = _期交所下載("https://www.taifex.com.tw/cht/3/futContractsDateDown", {**區間, "commodityId": "MXF"},
                        f"小台法人 {起}～{迄}")
        量 = _期交所下載("https://www.taifex.com.tw/cht/3/futDataDown", {**區間, "down_type": "1", "commodity_id": "MTX"},
                        f"小台行情 {起}～{迄}")
        if 法 is None or 量 is None:
            break  # 缺一段就先停，下次從缺的那天接著補
        法 = 法[法["商品名稱"].astype(str).str.contains("小型臺指")]
        法 = 法.assign(date=pd.to_datetime(法["日期"]).dt.strftime("%Y-%m-%d"),
                       net=pd.to_numeric(法["多空未平倉口數淨額"], errors="coerce"))
        淨 = 法.groupby("date")["net"].sum()
        量 = 量[量["交易時段"].astype(str).str.strip() == "一般"]
        量 = 量[~量["到期月份(週別)"].astype(str).str.contains("/")]   # 價差單不算
        量 = 量.assign(date=pd.to_datetime(量["交易日期"]).dt.strftime("%Y-%m-%d"),
                       oi=pd.to_numeric(量["未沖銷契約數"], errors="coerce"))
        總 = 量.groupby("date")["oi"].sum()
        t = pd.DataFrame({"inst_net": 淨, "total_oi": 總}).dropna()
        t = t[t["total_oi"] > 0]
        t["ratio"] = (-t["inst_net"] / t["total_oi"] * 100).round(2)
        列們.append(t.reset_index(names="date"))
        起 = 迄 + dt.timedelta(days=1)
    if not 列們:
        print("小台散戶沒有新資料")
        return
    表 = pd.concat([舊] + 列們).drop_duplicates("date", keep="last").sort_values("date")
    表.to_csv(檔, index=False)
    print(f"小台散戶多空比完成，共 {len(表)} 天（最新 {表['date'].max()}，{表['ratio'].iloc[-1]:+.1f}%）")


def 抓台指期價差(天數=400):
    """台指期（大台 TX）近月收盤、全市場未平倉 → data/futures_basis.csv（date, month, fut_close, total_oi, fut_open/high/low）。
    價差＝期貨收盤 − 加權收盤，網站讀取時再跟 index_ohlc.csv 對；未平倉＝所有月份（不含週契約、價差單）一般盤加總。"""
    檔 = 資料夾 / "futures_basis.csv"
    舊 = pd.read_csv(檔, dtype={"month": str}) if 檔.exists() else pd.DataFrame()
    有資料 = [d for d, 狀態 in 讀狀態().items() if 狀態 == "ok"]
    if not 有資料:
        return
    今天 = pd.Timestamp(max(有資料)).date()
    有K = len(舊) and "fut_volume" in 舊.columns   # 舊檔沒有開高低：整段重抓一次，網站才畫得出台指期 K 線
    起 = (pd.Timestamp(舊["date"].max()).date() + dt.timedelta(days=1)) if 有K else 今天 - dt.timedelta(days=天數)
    列們 = []
    while 起 <= 今天:
        迄 = min(起 + dt.timedelta(days=27), 今天)
        量 = _期交所下載("https://www.taifex.com.tw/cht/3/futDataDown",
                        {"queryStartDate": f"{起:%Y/%m/%d}", "queryEndDate": f"{迄:%Y/%m/%d}", "down_type": "1",
                         "commodity_id": "TX"}, f"台指期行情 {起}～{迄}")
        if 量 is None:
            break  # 下次從缺的那天接著補
        量 = 量[量["交易時段"].astype(str).str.strip() == "一般"]
        量 = 量.assign(month=量["到期月份(週別)"].astype(str).str.strip())
        量 = 量[量["month"].str.fullmatch(r"\d{6}")]   # 去掉週契約、價差單
        量 = 量.assign(date=pd.to_datetime(量["交易日期"]).dt.strftime("%Y-%m-%d"),
                       close=pd.to_numeric(量["收盤價"], errors="coerce"),
                       open=pd.to_numeric(量["開盤價"], errors="coerce"),
                       high=pd.to_numeric(量["最高價"], errors="coerce"),
                       low=pd.to_numeric(量["最低價"], errors="coerce"),
                       vol=pd.to_numeric(量["成交量"], errors="coerce"),
                       oi=pd.to_numeric(量["未沖銷契約數"], errors="coerce"))
        for 日, g in 量.groupby("date"):
            有價 = g.dropna(subset=["close"]).sort_values("month")
            if 有價.empty:
                continue
            近 = 有價.iloc[0]
            列們.append({"date": 日, "month": 近["month"], "fut_close": float(近["close"]),
                        "total_oi": int(g["oi"].sum()), "fut_open": 近["open"], "fut_high": 近["high"], "fut_low": 近["low"],
                        "fut_volume": 近["vol"]})
        起 = 迄 + dt.timedelta(days=1)
    if not 列們:
        print("台指期價差沒有新資料")
        return
    表 = pd.concat([舊, pd.DataFrame(列們)]).drop_duplicates("date", keep="last").sort_values("date")
    表.to_csv(檔, index=False)
    print(f"台指期價差完成，共 {len(表)} 天（最新 {表['date'].max()}）")


def 抓個股期貨標的():
    """期交所「股票期貨契約標的」清單 → data/stock_futures.csv（code, name），網站清單的「期」徽章用。
    不用 lxml：逐列找「兩個英文字母＋F」的契約代碼與 4 碼證券代號；解析不到 100 檔就不覆蓋舊檔。"""
    import re
    try:
        r = requests.get("https://www.taifex.com.tw/cht/2/stockLists", headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.encoding = "utf-8"
        頁 = r.text
    except Exception as 錯誤:
        print(f"個股期貨標的失敗：{錯誤}")
        return
    列們 = {}
    for 列 in re.findall(r"<tr[^>]*>(.*?)</tr>", 頁, re.S):
        格 = [re.sub(r"<[^>]+>|&nbsp;", "", x).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", 列, re.S)]
        if not any(re.fullmatch(r"[A-Z]{2}F", x) for x in 格):
            continue
        碼 = next((x for x in 格 if re.fullmatch(r"\d{4}", x)), None)
        if 碼:
            i = 格.index(碼)
            列們[碼] = 格[i + 1] if i + 1 < len(格) else ""
    if len(列們) < 100:
        print(f"個股期貨標的只解析到 {len(列們)} 檔，略過")
        return
    pd.DataFrame({"code": list(列們), "name": list(列們.values())}).to_csv(資料夾 / "stock_futures.csv", index=False)
    print(f"個股期貨標的完成：{len(列們)} 檔")


def 抓期貨保證金():
    """期交所「股價指數類保證金一覽表」的大台、小台、微台原始／維持保證金 → data/futures_margin.csv。
    不用 lxml：找到商品名稱後面的三個數字，最大＝原始、中間＝維持（最小是結算保證金）。"""
    import re
    try:
        r = requests.get("https://www.taifex.com.tw/cht/5/indexMarging", headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        文 = re.sub(r"<[^>]+>", " ", r.text)
    except Exception as 錯誤:
        print(f"期貨保證金失敗：{錯誤}")
        return
    列們 = []
    for 名, 產品 in (("臺股期貨", "大台（TX）"), ("小型臺指", "小台（MTX）"), ("微型臺指", "微台（TMF）")):
        m = re.search(名 + r"[^0-9]{0,40}((?:[0-9][0-9,]{3,}\s+){2}[0-9][0-9,]{3,})", 文)
        if not m:
            continue
        數 = sorted(int(x.replace(",", "")) for x in m.group(1).split())
        列們.append({"product": 產品, "initial": 數[2], "maintenance": 數[1], "date": f"{dt.date.today():%Y-%m-%d}"})
    if len(列們) < 3:
        print(f"期貨保證金只解析到 {len(列們)} 項，略過（網站沿用內建數字）")
        return
    pd.DataFrame(列們).to_csv(資料夾 / "futures_margin.csv", index=False)
    print("期貨保證金完成：" + "、".join(f"{x['product']} {x['initial']:,}" for x in 列們))


美股代號 = {"^SOX": "費城半導體", "^IXIC": "那斯達克", "^GSPC": "S&P 500", "^DJI": "道瓊", "^VIX": "VIX",
          "TSM": "台積電 ADR", "NVDA": "輝達", "AAPL": "蘋果", "AMD": "超微", "AVGO": "博通", "MU": "美光",
          "TSLA": "特斯拉", "^N225": "日經 225", "^KS11": "韓國綜合", "LITE": "Lumentum", "COHR": "Coherent",
          # 全球風險燈（總經區塊）
          "DX-Y.NYB": "美元指數", "CL=F": "原油", "HYG": "高收益債 HYG", "^TNX": "美債10年殖利率",
          # 財報關注的其他龍頭（美股財報 → 台股隔日反應用）
          "MSFT": "微軟", "GOOGL": "Alphabet", "AMZN": "亞馬遜", "META": "Meta", "ORCL": "甲骨文", "QCOM": "高通",
          "INTC": "英特爾", "AMAT": "應用材料", "LRCX": "科林研發", "ASML": "艾司摩爾", "SMCI": "美超微", "DELL": "戴爾",
          "ARM": "安謀", "MRVL": "邁威爾", "ANET": "Arista"}
財報關注 = {"NVDA": "輝達", "AAPL": "蘋果", "MSFT": "微軟", "GOOGL": "Alphabet", "AMZN": "亞馬遜", "META": "Meta",
          "TSLA": "特斯拉", "AMD": "超微", "AVGO": "博通", "MU": "美光", "QCOM": "高通", "INTC": "英特爾",
          "AMAT": "應用材料", "LRCX": "科林研發", "KLAC": "科磊", "ASML": "艾司摩爾", "TSM": "台積電 ADR",
          "SMCI": "美超微", "DELL": "戴爾", "HPE": "慧與", "ORCL": "甲骨文", "ARM": "安謀", "MRVL": "邁威爾", "LITE": "Lumentum", "COHR": "Coherent",
          "CSCO": "思科", "ANET": "Arista", "TXN": "德州儀器", "NXPI": "恩智浦", "ON": "安森美", "WDC": "威騰"}


def 抓美股日線(範圍="2y"):
    """美股指數、VIX、台股供應鏈龍頭的每日收盤 → data/us_daily.csv（date, symbol, name, close；date 是美股交易日）。"""
    def 抓(符號):
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(符號)}"
                             f"?range={範圍}&interval=1d", headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            結果 = r.json()["chart"]["result"][0]
            時區 = 結果["meta"].get("gmtoffset", 0)
            時間們 = 結果["timestamp"]
            盤中 = 結果["meta"].get("currentTradingPeriod", {}).get("regular", {})
            if 盤中 and 盤中.get("start", 0) <= time.time() < 盤中.get("end", 0) and 時間們[-1] >= 盤中["start"]:
                時間們 = 時間們[:-1]  # 美股還沒收盤，最後一根是盤中價，先不存（收盤後下次更新再補）
            列們 = [{"date": dt.datetime.utcfromtimestamp(時 + 時區).strftime("%Y-%m-%d"), "symbol": 符號,
                    "name": 美股代號[符號], "close": round(收, 4)}
                   for 時, 收 in zip(時間們, 結果["indicators"]["quote"][0]["close"]) if 收]
            return 列們
        except Exception as 錯誤:
            print(f"美股 {符號} 失敗：{錯誤}")
            return []
    with ThreadPoolExecutor(6) as 工人:
        列們 = [x for 批 in 工人.map(抓, 美股代號) for x in 批]
    if not 列們:
        print("美股日線沒有資料")
        return
    檔 = 資料夾 / "us_daily.csv"
    表 = pd.DataFrame(列們)
    if 檔.exists():
        表 = pd.concat([pd.read_csv(檔), 表])
    表 = 表.drop_duplicates(["date", "symbol"], keep="last").sort_values(["symbol", "date"])
    表 = 表[表["date"] >= (dt.date.today() - dt.timedelta(days=800)).isoformat()]
    表.to_csv(檔, index=False)
    print(f"美股日線完成：{表['symbol'].nunique()} 檔，最新 {表['date'].max()}")


def 抓台指VIX():
    """期交所臺指選擇權波動率指數 → data/tw_vix.csv（2026-11-20 網紅摘要：台指 VIX 超過 40% 歷史上多是長線買點）。"""
    import lab1120
    lab1120.抓台指VIX()


def 抓ODM存貨():
    """鴻海、廣達、緯創的存貨 → data/fundamental/odm_inventory.csv（ODM 存貨銷售比）。"""
    import lab1120
    lab1120.抓ODM存貨()


def 抓VIX長線():
    """VIX 從 1990 年起的每日收盤 → data/vix_long.csv（股癌 EP712：VIX 跳升之後美股、台股怎麼走）。約 150KB。"""
    try:
        r = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX"
                         f"?period1=631152000&period2={int(time.time())}&interval=1d",  # 1990-01-01 起
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
        結果 = r.json()["chart"]["result"][0]
        時區 = 結果["meta"].get("gmtoffset", 0)
        新 = pd.DataFrame([{"date": dt.datetime.utcfromtimestamp(時 + 時區).strftime("%Y-%m-%d"), "close": round(收, 2)}
                          for 時, 收 in zip(結果["timestamp"], 結果["indicators"]["quote"][0]["close"]) if 收])
    except Exception as 錯誤:
        print(f"VIX 長線失敗：{錯誤}")
        return
    檔 = 資料夾 / "vix_long.csv"
    舊 = pd.read_csv(檔, dtype={"date": str}) if 檔.exists() else pd.DataFrame(columns=["date", "close"])
    if len(新) < 0.9 * len(舊):  # Yahoo 偶爾只回一段，別把舊資料蓋掉
        新 = pd.concat([舊, 新])
    表 = 新.drop_duplicates("date", keep="last").sort_values("date")
    表.to_csv(檔, index=False)
    print(f"VIX 長線完成：{len(表)} 筆（{表['date'].min()}～{表['date'].max()}）")


def 抓美股K線(範圍="2y"):
    """費半、那斯達克的每日開高低收 → data/us_ohlc.csv（找未回補的跳空缺口用；date 是美股交易日）。"""
    列們 = []
    for 符號 in ("^SOX", "^IXIC"):
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(符號)}"
                             f"?range={範圍}&interval=1d", headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            結果 = r.json()["chart"]["result"][0]
            時區 = 結果["meta"].get("gmtoffset", 0)
            時間們 = 結果["timestamp"]
            盤中 = 結果["meta"].get("currentTradingPeriod", {}).get("regular", {})
            if 盤中 and 盤中.get("start", 0) <= time.time() < 盤中.get("end", 0) and 時間們[-1] >= 盤中["start"]:
                時間們 = 時間們[:-1]  # 還沒收盤的最後一根先不存
            q = 結果["indicators"]["quote"][0]
            for i, 時 in enumerate(時間們):
                if all(q[k][i] for k in ("open", "high", "low", "close")):
                    列們.append({"date": dt.datetime.utcfromtimestamp(時 + 時區).strftime("%Y-%m-%d"), "symbol": 符號,
                              "open": round(q["open"][i], 2), "high": round(q["high"][i], 2),
                              "low": round(q["low"][i], 2), "close": round(q["close"][i], 2)})
        except Exception as 錯誤:
            print(f"美股K線 {符號} 失敗：{錯誤}")
    if not 列們:
        return
    表 = pd.DataFrame(列們).drop_duplicates(["date", "symbol"], keep="last").sort_values(["symbol", "date"])
    表.to_csv(資料夾 / "us_ohlc.csv", index=False)
    print(f"美股K線完成：{len(表)} 筆")


def 抓費半長線():
    """費半、S&P 500 從 1994 年起的每日收盤 → data/sox_long.csv（算費半距歷史高點的回撤、歷年大跌後表現）。
    us_daily.csv 只留 2 年，這個檔只放兩個指數，約 300KB。"""
    列們 = []
    for 符號 in ("^SOX", "^GSPC"):
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(符號)}"
                             f"?period1=757382400&period2={int(time.time())}&interval=1d",  # 1994-01-01 起；range=max 會變成月線
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
            結果 = r.json()["chart"]["result"][0]
            時區 = 結果["meta"].get("gmtoffset", 0)
            時間們, 收們 = 結果["timestamp"], 結果["indicators"]["quote"][0]["close"]
            盤中 = 結果["meta"].get("currentTradingPeriod", {}).get("regular", {})
            if 盤中 and 盤中.get("start", 0) <= time.time() < 盤中.get("end", 0) and 時間們[-1] >= 盤中["start"]:
                時間們, 收們 = 時間們[:-1], 收們[:-1]  # 美股還沒收盤，最後一根是盤中價先不存（12/04 曾把盤中 9,445 當收盤，實際 9,362）
            列們 += [{"date": dt.datetime.utcfromtimestamp(時 + 時區).strftime("%Y-%m-%d"), "symbol": 符號, "close": round(收, 2)}
                    for 時, 收 in zip(時間們, 收們) if 收]
        except Exception as 錯誤:
            print(f"費半長線 {符號} 失敗：{錯誤}")
    if not 列們:
        return
    表 = pd.DataFrame(列們)
    表 = 表[表["date"] >= "1994-01-01"].drop_duplicates(["date", "symbol"], keep="last").sort_values(["symbol", "date"])
    表.to_csv(資料夾 / "sox_long.csv", index=False)
    print(f"費半長線完成：{len(表)} 筆（{表['date'].min()}～{表['date'].max()}）")


def _表格列(html):
    """把 HTML 表格拆成每列的儲存格文字（不靠 lxml）。"""
    import html as 轉碼
    import re
    列們 = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S | re.I):
        格們 = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, flags=re.S | re.I)
        列們.append([re.sub(r"\s+", "", 轉碼.unescape(re.sub(r"<[^>]+>", "", g))) for g in 格們])
    return 列們


def _解析夜盤法人(html, 日期):
    """期交所「盤後交易時段三大法人－區分各期貨契約」頁面 → 台指期、小台、微台三種的各法人多、空、淨交易口數。"""
    商品們 = {"臺股期貨": "TX", "小型臺指期貨": "MTX", "微型臺指期貨": "TMF"}
    身份們 = {"自營商": "dealer", "投信": "trust", "外資": "foreign", "外資及陸資": "foreign"}
    結果, 商品 = [], None
    for 格們 in _表格列(html):
        名格 = [g for g in 格們 if "期貨" in g and g not in 身份們]
        if 名格:  # 這列開始一個新商品（有 rowspan 的第一列）；不是台指三兄弟就略過（電子期、股票期貨…）
            商品 = next((代 for 名, 代 in 商品們.items() if 名 in 名格[0]), None)
        身 = next((i for i, g in enumerate(格們) if g in 身份們), None)
        if 商品 is None or 身 is None:
            continue
        數們 = []
        for g in 格們[身 + 1:]:
            try:
                數們.append(float(g.replace(",", "")))
            except ValueError:
                pass
        if len(數們) >= 6:
            結果.append({"date": 日期, "product": 商品, "who": 身份們[格們[身]],
                       "long": int(數們[0]), "short": int(數們[2]), "net": int(數們[4]), "net_amt": int(數們[5])})
    return 結果


def 抓夜盤法人(天數=12):
    """期交所夜盤（15:00～隔天 05:00）三大法人交易口數 → data/futures_night.csv。
    這是「夜盤當次買賣」不是未平倉；期交所把夜盤歸到下一個交易日，所以日期是夜盤結束後那個交易日。"""
    檔 = 資料夾 / "futures_night.csv"
    舊 = pd.read_csv(檔) if 檔.exists() else pd.DataFrame(columns=["date"])
    有了 = set(舊["date"].astype(str))
    今天 = dt.datetime.now(台北時區).date()
    列們 = []
    for 差 in range(天數, -1, -1):
        日 = 今天 - dt.timedelta(days=差)
        if 日.weekday() >= 5 or 日.isoformat() in 有了:
            continue
        try:
            time.sleep(3)
            r = requests.post("https://www.taifex.com.tw/cht/3/futContractsDateAh", headers=標頭, timeout=60,
                              data={"queryType": "1", "goDay": "", "doQuery": "1", "dateaddcnt": "",
                                    "queryDate": f"{日:%Y/%m/%d}", "commodityId": ""})
            r.encoding = "utf-8"
            新 = _解析夜盤法人(r.text, 日.isoformat())
            if 新:
                列們 += 新
            else:
                print(f"夜盤法人 {日} 沒有資料（休市或尚未公布）")
        except Exception as 錯誤:
            print(f"夜盤法人 {日} 失敗：{錯誤}")
    if not 列們:
        return
    表 = pd.concat([舊, pd.DataFrame(列們)]).drop_duplicates(["date", "product", "who"], keep="last").sort_values(["date", "product", "who"])
    表 = 表[表["date"].astype(str) >= (今天 - dt.timedelta(days=400)).isoformat()]
    數欄 = ["long", "short", "net", "net_amt"]
    表[數欄] = 表[數欄].astype("int64")
    表.to_csv(檔, index=False)
    print(f"夜盤法人完成：最新 {表['date'].max()}，共 {表['date'].nunique()} 天")


def 抓指數K線(年數=5):
    """加權指數（證交所 MI_5MINS_HIST）與櫃買指數（櫃買中心 indexInfo/inx）每日開高低收 → data/index_ohlc.csv。
    兩個來源都是一次一個月；第一次會補 5 年，之後只抓上個月和這個月。"""
    檔 = 資料夾 / "index_ohlc.csv"
    舊 = pd.read_csv(檔, dtype={"symbol": str}) if 檔.exists() else pd.DataFrame(columns=["date", "symbol"])
    今天 = dt.datetime.now(台北時區).date()
    最早 = (今天.replace(day=1) - dt.timedelta(days=365 * 年數)).replace(day=1)
    列們 = []
    for 代號, 網址 in (("TAIEX", "https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={:%Y%m}01&response=json"),
                     ("TPEX", "https://www.tpex.org.tw/www/zh-tw/indexInfo/inx?date={:%Y/%m}/01&response=json")):
        已有 = set(舊.loc[舊["symbol"] == 代號, "date"].str[:7])
        月 = 最早
        失敗 = 0
        while 月 <= 今天:
            # 已經有的月份跳過，只重抓最近兩個月（這個月每天都在增加）
            if f"{月:%Y-%m}" not in 已有 or (今天 - 月).days < 40:
                try:
                    r = requests.get(網址.format(月), headers=標頭, timeout=30)
                    for _, 欄位, 資料 in 取得表格(r.json()):
                        if "最高" not in "".join(欄位):
                            continue
                        for 列 in 資料:
                            日 = str(列[0]).strip()
                            年, 月份, 日子 = re.split(r"[/-]", 日)
                            年 = int(年) + (1911 if int(年) < 1000 else 0)
                            數 = [轉數字(x) for x in 列[1:5]]
                            if all(pd.notna(x) and x > 0 for x in 數):
                                列們.append({"date": f"{年}-{int(月份):02d}-{int(日子):02d}", "symbol": 代號,
                                            "open": 數[0], "high": 數[1], "low": 數[2], "close": 數[3]})
                        break
                except Exception as 錯誤:
                    失敗 += 1
                    print(f"{代號} {月:%Y-%m} 指數 K 線失敗：{錯誤}")
                    if 失敗 >= 3:
                        break
                time.sleep(2)
            月 = (月 + dt.timedelta(days=32)).replace(day=1)
    if not 列們:
        print("指數 K 線沒有新資料")
        return
    表 = pd.concat([舊, pd.DataFrame(列們)]).drop_duplicates(["date", "symbol"], keep="last")
    表 = 表[表["date"] >= 最早.isoformat()].sort_values(["symbol", "date"])
    表.to_csv(檔, index=False)
    print(f"指數 K 線完成：{len(表)} 筆，最新 {表['date'].max()}")


def 抓指數長期(起年=2000, 每次月數=40):
    """加權指數 2000 年以來的每日收盤 → data/index_long.csv，給國安基金歷次護盤回測補長歷史。
    證交所 MI_5MINS_HIST 一次一個月；每天最多補 每次月數 個月（約 2 分鐘），補完就不再抓。"""
    檔 = 資料夾 / "index_long.csv"
    舊 = pd.read_csv(檔, dtype={"date": str}) if 檔.exists() else pd.DataFrame(columns=["date", "close"])
    已有 = set(舊["date"].str[:7])
    今天 = dt.datetime.now(台北時區).date()
    尾 = (今天.replace(day=1) - dt.timedelta(days=365 * 5 + 40)).replace(day=1)
    月, 列們, 抓了 = dt.date(起年, 1, 1), [], 0
    while 月 < 尾 and 抓了 < 每次月數:
        if f"{月:%Y-%m}" not in 已有:
            try:
                r = requests.get(f"https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={月:%Y%m}01&response=json", headers=標頭, timeout=30)
                for _, 欄位, 資料 in 取得表格(r.json()):
                    if "最高" not in "".join(欄位):
                        continue
                    for 列 in 資料:
                        年, 月份, 日子 = re.split(r"[/-]", str(列[0]).strip())
                        年 = int(年) + (1911 if int(年) < 1000 else 0)
                        收 = 轉數字(列[4])
                        if pd.notna(收) and 收 > 0:
                            列們.append({"date": f"{年}-{int(月份):02d}-{int(日子):02d}", "close": 收})
                    break
                抓了 += 1
            except Exception as 錯誤:
                print(f"{月:%Y-%m} 長期指數失敗：{錯誤}")
                抓了 += 1
            time.sleep(2)
        月 = (月 + dt.timedelta(days=32)).replace(day=1)
    if not 列們:
        print("長期指數沒有新資料")
        return
    表 = pd.concat([舊, pd.DataFrame(列們)]).drop_duplicates("date", keep="last").sort_values("date")
    表.to_csv(檔, index=False)
    print(f"長期指數：{len(表)} 筆，{表['date'].min()} ～ {表['date'].max()}")


def 抓經濟行事曆():
    """ForexFactory 本週、下週的經濟數據（只留美、中、日、歐、英的中高重要性）→ data/econ_calendar.csv。
    欄位：date（台北時間）、time、country、title、impact、forecast、previous、actual。"""
    列們 = []
    for 週 in ("thisweek", "nextweek"):
        try:
            r = requests.get(f"https://nfs.faireconomy.media/ff_calendar_{週}.json", headers={"User-Agent": "Mozilla/5.0"},
                             timeout=30)
            if r.status_code != 200:
                print(f"經濟行事曆 {週}：HTTP {r.status_code}")
                continue
            for x in r.json():
                if x.get("country") not in ("USD", "CNY", "JPY", "EUR", "GBP") or x.get("impact") not in ("High", "Medium"):
                    continue
                時 = pd.Timestamp(x["date"]).tz_convert("Asia/Taipei")
                列們.append({"date": f"{時:%Y-%m-%d}", "time": f"{時:%H:%M}", "country": x["country"],
                            "title": x.get("title", ""), "impact": x["impact"], "forecast": x.get("forecast", ""),
                            "previous": x.get("previous", ""), "actual": x.get("actual", "")})
        except Exception as 錯誤:
            print(f"經濟行事曆 {週} 失敗：{錯誤}")
    if not 列們:
        print("經濟行事曆沒有資料")
        return
    檔 = 資料夾 / "econ_calendar.csv"
    表 = pd.DataFrame(列們)
    if 檔.exists():
        表 = pd.concat([pd.read_csv(檔, dtype=str), 表.astype(str)])
    表 = 表.drop_duplicates(["date", "time", "country", "title"], keep="last").sort_values(["date", "time"])
    表 = 表[表["date"] >= (dt.date.today() - dt.timedelta(days=120)).isoformat()]
    表.to_csv(檔, index=False)
    print(f"經濟行事曆完成：{len(表)} 筆，最新 {表['date'].max()}")


def 抓美股財報(天數=35):
    """Nasdaq 財報行事曆：未來 天數 天內，台股供應鏈相關美股龍頭的財報日 → data/us_earnings.csv。"""
    今天 = dt.date.today()
    def 抓(日):
        try:
            r = requests.get(f"https://api.nasdaq.com/api/calendar/earnings?date={日:%Y-%m-%d}", timeout=30,
                             headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "application/json"})
            列們 = (r.json().get("data") or {}).get("rows") or []
            return [{"date": f"{日:%Y-%m-%d}", "symbol": x["symbol"], "name": 財報關注[x["symbol"]],
                     "time": {"time-pre-market": "盤前", "time-after-hours": "盤後"}.get(x.get("time"), "")}
                    for x in 列們 if x.get("symbol") in 財報關注]
        except Exception as 錯誤:
            print(f"財報 {日} 失敗：{錯誤}")
            return None
    日們 = [今天 + dt.timedelta(days=i) for i in range(天數) if (今天 + dt.timedelta(days=i)).weekday() < 5]
    with ThreadPoolExecutor(4) as 工人:
        結果 = list(工人.map(抓, 日們))
    if all(x is None for x in 結果):
        print("美股財報全部失敗")
        return
    新 = pd.DataFrame([x for 批 in 結果 if 批 for x in 批], columns=["date", "symbol", "name", "time"])
    檔 = 資料夾 / "us_earnings.csv"
    舊 = pd.read_csv(檔, dtype=str) if 檔.exists() else pd.DataFrame(columns=新.columns)
    舊 = 舊[(舊["date"] < 今天.isoformat()) & (舊["date"] >= (今天 - dt.timedelta(days=120)).isoformat())]  # 過去的留著，未來的以這次為準
    表 = pd.concat([舊, 新.astype(str)]).drop_duplicates(["date", "symbol"], keep="last").sort_values("date")
    表.to_csv(檔, index=False)
    print(f"美股財報完成：未來 {len(新)} 筆")


# ---------- 新資料：外資持股比、當沖、選擇權籌碼、財報體質、公司事件、新股申購 ----------
def _期交所分段(檔, 天數, 下載, 名稱):
    """期交所資料一次抓 30 天一段：從 檔 最後一天接著補（第一次補近 天數 天），下載(起, 迄) 回傳 DataFrame（要有 date 欄）或 None。"""
    舊 = pd.read_csv(檔) if 檔.exists() else pd.DataFrame()
    有資料 = [d for d, 狀態 in 讀狀態().items() if 狀態 == "ok"]
    if not 有資料:
        return
    今天 = pd.Timestamp(max(有資料)).date()
    起 = (pd.Timestamp(舊["date"].max()).date() + dt.timedelta(days=1)) if len(舊) else 今天 - dt.timedelta(days=天數)
    列們 = []
    while 起 <= 今天:
        迄 = min(起 + dt.timedelta(days=30), 今天)
        t = 下載(起, 迄)
        if t is None:
            break  # 缺一段就先停，下次從缺的那天接著補
        列們.append(t)
        起 = 迄 + dt.timedelta(days=1)
    if not 列們:
        print(f"{名稱}沒有新資料")
        return
    表 = pd.concat([舊] + 列們).drop_duplicates("date", keep="last").sort_values("date")
    表.to_csv(檔, index=False)
    print(f"{名稱}完成，共 {len(表)} 天（最新 {表['date'].max()}）")


def 抓選擇權():
    """臺指選擇權：Put/Call Ratio → options_pc.csv；三大法人買賣權未平倉 → options_inst.csv；
    最新一天各履約價未平倉量（最近月份與最近一週）→ options_oi.csv（保留 20 天）。"""
    def PC(起, 迄):
        t = _期交所下載("https://www.taifex.com.tw/cht/3/pcRatioDown",
                       {"queryStartDate": f"{起:%Y/%m/%d}", "queryEndDate": f"{迄:%Y/%m/%d}"}, f"P/C ratio {起}～{迄}")
        if t is None:
            return None
        t.columns = [str(c).strip() for c in t.columns]
        return pd.DataFrame({"date": pd.to_datetime(t["日期"]).dt.strftime("%Y-%m-%d"),
                             "put_vol": t["賣權成交量"], "call_vol": t["買權成交量"], "pc_vol": t["買賣權成交量比率%"],
                             "put_oi": t["賣權未平倉量"], "call_oi": t["買權未平倉量"], "pc_oi": t["買賣權未平倉量比率%"]})

    def 法人(起, 迄):
        t = _期交所下載("https://www.taifex.com.tw/cht/3/callsAndPutsDateDown",
                       {"queryStartDate": f"{起:%Y/%m/%d}", "queryEndDate": f"{迄:%Y/%m/%d}", "commodityId": "TXO"},
                       f"選擇權法人 {起}～{迄}")
        if t is None:
            return None
        t.columns = [str(c).strip() for c in t.columns]
        身份 = {"外資及陸資": "foreign", "投信": "trust", "自營商": "dealer"}
        t = t.assign(date=pd.to_datetime(t["日期"]).dt.strftime("%Y-%m-%d"),
                     who=t["身份別"].astype(str).str.strip().map(身份),
                     cp=t["買賣權別"].astype(str).str.strip().str.upper().map({"CALL": "call", "PUT": "put"}))
        t = t.dropna(subset=["who", "cp"])
        t["欄"] = t["who"] + "_" + t["cp"]
        口 = t.pivot_table(index="date", columns="欄", values="未平倉口數買賣淨額", aggfunc="sum").add_suffix("_oi")
        額 = t.pivot_table(index="date", columns="欄", values="未平倉契約金額買賣淨額(千元)", aggfunc="sum").add_suffix("_amt")
        return 口.join(額).reset_index()

    _期交所分段(資料夾 / "options_pc.csv", 400, PC, "選擇權 P/C ratio")
    _期交所分段(資料夾 / "options_inst.csv", 400, 法人, "選擇權三大法人")

    有資料 = [d for d, 狀態 in 讀狀態().items() if 狀態 == "ok"]
    if not 有資料:
        return
    日 = pd.Timestamp(max(有資料))
    t = _期交所下載("https://www.taifex.com.tw/cht/3/dlOptDataDown",
                   {"down_type": "1", "commodity_id": "TXO", "commodity_id2": "",
                    "queryStartDate": f"{日:%Y/%m/%d}", "queryEndDate": f"{日:%Y/%m/%d}"}, "選擇權每日行情")
    if t is None:
        return
    t.columns = [str(c).strip() for c in t.columns]
    t = t[(t["契約"].astype(str).str.strip() == "TXO") & (t["交易時段"].astype(str).str.strip() == "一般")]
    t = t.assign(expiry=t["到期月份(週別)"].astype(str).str.strip(),
                 strike=pd.to_numeric(t["履約價"], errors="coerce"),
                 cp=t["買賣權"].astype(str).str.strip().map({"買權": "call", "賣權": "put"}),
                 oi=pd.to_numeric(t["未沖銷契約數"], errors="coerce"),
                 end=pd.to_datetime(t["契約到期日"].astype(str).str.strip(), format="%Y%m%d", errors="coerce"))
    t = t.dropna(subset=["strike", "cp", "oi"])
    t = t[t["end"].isna() | (t["end"] >= 日)]
    月 = sorted(x for x in t["expiry"].unique() if re.fullmatch(r"\d{6}", x))
    到期 = t.dropna(subset=["end"]).groupby("expiry")["end"].min().sort_values()
    要 = {("month", 月[0])} if 月 else set()
    if len(到期):
        要.add(("week", 到期.index[0]))
    列們 = []
    for 類, 契 in 要:
        s = t[t["expiry"] == 契]
        列們.append(s.assign(kind=類, date=f"{日:%Y-%m-%d}")[["date", "kind", "expiry", "cp", "strike", "oi"]])
    if not 列們:
        return
    新 = pd.concat(列們)
    新 = 新[新["oi"] > 0]
    檔 = 資料夾 / "options_oi.csv"
    舊 = pd.read_csv(檔, dtype={"expiry": str}) if 檔.exists() else pd.DataFrame(columns=新.columns)
    表 = pd.concat([舊[舊["date"] != f"{日:%Y-%m-%d}"], 新])
    表 = 表[表["date"].isin(sorted(表["date"].unique())[-20:])]
    表.sort_values(["date", "kind", "cp", "strike"]).to_csv(檔, index=False)
    print(f"選擇權未平倉分布完成（{日:%Y-%m-%d}，{'、'.join(f'{k} {e}' for k, e in sorted(要))}）")


def 抓新股申購():
    """證交所「公開申購公告－抽籤日程表」今年與去年 → data/ipo.csv（不含公債）。"""
    今年 = dt.datetime.now(台北時區).year
    列們 = []
    for 年 in (今年 - 1, 今年):
        資料 = 證交所(f"https://www.twse.com.tw/rwd/zh/announcement/publicForm?date={年}0101&response=json")
        if not 資料 or 資料.get("stat") != "OK":
            continue
        欄 = [str(f).strip() for f in 資料["fields"]]
        for 列 in 資料.get("data", []):
            x = dict(zip(欄, [str(v).strip() for v in 列]))
            if "債" in x.get("發行市場", "") or not re.fullmatch(代號格式, x.get("證券代號", "")):
                continue
            數 = lambda k: 轉數字(x.get(k, ""))
            列們.append({"draw_date": _民國日期(x.get("抽籤日期")), "code": x["證券代號"], "name": x.get("證券名稱", ""),
                        "market": x.get("發行市場", ""), "start": _民國日期(x.get("申購開始日")),
                        "end": _民國日期(x.get("申購結束日")), "shares": 數("實際承銷股數") or 數("承銷股數"),
                        "price": 數("實際承銷價(元)") or 數("承銷價(元)"), "list_date": _民國日期(x.get("撥券日期(上市、上櫃日期)")),
                        "broker": x.get("主辦券商", ""), "apply_shares": 數("申購股數"), "qualified": 數("總合格件"),
                        "win_rate": 數("中籤率(%)"), "cancelled": x.get("取消公開抽籤", "")})
    if 列們:
        表 = pd.DataFrame(列們).dropna(subset=["draw_date"]).drop_duplicates(["code", "draw_date"], keep="last")
        表.sort_values("draw_date").to_csv(資料夾 / "ipo.csv", index=False)
        print(f"新股申購完成，共 {len(表)} 筆")


def _外資持股一天(日):
    """某一天上市＋上櫃的外資持股比率（%）→ DataFrame(code, ratio)，那天沒資料回傳空表。"""
    列們 = []
    資料 = 證交所(f"https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date={日:%Y%m%d}&selectType=ALLBUT0999&response=json")
    if 資料 and 資料.get("stat") == "OK":
        for _, 欄, 列 in 取得表格(資料):
            if "證券代號" in 欄 and "全體外資及陸資持股比率" in 欄:
                for x in 列:
                    列們.append((str(x[欄.index("證券代號")]).strip(), 轉數字(x[欄.index("全體外資及陸資持股比率")])))
    time.sleep(3)
    try:
        r = requests.post("https://www.tpex.org.tw/www/zh-tw/insti/qfii", headers=標頭, timeout=30,
                          data={"date": f"{日:%Y/%m/%d}", "response": "json"})
        for _, 欄, 列 in 取得表格(r.json()):
            代 = next((c for c in 欄 if c == "代號"), None)
            比 = next((c for c in 欄 if c.startswith("僑外資及陸資持股比率")), None)
            if 代 and 比:
                for x in 列:
                    列們.append((str(x[欄.index(代)]).strip(), 轉數字(str(x[欄.index(比)]).replace("%", ""))))
    except Exception as 錯誤:
        print(f"  櫃買外資持股 {日} 失敗：{錯誤}")
    t = pd.DataFrame(列們, columns=["code", "ratio"])
    return t[t["code"].str.fullmatch(代號格式)].dropna().drop_duplicates("code")


def 抓外資持股(天數=40):
    """每天上市櫃個股外資持股比率 → data/qfii.csv.gz（date, code, ratio），保留約一年；第一次補近 天數 個交易日。"""
    檔 = 資料夾 / "qfii.csv.gz"
    舊 = pd.read_csv(檔, dtype={"code": str}) if 檔.exists() else pd.DataFrame(columns=["date", "code", "ratio"])
    有 = set(舊["date"])
    交易日 = sorted(d for d, 狀態 in 讀狀態().items() if 狀態 == "ok")[-天數:]
    缺 = [pd.Timestamp(d) for d in 交易日 if f"{pd.Timestamp(d):%Y-%m-%d}" not in 有][::-1]
    新們 = []
    for 日 in 缺:
        t = _外資持股一天(日)
        if len(t) > 500:
            新們.append(t.assign(date=f"{日:%Y-%m-%d}"))
    if not 新們:
        print("外資持股沒有新資料")
        return
    表 = pd.concat([舊] + 新們)[["date", "code", "ratio"]]
    表 = 表[表["date"] >= f"{pd.Timestamp.now() - pd.Timedelta(days=370):%Y-%m-%d}"]
    表.drop_duplicates(["date", "code"], keep="last").sort_values(["date", "code"]).to_csv(
        檔, index=False, compression="gzip")
    print(f"外資持股完成，共 {表['date'].nunique()} 天（新增 {len(新們)} 天）")


def 抓當沖(天數=20):
    """上市個股當沖成交股數（證交所 TWTB4U）→ data/daytrade.csv.gz（date, code, shares, buy, sell，保留約半年）；
    上市、上櫃整體當沖比重 → data/daytrade_market.csv。第一次補近 天數 個交易日。櫃買沒有提供個股當沖量。"""
    檔 = 資料夾 / "daytrade.csv.gz"
    市檔 = 資料夾 / "daytrade_market.csv"
    舊 = pd.read_csv(檔, dtype={"code": str}) if 檔.exists() else pd.DataFrame(columns=["date", "code", "shares", "buy", "sell"])
    市舊 = pd.read_csv(市檔) if 市檔.exists() else pd.DataFrame(columns=["date", "market", "vol_pct", "value_pct"])
    有 = set(舊["date"])
    交易日 = sorted(d for d, 狀態 in 讀狀態().items() if 狀態 == "ok")[-天數:]
    新們, 市們 = [], []
    for d in reversed(交易日):
        日 = pd.Timestamp(d)
        if f"{日:%Y-%m-%d}" in 有:
            continue
        資料 = 證交所(f"https://www.twse.com.tw/rwd/zh/dayTrading/TWTB4U?date={日:%Y%m%d}&selectType=All&response=json")
        if not 資料 or 資料.get("stat") != "OK":
            continue
        for _, 欄, 列 in 取得表格(資料):
            if "證券代號" in 欄 and "當日沖銷交易成交股數" in 欄:
                t = pd.DataFrame(列, columns=欄)
                新們.append(pd.DataFrame({"date": f"{日:%Y-%m-%d}", "code": t["證券代號"].astype(str).str.strip(),
                                         "shares": t["當日沖銷交易成交股數"].map(轉數字),
                                         "buy": t["當日沖銷交易買進成交金額"].map(轉數字),
                                         "sell": t["當日沖銷交易賣出成交金額"].map(轉數字)}))
            elif "當日沖銷交易總成交股數占市場比重%" in 欄 and 列:
                x = dict(zip(欄, 列[0]))
                市們.append({"date": f"{日:%Y-%m-%d}", "market": "上市",
                            "vol_pct": 轉數字(x["當日沖銷交易總成交股數占市場比重%"]),
                            "value_pct": 轉數字(x.get("當日沖銷交易總買進成交金額占市場比重%", ""))})
    資料 = 櫃買("https://www.tpex.org.tw/openapi/v1/tpex_intraday_trading_statistics")
    for x in 資料 or []:
        日 = _民國日期(x.get("Date"))
        if 日:
            市們.append({"date": 日, "market": "上櫃",
                        "vol_pct": 轉數字(str(x.get("DayTradingVolumeOfTheMarket", "")).replace("%", "")),
                        "value_pct": 轉數字(str(x.get("DayTradingValueOfBuyOfTheMarket", "")).replace("%", ""))})
    if 市們:
        市 = pd.concat([市舊, pd.DataFrame(市們)]).drop_duplicates(["date", "market"], keep="last")
        市.sort_values(["date", "market"]).to_csv(市檔, index=False)
    if not 新們:
        print("當沖沒有新資料")
        return
    表 = pd.concat([舊] + 新們)
    表 = 表[表["code"].str.fullmatch(代號格式) & (表["date"] >= f"{pd.Timestamp.now() - pd.Timedelta(days=190):%Y-%m-%d}")]
    表.drop_duplicates(["date", "code"], keep="last").sort_values(["date", "code"]).to_csv(
        檔, index=False, compression="gzip")
    print(f"當沖完成，共 {表['date'].nunique()} 天（新增 {len(新們)} 天）")


def _解析彙總(html, 欄們):
    """公開資訊觀測站「彙總報表」HTML（各產業一張表）→ DataFrame(code, 欄們的鍵)。
    欄們 = {輸出欄: [可能的表頭…]}，不同產業表頭不一樣，取第一個找得到的。"""
    去標籤 = lambda t: re.sub(r"<[^>]+>|&nbsp;|\s", "", t)
    列們 = []
    for 表 in re.findall(r"<table[^>]*>(.*?)</table>", html, re.S):
        標題 = [去標籤(t) for t in re.findall(r"<th[^>]*>(.*?)</th>", 表, re.S)]
        if "公司代號" not in 標題:
            continue
        位 = {鍵: next((標題.index(h) for h in 候選 if h in 標題), None) for 鍵, 候選 in 欄們.items()}
        for 列 in re.findall(r"<tr[^>]*>(.*?)</tr>", 表, re.S):
            格 = [去標籤(t) for t in re.findall(r"<td[^>]*>(.*?)</td>", 列, re.S)]
            if len(格) < len(標題) or not re.fullmatch(r"\d{4}", 格[標題.index("公司代號")]):
                continue
            列們.append({"code": 格[標題.index("公司代號")],
                        **{鍵: (轉數字(格[i]) if i is not None else None) for 鍵, i in 位.items()}})
    return pd.DataFrame(列們)


資產負債欄 = {"assets": ["資產總計", "資產總額"], "liabilities": ["負債總計", "負債總額"],
            "cur_assets": ["流動資產"], "cur_liab": ["流動負債"], "equity": ["權益總計", "權益總額"]}
現金流量欄 = {"cfo": ["營業活動之淨現金流入（流出）"], "cfi": ["投資活動之淨現金流入（流出）"],
            "cff": ["籌資活動之淨現金流入（流出）"], "cash_end": ["期末現金及約當現金餘額"]}


def 抓財報(季數=12):
    """各季資產負債表（季底餘額）與現金流量表（今年累計）彙總 → fundamental/balance.csv、cashflow.csv（千元）。
    已經有的季度不重抓（最近 2 季會重抓）。"""
    今天 = dt.date.today()
    for 頁, 檔名, 欄們, 名 in (("ajax_t163sb05", "balance.csv", 資產負債欄, "資產負債表"),
                            ("ajax_t163sb20", "cashflow.csv", 現金流量欄, "現金流量表")):
        檔案 = 資料夾 / "fundamental" / 檔名
        舊 = pd.read_csv(檔案, dtype={"code": str}) if 檔案.exists() else pd.DataFrame(columns=["code", "quarter"])
        已有 = set(舊["quarter"])
        年, 季 = 今天.year, (今天.month - 1) // 3 + 1
        新們 = []
        for i in range(季數):
            季 -= 1
            if 季 == 0:
                年, 季 = 年 - 1, 4
            季度 = f"{年}Q{季}"
            if 季度 in 已有 and i >= 2:
                continue
            for 類 in ("sii", "otc"):
                time.sleep(3)
                try:
                    r = requests.post(f"https://mopsov.twse.com.tw/mops/web/{頁}", headers=標頭, timeout=90,
                                      data={"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "isQuery": "Y",
                                            "TYPEK": 類, "year": str(年 - 1911), "season": f"{季:02d}"})
                    表 = _解析彙總(r.text, 欄們)
                    if len(表):
                        新們.append(表.assign(quarter=季度))
                        print(f"  {名} {季度} {類}：{len(表)} 家")
                except Exception as 錯誤:
                    print(f"  {名} {季度} {類} 失敗：{錯誤}")
        if 新們:
            表 = pd.concat([舊] + 新們).drop_duplicates(["code", "quarter"], keep="last").sort_values(["code", "quarter"])
            表.to_csv(檔案, index=False)
            print(f"{名}完成，共 {表['quarter'].nunique()} 季")


# ---------- 合約負債（預收款，看未來營收能見度） ----------
合約負債欄 = ["code", "quarter", "cl_cur", "cl_noncur", "src"]


def _解析合約負債(html):
    """公開資訊觀測站個別資產負債表（ajax_t164sb03）HTML → {季度: (流動, 非流動)}，千元。
    表頭依序有幾個「民國年月日」就有幾期（當季、去年底、去年同期；第四季只有今年底、去年底）。
    回傳 None 代表頁面不是正常財報（查詢過量、查無資料）；{} 代表有財報但沒有合約負債這行。"""
    去標籤 = lambda t: re.sub(r"<[^>]+>|&nbsp;|\s", "", t)
    if "會計項目" not in html:
        return None
    日期們 = []
    for 年, 月, _ in re.findall(r"(\d{2,3})年(\d{2})月(\d{2})日", html.split("會計項目", 1)[1][:3000]):
        季度 = f"{int(年) + 1911}Q{(int(月) - 1) // 3 + 1}"
        if 季度 not in 日期們:
            日期們.append(季度)
    結果 = {}
    for 列 in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        格 = [去標籤(t) for t in re.findall(r"<td[^>]*>(.*?)</td>", 列, re.S)]
        if not 格 or not 格[0].startswith("合約負債"):
            continue
        位 = 1 if "非流動" in 格[0] else 0
        數字們 = [轉數字(x) for x in 格[1::2]]  # 金額、%、金額、%…
        for 季度, 值 in zip(日期們, 數字們):
            舊 = 結果.get(季度, [None, None])
            if 舊[位] is None and 值 is not None:
                舊[位] = 值
            結果[季度] = 舊
    return {k: tuple(v) for k, v in 結果.items()}


def 抓合約負債(每次=200, 季數=2, 時限分鐘=30):
    """公開資訊觀測站個別資產負債表 → fundamental/contract.csv（code、quarter、cl_cur 流動、cl_noncur 非流動，千元；
    src=mops 觀測站、finmind 歷史補的只有流動）。彙總表 balance.csv 已經有某季、但這裡還沒有的公司才去抓，
    觀測站一家要 10～15 秒，每天最多 每次 家、時限分鐘 分鐘（財報季約兩週補完）；
    沒有合約負債這行的公司也記一列（金額空白），不會一直重抓。"""
    檔 = 資料夾 / "fundamental" / "contract.csv"
    舊 = pd.read_csv(檔, dtype={"code": str}) if 檔.exists() else pd.DataFrame(columns=合約負債欄)
    資 = pd.read_csv(資料夾 / "fundamental" / "balance.csv", dtype={"code": str})
    季們 = sorted(資["quarter"].unique())[-季數:]
    已抓 = set(zip(舊.loc[舊["src"] == "mops", "code"], 舊.loc[舊["src"] == "mops", "quarter"]))
    待 = [(c, q) for q in reversed(季們) for c in sorted(資.loc[資["quarter"] == q, "code"].unique())
         if re.fullmatch(r"[1-9]\d{3}", c) and (c, q) not in 已抓][:每次]
    if not 待:
        print("合約負債：都是最新的")
        return
    新們, 失敗, 開始 = [], 0, time.time()
    for c, q in 待:
        if time.time() - 開始 > 時限分鐘 * 60:
            print("合約負債：到時限，下次接著抓")
            break
        time.sleep(3)
        文字 = ""
        try:
            r = requests.post("https://mopsov.twse.com.tw/mops/web/ajax_t164sb03", headers=標頭, timeout=60,
                              data={"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "queryName": "co_id",
                                    "inpuType": "co_id", "TYPEK": "all", "isnew": "false", "co_id": c,
                                    "year": str(int(q[:4]) - 1911), "season": f"{int(q[-1]):02d}"})
            文字 = r.text
            結果 = _解析合約負債(文字)
        except requests.RequestException:
            結果 = None
        if 結果 is None:
            失敗 += 1
            if "過量" in 文字 or 失敗 >= 15:
                print("合約負債：觀測站擋查詢或連續失敗，下次再補")
                break
            continue
        失敗 = 0
        新們.append({"code": c, "quarter": q, "cl_cur": None, "cl_noncur": None, "src": "mops"})
        for 季度, (流動, 非流動) in 結果.items():
            if 季度 == q or 季度[-1] == q[-1]:  # 當季與去年同期（去年底那欄不要，季底不同）
                新們.append({"code": c, "quarter": 季度, "cl_cur": 流動, "cl_noncur": 非流動, "src": "mops"})
    if not 新們:
        print("合約負債：這次都沒抓到")
        return
    新 = pd.DataFrame(新們)
    新["有"] = 新[["cl_cur", "cl_noncur"]].notna().sum(axis=1)
    新 = 新.sort_values("有", kind="stable").drop_duplicates(["code", "quarter"], keep="last").drop(columns="有")
    表 = pd.concat([舊, 新])
    表["順"] = (表["src"] == "mops").astype(int)
    表 = 表.sort_values(["順"], kind="stable").drop_duplicates(["code", "quarter"], keep="last").drop(columns="順")
    表.sort_values(["code", "quarter"]).to_csv(檔, index=False)
    print(f"合約負債完成：這次抓到 {新['code'].nunique()} 家，共 {表['code'].nunique()} 家、{len(表)} 列")


def 抓合約負債歷史(每次=250, 間隔秒=1.2):
    """FinMind 資產負債表補合約負債歷史（只有流動部分，免費版每小時 300 次）→ 寫進 contract.csv（src=finmind），
    觀測站抓到的同一季會蓋過去。已補過的公司記在 fundamental/contract_finmind.txt。
    每天補 250 家（低於免費額度），約 8 天補完；一次補多家時把 間隔秒 調成 13（每小時不超過 280 次）。"""
    檔 = 資料夾 / "fundamental" / "contract.csv"
    完成檔 = 資料夾 / "fundamental" / "contract_finmind.txt"
    完成 = set(完成檔.read_text().split()) if 完成檔.exists() else set()
    股本 = pd.read_csv(資料夾 / "fundamental" / "capital.csv", dtype={"code": str})
    代號們 = sorted(c for c in 股本["code"].astype(str).str.strip() if re.fullmatch(r"[1-9]\d{3}", c))
    待 = [c for c in 代號們 if c not in 完成][:每次]
    if not 待:
        print("合約負債歷史：都補完了")
        return
    def 存檔(列們, 好了):
        舊 = pd.read_csv(檔, dtype={"code": str}) if 檔.exists() else pd.DataFrame(columns=合約負債欄)
        表 = pd.concat([舊, pd.DataFrame(列們, columns=合約負債欄)])
        表["順"] = (表["src"] == "mops").astype(int)
        表 = 表.sort_values("順", kind="stable").drop_duplicates(["code", "quarter"], keep="last").drop(columns="順")
        表.sort_values(["code", "quarter"]).to_csv(檔, index=False)
        完成.update(好了)
        完成檔.write_text("\n".join(sorted(完成)) + "\n")

    列們, 好了, 合計, 有資料 = [], [], 0, set()
    for c in 待:
        time.sleep(間隔秒)
        try:
            r = requests.get("https://api.finmindtrade.com/api/v4/data", timeout=60,
                             params={"dataset": "TaiwanStockBalanceSheet", "data_id": c, "start_date": "2020-01-01"})
            j = r.json()
        except Exception:
            continue
        if j.get("status") != 200:
            print(f"合約負債歷史：FinMind 回 {j.get('status')} {str(j.get('msg'))[:60]}，下次再補")
            break
        好了.append(c)
        d = pd.DataFrame(j.get("data") or [])
        if len(d):
            for _, x in d[d["type"] == "CurrentContractLiabilities"].iterrows():
                季 = pd.Timestamp(x["date"])
                列們.append({"code": c, "quarter": f"{季.year}Q{(季.month - 1) // 3 + 1}", "cl_cur": x["value"] / 1000,
                            "cl_noncur": None, "src": "finmind"})
                有資料.add(c)
        if len(好了) >= 100:  # 每 100 家存一次，中途被中斷也不會白抓
            存檔(列們, 好了)
            合計 += len(好了)
            列們, 好了 = [], []
    if 好了:
        存檔(列們, 好了)
        合計 += len(好了)
    print(f"合約負債歷史：這次補 {合計} 家（有合約負債 {len(有資料)} 家）")


def _抓庫藏股區間(起, 迄):
    """公開資訊觀測站「買回自己公司股份彙總統計表」（上市＋上櫃，董事會決議日在 起～迄）→ list of dict。"""
    民國 = lambda d: f"{d.year - 1911}{d:%m%d}"
    去標籤 = lambda t: re.sub(r"<[^>]+>|&nbsp;|\s", "", t)
    列們 = []
    for 類 in ("sii", "otc"):  # 興櫃的彙總表觀測站一直是空的（2026-12 探測），興櫃改從重大訊息找
        time.sleep(3)
        try:
            r = requests.post("https://mopsov.twse.com.tw/mops/web/ajax_t35sc09", headers=標頭, timeout=60,
                              data={"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "TYPEK": 類,
                                    "d1": 民國(起), "d2": 民國(迄), "RD": "1"})
        except requests.RequestException as 錯誤:
            print(f"庫藏股 {類} {起}～{迄} 失敗：{錯誤}")
            continue
        for 列 in re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S):
            格 = [去標籤(t) for t in re.findall(r"<td[^>]*>(.*?)</td>", 列, re.S)]
            if len(格) < 19 or not re.fullmatch(r"\d{4}", 格[1]) or not _民國日期(格[3]):
                continue
            列們.append({"code": 格[1], "name": 格[2], "board_date": _民國日期(格[3]), "purpose": 格[4],
                        "planned": 轉數字(格[6]), "price_low": 轉數字(格[7]), "price_high": 轉數字(格[8]),
                        "start": _民國日期(格[9]), "end": _民國日期(格[10]), "done": 格[11],
                        "bought": 轉數字(格[13]), "pct_done": 轉數字(格[15]), "amount": 轉數字(格[16]),
                        "avg_price": 轉數字(格[17]), "pct_shares": 轉數字(格[18])})
    return 列們


def _存庫藏股(列們):
    """跟舊檔合併（同一檔同一決議日以新抓的為準），舊的歷史不丟，回測才有多年樣本。"""
    檔 = 資料夾 / "buyback.csv"
    表 = pd.DataFrame(列們)
    if 檔.exists():
        舊 = pd.read_csv(檔, dtype={"code": str, "purpose": str, "board_date": str, "start": str, "end": str})
        表 = pd.concat([舊, 表], ignore_index=True)
    表["code"] = 表["code"].astype(str)
    表["board_date"] = pd.to_datetime(表["board_date"]).dt.strftime("%Y-%m-%d")
    # 同一天可能決議兩次（例如 2026-11-25 霖宏第一次、第二次分開執行），要連開始日一起比才不會把第一次蓋掉
    表["start"] = pd.to_datetime(表["start"]).dt.strftime("%Y-%m-%d")
    表 = 表.drop_duplicates(["code", "board_date", "start"], keep="last").sort_values(["board_date", "code", "start"])
    表.to_csv(檔, index=False)
    return len(表)


def 抓庫藏股(天數=400):
    """近 天數 天內董事會決議的庫藏股（上市＋上櫃）→ 合併進 data/buyback.csv。"""
    今天 = dt.datetime.now(台北時區).date()
    列們 = _抓庫藏股區間(今天 - dt.timedelta(days=天數), 今天)
    if 列們:
        print(f"庫藏股完成，這次 {len(列們)} 筆，檔案共 {_存庫藏股(列們)} 筆")
    else:
        print("庫藏股沒有資料")


def 抓庫藏股歷史(起年=2019):
    """一次性：從 起年 起每年一段往回補庫藏股決議（回測用），合併進 data/buyback.csv。"""
    今天 = dt.datetime.now(台北時區).date()
    列們 = []
    for 年 in range(起年, 今天.year + 1):
        起, 迄 = dt.date(年, 1, 1), min(dt.date(年, 12, 31), 今天)
        這段 = _抓庫藏股區間(起, 迄)
        print(f"庫藏股 {年}：{len(這段)} 筆")
        列們 += 這段
    if 列們:
        print(f"庫藏股歷史完成，檔案共 {_存庫藏股(列們)} 筆")


def 抓可轉債():
    """櫃買中心「轉(交)換公司債發行資料」（上市櫃公司發行的）→ data/cb.csv：code、name、issue_date、maturity、
    amount、outstanding（元）、conv_price（發行時轉換價）。"""
    資料 = 櫃買("https://www.tpex.org.tw/openapi/v1/bond_ISSBD5_data")
    if not 資料:
        print("可轉債沒有資料")
        return
    t = pd.DataFrame(資料)
    日期 = lambda s: pd.to_datetime(s.astype(str).str.strip(), format="%Y%m%d", errors="coerce").dt.strftime("%Y-%m-%d")
    表 = pd.DataFrame({"code": t["IssuerCode"].astype(str).str.strip(), "name": t["ShortName"].astype(str).str.strip(),
                       "issue_date": 日期(t["IssueDate"]), "maturity": 日期(t["MaturityDate"]),
                       "amount": t["IssueAmount"].map(轉數字), "outstanding": t["OutstandingAmount"].map(轉數字),
                       "conv_price": t["Conversion/ExchangePriceAtIssuance"].map(轉數字)})
    表 = 表[表["code"].str.fullmatch(r"\d{4}")].dropna(subset=["issue_date"])
    表.sort_values("issue_date").to_csv(資料夾 / "cb.csv", index=False)
    print(f"可轉債完成，共 {len(表)} 筆")


def 抓公司簡介(每次=250):
    """公司主要業務（公開資訊觀測站）與營收比重（MoneyDJ）→ data/company_profile.csv。
    一檔約 2 秒，所以每天只補 每次 檔：先補還沒有的，再重試「主要業務是空的」（公開資訊觀測站偶爾擋掉，3 天後重試），
    最後更新超過 60 天的。全部跑完一輪後，到 60 天後才會再有東西要更新，這段期間更新日不動是正常的。"""
    import engine
    f = 資料夾 / "company_profile.csv"
    舊 = pd.read_csv(f, dtype=str).fillna("") if f.exists() else pd.DataFrame(columns=engine.公司簡介欄)
    股本 = pd.read_csv(資料夾 / "fundamental" / "capital.csv", dtype={"code": str})
    代號們 = [c for c in 股本["code"].astype(str).str.strip() if re.fullmatch(r"[1-9]\d{3}", c)]
    更新日 = dict(zip(舊["code"], 舊["更新日"]))
    期限 = (dt.datetime.now(台北時區) - dt.timedelta(days=60)).strftime("%Y-%m-%d")
    沒業務 = set(舊.loc[舊["業務"].str.strip() == "", "code"])
    重試限 = (dt.datetime.now(台北時區) - dt.timedelta(days=3)).strftime("%Y-%m-%d")
    待 = ([c for c in 代號們 if c not in 更新日]
          + sorted((c for c in 代號們 if c in 沒業務 and 更新日[c] < 重試限), key=更新日.get)
          + sorted((c for c in 代號們 if c in 更新日 and c not in 沒業務 and 更新日[c] < 期限), key=更新日.get))
    待 = 待[:每次]
    if not 待:
        print("公司簡介：都是最新的")
        return
    with ThreadPoolExecutor(3) as 池:
        新們 = [x for x in 池.map(engine.抓公司簡介, 待) if x.get("業務") or x.get("營收比重")]
    if not 新們:
        print("公司簡介：這次都沒抓到")
        return
    新 = pd.DataFrame(新們).reindex(columns=engine.公司簡介欄)
    表 = pd.concat([舊[~舊["code"].isin(新["code"])], 新]).sort_values("code")
    表.to_csv(f, index=False)
    print(f"公司簡介完成：更新 {len(新)} 檔，共 {len(表)} 檔")


# ---------- 主程式 ----------
def main():
    參數 = argparse.ArgumentParser()
    參數.add_argument("--years", type=float, default=5, help="資料庫保留幾年")
    參數.add_argument("--start", help="只抓這天之後（YYYY-MM-DD）")
    參數.add_argument("--end", help="只抓這天之前（YYYY-MM-DD）")
    參數.add_argument("--max-minutes", type=float, default=320, help="最多執行幾分鐘")
    參數.add_argument("--skip-latest", action="store_true", help="不抓只有最新一天的資料（分段下載用）")
    參數 = 參數.parse_args()

    現在 = dt.datetime.now(台北時區)
    今天 = 現在.date()
    最後一天 = 今天 if 現在.hour >= 15 else 今天 - dt.timedelta(days=1)
    第一天 = 今天 - dt.timedelta(days=int(參數.years * 365))
    if 參數.start:
        第一天 = max(第一天, dt.date.fromisoformat(參數.start))
    if 參數.end:
        最後一天 = min(最後一天, dt.date.fromisoformat(參數.end))

    紀錄 = 讀狀態()
    待抓 = []
    日 = 最後一天
    while 日 >= 第一天:  # 從最新往回抓，先有近期資料可以用
        if 日.weekday() < 5 and 日.strftime("%Y%m%d") not in 紀錄:
            待抓.append(日)
        日 -= dt.timedelta(days=1)
    print(f"需要下載 {len(待抓)} 天（{第一天} ~ {最後一天}）")

    開始時間 = time.time()
    for 序號, 日 in enumerate(待抓, 1):
        if time.time() - 開始時間 > 參數.max_minutes * 60:
            print("已達執行時間上限，下次會接著抓")
            break
        try:
            有資料 = 抓一天(日)
        except RuntimeError as 錯誤:
            print(f"{日} 失敗：{錯誤}，先停止")
            break
        if 有資料:
            寫狀態(日, "ok")
            print(f"{日} 完成（{序號}/{len(待抓)}）")
        else:
            if (今天 - 日).days > 1:  # 今天、昨天沒資料可能只是還沒公布
                寫狀態(日, "closed")
            print(f"{日} 休市")

    if not 參數.skip_latest:
        for 工作 in (抓分時, 抓興櫃, 抓基本面, 抓匯率, 抓處置注意, 抓借券, 抓法說會, 抓融資金額, 抓期貨未平倉, 抓小台散戶,
                     抓美股日線, 抓經濟行事曆, 抓美股財報, 抓指數K線, 抓指數長期, 抓選擇權, 抓新股申購, 抓外資持股, 抓當沖, 抓庫藏股, 抓可轉債, 抓公司簡介, 抓合約負債, 抓合約負債歷史,
                     抓內部人轉讓, 抓興櫃推薦券商, 抓重大訊息, 抓美國數據, 抓美股資本支出, 抓美股K線, 抓費半長線, 抓VIX長線, 抓夜盤法人, 抓台指期價差, 抓期貨保證金, 抓個股期貨標的, 抓0050成分, 抓台指VIX, 抓ODM存貨):  # 這些出問題不影響主資料庫
            try:
                工作()
            except Exception as 錯誤:
                print(f"{工作.__name__} 失敗：{錯誤}")

    try:
        補融資()
    except Exception as 錯誤:
        print(f"補融資 失敗：{錯誤}")

    # 刪掉超過保留年限的舊資料：整個月份都過期才刪（連同整併好的月檔）。
    # 以前逐日刪，最舊那個月每天少一天，月檔就每天重寫一次（約 1.5MB／天），讓 git 歷史一直變大。
    if not 參數.start:
        刪除過期月份(第一天.strftime("%Y-%m"))



def 刪除過期月份(保留起月, 子資料夾們=("prices", "chips")):
    """刪掉 保留起月（YYYY-MM）以前的每日檔與 data/monthly 月檔。保留起月本身整個月留著，
    所以資料最多比保留年限多不到一個月，但已結束的月份不會再被改寫。"""
    for 子 in 子資料夾們:
        for 檔案 in (資料夾 / 子).glob("*/*.csv.gz"):
            if 檔案.parent.name < 保留起月:
                檔案.unlink()
        for 夾 in (資料夾 / 子).glob("*"):
            if 夾.is_dir() and 夾.name < 保留起月 and not any(夾.iterdir()):
                夾.rmdir()
        for 檔案 in (資料夾 / "monthly").glob(f"{子}_*.parquet"):
            if 檔案.stem[-7:] < 保留起月:
                檔案.unlink()


# ---------- 預估 EPS（Yahoo 財經的分析師共識，免費、每週自動抓一次） ----------
def _Yahoo預估一檔(代號, 市場):
    """回傳 {年度: (平均預估 EPS, 分析師人數)}，只取今年度（0y）和下一年度（+1y）。
    用 yfinance 的連線（它會處理 Yahoo 要的 cookie／crumb），讀 earningsTrend 才拿得到每個期間的年度（endDate）。"""
    from yfinance.data import YfData

    符號 = f"{代號}.{'TWO' if 市場 == '上櫃' else 'TW'}"
    網址 = f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{符號}"
    j = YfData().get_raw_json(網址, params={"modules": "earningsTrend"})
    結果 = {}
    for x in (((j.get("quoteSummary") or {}).get("result") or [{}])[0].get("earningsTrend") or {}).get("trend", []):
        if x.get("period") not in ("0y", "+1y") or not x.get("endDate"):
            continue
        估 = x.get("earningsEstimate") or {}
        均 = (估.get("avg") or {}).get("raw")
        人 = (估.get("numberOfAnalysts") or {}).get("raw")
        if 均 is not None:
            結果[int(x["endDate"][:4])] = (round(float(均), 2), int(人 or 0))
    return 結果


def 抓預估EPS(間隔天數=6, 強制=False, 最多分鐘=20):
    """全市場普通股的 Yahoo 分析師預估 EPS（欄位 Y_年、Y人數_年），併進最新一份預估快照（A、B、Vera 沿用使用者上次匯出的值）
    另存成 data/forecast/eps_forecast_今天.csv。上一份有 Y 欄的快照不到 間隔天數 天就不抓。回傳新檔路徑或 None。"""
    import time
    from concurrent.futures import ThreadPoolExecutor

    夾 = 資料夾 / "forecast"
    夾.mkdir(exist_ok=True)
    快照們 = sorted(夾.glob("eps_forecast_*.csv"))
    今天 = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    for f in reversed(快照們):
        if any(c.startswith("Y_") for c in pd.read_csv(f, nrows=0).columns):
            上次 = dt.date(int(f.stem[-8:-4]), int(f.stem[-4:-2]), int(f.stem[-2:]))
            if not 強制 and (今天 - 上次).days < 間隔天數:
                print(f"預估 EPS：上次 {上次} 才抓過，略過")
                return None
            break
    最新價 = sorted((資料夾 / "prices").glob("*/*.csv.gz"))[-1]
    股 = pd.read_csv(最新價, dtype={"code": str}, usecols=["market", "code"])
    股 = 股[股["code"].str.fullmatch(r"[1-9]\d{3}")].drop_duplicates("code")
    開始 = time.time()

    def 一檔(列):
        if time.time() - 開始 > 最多分鐘 * 60:
            return 列[0], None
        for 次 in range(3):
            try:
                return 列[0], _Yahoo預估一檔(*列)
            except Exception as e:
                if "404" in str(e) or "Not Found" in str(e):
                    return 列[0], {}
                time.sleep(2 * (次 + 1))
        return 列[0], None

    with ThreadPoolExecutor(6) as 池:
        結果 = dict(池.map(一檔, 股[["code", "market"]].itertuples(index=False, name=None)))
    失敗 = sum(v is None for v in 結果.values())
    有 = {c: v for c, v in 結果.items() if v}
    print(f"預估 EPS：{len(股)} 檔，Yahoo 有預估 {len(有)} 檔，失敗 {失敗} 檔，{time.time() - 開始:.0f} 秒")
    if len(有) < 100 or 失敗 > len(股) * 0.3:
        print("預估 EPS：抓到太少或失敗太多（可能被 Yahoo 擋），這次不存")
        return None
    列們 = []
    for c, v in 有.items():
        列 = {"code": c}
        for 年, (均, 人) in v.items():
            if 年 >= 今天.year - (1 if 今天.month <= 3 else 0):   # 4 月後去年年報都公布了，Yahoo 還留著的去年度不要
                列[f"Y_{年}"], 列[f"Y人數_{年}"] = 均, 人
        列們.append(列)
    新 = pd.DataFrame(列們)
    if 快照們:  # 沿用最新一份的 A、B、Vera（使用者匯出的），Y 換成這次抓的
        舊 = pd.read_csv(快照們[-1], dtype={"code": str})
        舊 = 舊[["code"] + [c for c in 舊.columns if c.split("_")[0] in ("A", "B", "Vera")]]
        新 = 舊.merge(新, on="code", how="outer")
    年們 = sorted({c.split("_")[1] for c in 新.columns if "_" in c})
    欄 = ["code"] + [f"{來}_{年}" for 年 in 年們 for 來 in ("A", "B", "Vera", "Y", "Y人數") if f"{來}_{年}" in 新.columns]
    目標 = 夾 / f"eps_forecast_{今天:%Y%m%d}.csv"
    新[欄].sort_values("code").to_csv(目標, index=False)
    print(f"預估 EPS：存成 {目標.name}")
    return 目標

# ---------- 0050 成分股（網站「0050 跌深榜」用；抓不到就用上市市值前 50 大近似） ----------
def _找代號列(物):
    """在任意 JSON 裡找「有 4 碼股票代號欄」的 list[dict]，回傳 [(代號, 名稱, 權重)]。"""
    if isinstance(物, dict):
        for v in 物.values():
            r = _找代號列(v)
            if r:
                return r
    elif isinstance(物, list) and 物 and isinstance(物[0], dict):
        列們 = []
        for x in 物:
            代 = next((str(v).strip() for k, v in x.items() if re.fullmatch(r"\d{4}", str(v).strip())
                      and re.search(r"code|stk|id|代", str(k), re.I)), None)
            if 代:
                名 = next((str(v) for k, v in x.items() if re.search(r"name|名", str(k), re.I)), "")
                權 = next((轉數字(v) for k, v in x.items() if re.search(r"weight|ratio|權|比", str(k), re.I)), None)
                列們.append((代, 名, 權))
        if len(列們) >= 40:
            return 列們
        for x in 物:
            r = _找代號列(x)
            if r:
                return r
    return None


def 抓0050成分():
    來源們 = [
        ("元大", "https://www.yuantaetfs.com/api/StkWeights?date=&fundid=1066"),
        ("MoneyDJ", "https://www.moneydj.com/ETF/X/Basic/Basic0007B.xdjhtm?etfid=0050.TW"),
    ]
    for 名, 網址 in 來源們:
        try:
            r = requests.get(網址, headers=標頭, timeout=30)
            r.encoding = r.apparent_encoding or "utf-8"
            列們 = None
            try:
                列們 = _找代號列(r.json())
            except ValueError:
                pass
            if not 列們:   # HTML：找「名稱(2330.TW)」
                找到 = re.findall(r"([^\s<>()（）\"']{1,12})\((\d{4})\.TW\)", r.text)
                列們 = list({c: (c, n, None) for n, c in 找到 if c != "0050"}.values())
            if 列們 and 40 <= len(列們) <= 60:
                pd.DataFrame(列們, columns=["code", "name", "weight"]).assign(
                    date=dt.date.today().isoformat(), source=名).to_csv(資料夾 / "etf0050.csv", index=False)
                print(f"0050 成分股完成（{名}），{len(列們)} 檔")
                return
            print(f"0050 成分股 {名}：解析到 {len(列們 or [])} 檔，不採用（HTTP {r.status_code}）")
        except Exception as 錯誤:
            print(f"0050 成分股 {名} 失敗：{錯誤}")


# ---------- 美國經濟數據（BLS 官方 API，免金鑰每天 25 次，這裡一次查 4 個數列） ----------
def 抓美國數據():
    數列 = ["CUSR0000SA0", "CUSR0000SA0L1E", "CES0000000001", "LNS14000000"]
    今年 = dt.date.today().year
    r = requests.post("https://api.bls.gov/publicAPI/v2/timeseries/data/", headers=標頭, timeout=60,
                      json={"seriesid": 數列, "startyear": str(今年 - 3), "endyear": str(今年)})
    j = r.json()
    if j.get("status") != "REQUEST_SUCCEEDED":
        print("BLS 失敗：", j.get("message"))
        return
    列們 = [{"series": s["seriesID"], "date": f"{d['year']}-{d['period'][1:]}-01", "value": 轉數字(d["value"])}
           for s in j["Results"]["series"] for d in s["data"] if d["period"].startswith("M") and d["period"] != "M13"]
    if 列們:
        pd.DataFrame(列們).sort_values(["series", "date"]).to_csv(資料夾 / "us_macro.csv", index=False)
        print(f"美國經濟數據完成，{len(列們)} 筆")


# ---------- AI 巨頭資本支出與營業現金流（Yahoo 財報時間序列，約最近 5 季） ----------
資本支出公司 = {"MSFT": "微軟", "GOOGL": "Alphabet", "AMZN": "亞馬遜", "META": "Meta", "ORCL": "甲骨文"}


def 抓美股資本支出():
    迄 = int(time.time())
    起 = 迄 - 3 * 365 * 86400
    列們 = []
    for 代, 名 in 資本支出公司.items():
        try:
            r = requests.get(f"https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{代}"
                             f"?type=quarterlyCapitalExpenditure,quarterlyOperatingCashFlow&period1={起}&period2={迄}",
                             headers=標頭, timeout=60)
            值 = {}
            for 段 in r.json()["timeseries"]["result"]:
                種 = 段["meta"]["type"][0]
                for x in 段.get(種) or []:
                    if x and x.get("reportedValue"):
                        值.setdefault(x["asOfDate"], {})[種] = x["reportedValue"]["raw"]
            for 日, v in 值.items():
                季 = pd.Timestamp(日)
                列們.append({"symbol": 代, "name": 名, "quarter": f"{季.year}Q{(季.month - 1) // 3 + 1}", "end": 日,
                           "capex": abs(v.get("quarterlyCapitalExpenditure", float("nan"))), "ocf": v.get("quarterlyOperatingCashFlow", float("nan"))})
        except Exception as e:
            print(f"資本支出 {代} 失敗：{e}")
        time.sleep(1)
    if not 列們:
        return
    檔 = 資料夾 / "us_capex.csv"
    表 = pd.DataFrame(列們)
    if 檔.exists():  # Yahoo 只給最近幾季，舊的留著才看得到長期趨勢
        表 = pd.concat([pd.read_csv(檔), 表])
    表.drop_duplicates(["symbol", "quarter"], keep="last").sort_values(["symbol", "quarter"]).to_csv(檔, index=False)
    print(f"AI 巨頭資本支出完成，{len(列們)} 筆")


# ---------- 內部人持股轉讓事前申報（每天公布，只給當天，所以逐日累積） ----------
def 抓內部人轉讓():
    列們 = []
    for 網址, 市場 in (("https://openapi.twse.com.tw/v1/opendata/t187ap12_L", "上市"),
                     ("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap12_O", "上櫃")):
        for r in (證交所 if 市場 == "上市" else 櫃買)(網址) or []:
            代 = str(r.get("公司代號", r.get("SecuritiesCompanyCode", ""))).strip()
            日 = r.get("出表日期", r.get("Date"))
            if not 代 or not 日:
                continue
            列們.append({"date": 民國轉西元(日), "code": 代, "market": 市場, "身分": str(r.get("申報人身分", r.get("申請人身分", ""))).strip(),
                       "姓名": str(r.get("姓名", "")).strip(), "方式": str(r.get("預定轉讓方式及股數-轉讓方式", "")).strip(),
                       "股數": 轉數字(r.get("預定轉讓總股數-自有持股")) or 轉數字(r.get("預定轉讓方式及股數-轉讓股數")),
                       "持股": 轉數字(r.get("目前持有股數-自有持股")), "轉讓後": 轉數字(r.get("預定轉讓後持股-自有持股")),
                       "受讓人": str(r.get("受讓人", "")).strip(), "期間": str(r.get("有效轉讓期間", "")).strip()})
    檔 = 資料夾 / "insider_transfer.csv"
    表 = pd.DataFrame(列們)
    if 檔.exists():
        表 = pd.concat([pd.read_csv(檔, dtype={"code": str}), 表])
    if 表.empty:
        print("內部人轉讓申報：今天沒有")
        return
    表 = 表.drop_duplicates(["date", "code", "姓名", "股數"], keep="last").sort_values(["date", "code"])
    表 = 表[表["date"] >= (dt.date.today() - dt.timedelta(days=800)).isoformat()]
    表.to_csv(檔, index=False)
    print(f"內部人轉讓申報完成，共 {len(表)} 筆（今天 {len(列們)} 筆）")


# ---------- 興櫃推薦證券商（每天快照，跟上次比出新增／退出） ----------
def 抓興櫃推薦券商():
    資料 = 櫃買("https://www.tpex.org.tw/openapi/v1/tpex_esb_recommended_dealer") or []
    if not 資料:
        print("興櫃推薦券商：沒有資料")
        return
    今 = pd.DataFrame(資料)
    if not {"SecuritiesCompanyCode", "DealerName"} <= set(今.columns):
        print("興櫃推薦券商：欄位看不懂", list(今.columns))
        return
    今 = pd.DataFrame({"code": 今["SecuritiesCompanyCode"].astype(str).str.strip(),
                      "name": 今.get("CompanyName", "").astype(str).str.strip(),
                      "dealer": 今["DealerName"].astype(str).str.strip().str.replace(r"(自營|自)$", "", regex=True),
                      "since": 今.get("AddDate", "").astype(str).map(lambda x: 民國轉西元(x) if x.strip().isdigit() else "")})
    今 = 今[今["dealer"] != ""].drop_duplicates(["code", "dealer"])
    快照 = 資料夾 / "esb_dealers.csv"
    舊 = pd.read_csv(快照, dtype={"code": str}) if 快照.exists() else None
    if 舊 is not None and "name" in 舊.columns:  # 舊格式（券商代碼）的快照不比對，避免整批誤報
        鍵 = lambda t: set(zip(t["code"], t["dealer"]))
        新增, 退出 = 鍵(今) - 鍵(舊), 鍵(舊) - 鍵(今)
        舊代, 今代 = set(舊["code"]), set(今["code"])
        名 = dict(zip(今["code"], 今["name"])) | dict(zip(舊["code"], 舊.get("name", 舊["code"])))
        變 = [{"date": dt.date.today().isoformat(), "code": c, "name": 名.get(c, ""), "dealer": d, "change": "新增推薦"}
              for c, d in 新增 if c in 舊代]
        變 += [{"date": dt.date.today().isoformat(), "code": c, "name": 名.get(c, ""), "dealer": d, "change": "終止推薦" if c in 今代 else "下櫃或轉上市櫃"}
              for c, d in 退出]
        if 變:
            f = 資料夾 / "esb_dealer_changes.csv"
            t = pd.DataFrame(變)
            if f.exists():
                t = pd.concat([pd.read_csv(f, dtype={"code": str}), t])
            t.drop_duplicates().to_csv(f, index=False)
            print(f"興櫃推薦券商變動 {len(變)} 筆")
    今.sort_values(["code", "dealer"]).to_csv(快照, index=False)
    print(f"興櫃推薦券商：{今['code'].nunique()} 家")


# ---------- 重大訊息（今天的，挑出承銷、推薦券商、掛牌相關） ----------
重訊關鍵字 = ("推薦證券商", "推薦券商", "承銷", "辭任", "掛牌", "申請上櫃", "申請上市", "上櫃審議", "上市審議", "現金增資", "終止")


def 抓重大訊息():
    """公開資訊觀測站今天的重大訊息：全部存到 data/material_news/YYYY-MM.csv.gz（個股頁、自選股 LINE 用，留 400 天）；
    承銷、推薦券商、掛牌相關的另外存 material_news.csv（興櫃頁用）。"""
    r = requests.post("https://mopsov.twse.com.tw/mops/web/ajax_t05sr01_1", headers=標頭, timeout=60,
                      data={"encodeURIComponent": 1, "step": 0, "TYPEK": "all"})
    r.encoding = "utf-8"
    全部 = []
    for 列 in re.findall(r"<tr class='(?:even|odd)'>(.*?)</tr>", r.text, re.S):
        格 = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", 列, re.S)]
        if len(格) >= 5 and 格[0]:
            全部.append({"date": 民國轉西元(格[2].replace("/", "")), "time": 格[3], "code": 格[0], "name": 格[1],
                       "subject": re.sub(r"\s+", "", 格[4])[:200]})
    if 全部:
        月夾 = 資料夾 / "material_news"
        月夾.mkdir(exist_ok=True)
        今天們 = pd.DataFrame(全部)
        for 月, 群 in 今天們.groupby(今天們["date"].str[:7]):
            檔 = 月夾 / f"{月}.csv.gz"
            表 = pd.concat([pd.read_csv(檔, dtype={"code": str}), 群]) if 檔.exists() else 群
            表.drop_duplicates(["date", "code", "subject"]).sort_values(["date", "time"]).to_csv(檔, index=False)
        for 舊檔 in 月夾.glob("*.csv.gz"):
            if 舊檔.name[:7] < (dt.date.today() - dt.timedelta(days=400)).strftime("%Y-%m"):
                舊檔.unlink()
    列們 = [x for x in 全部 if any(k in x["subject"] for k in 重訊關鍵字)]
    檔 = 資料夾 / "material_news.csv"
    表 = pd.DataFrame(列們)
    if 檔.exists():
        表 = pd.concat([pd.read_csv(檔, dtype={"code": str}), 表])
    if 表.empty:
        return
    表 = 表.drop_duplicates(["date", "code", "subject"]).sort_values(["date", "time"])
    表[表["date"] >= (dt.date.today() - dt.timedelta(days=400)).isoformat()].to_csv(檔, index=False)
    print(f"重大訊息：今天全部 {len(全部)} 筆，承銷／推薦／掛牌 {len(列們)} 筆")


if __name__ == "__main__":
    main()
