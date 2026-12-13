"""券商報告收件前處理（不用 LLM）：檔名分類、重複判斷、評等分類、收盤價日期對照。
用法：python tools/broker_prep.py classify 檔名...      → 每個檔名的建議動作
      python tools/broker_prep.py price 代號 價格 YYYY-MM-DD → 該價格對得上哪一天的收盤
收件排程（Claude）把這些機械工作交給腳本，只負責讀內文與寫白話。
"""
import csv
import gzip
import re
import sys
from datetime import date, timedelta
from pathlib import Path

根 = Path(__file__).resolve().parent.parent

# 檔名含這些字：不是個股報告，不收（動作＝略過）
略過字 = ["盤勢重點", "盤後閒聊", "法說重點", "新聞剪報", "市場評析", "籌碼", "雪寶", "ETF持股", "持股明細",
          "工商時報", "Note", "競拍"]
看圖字 = ["每日研究報告表", "研究報告表"]


def 分類檔名(名):
    """回傳 (動作, 原因)：收／略過／看圖／重複疑慮"""
    純 = Path(名).name
    if re.fullmatch(r"\d{8,}\.(jpe?g|png)", 純, re.I):
        return "看圖", "檔名是數字，要打開看才知道是不是研究報告表"
    if any(字 in 純 for 字 in 看圖字):
        return "看圖", "每日研究報告表，逐列整理"
    for 字 in 略過字:
        if 字 in 純:
            return "略過", f"檔名含「{字}」"
    if re.search(r"\(\d\)\.pdf$", 純, re.I):
        return "重複疑慮", "檔名帶 (2) 等，常是同一份重傳"
    if 純.startswith("中信-"):
        return "重複疑慮", "「中信-代號-日期」常與 CTBC 版本內容相同，只收一份"
    if 純.lower().endswith(".pdf"):
        return "收", "PDF 個股報告，需讀前兩頁確認有評等與目標價"
    return "略過", "非 PDF／圖片"


def 券商鍵(名):
    名 = (名 or "").replace("中國信託", "中信")
    return 名[:2]


def 是重複(新, 既有清單):
    """同代號、同券商（前兩字）、同目標價 → 重複（鍵 代號+券商+日期 完全相同則視為覆蓋，不算重複）"""
    for 舊 in 既有清單:
        if str(舊.get("代號")) != str(新.get("代號")):
            continue
        if 券商鍵(舊.get("券商")) != 券商鍵(新.get("券商")):
            continue
        if 舊.get("日期") == 新.get("日期"):
            return False
        if 舊.get("目標價") == 新.get("目標價") and 新.get("目標價") is not None:
            return True
    return False


def 分類看法(評等):
    s = (評等 or "").strip().lower()
    for 字 in ["underperform", "underweight", "sell", "賣出", "減碼", "劣於"]:
        if 字 in s:
            return "看空"
    for 字 in ["neutral", "hold", "持有", "中立", "區間", "market perform"]:
        if 字 in s:
            return "中性"
    for 字 in ["buy", "outperform", "overweight", "買進", "增持", "優於", "強力"]:
        if 字 in s:
            return "看多"
    return None


def 收盤(代號, 日, 價格目錄=None):
    目錄 = Path(價格目錄) if 價格目錄 else 根 / "data" / "prices"
    檔 = 目錄 / f"{日:%Y-%m}" / f"{日:%Y%m%d}.csv.gz"
    if not 檔.exists():
        return None
    with gzip.open(檔, "rt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["code"] == str(代號):
                try:
                    return float(r["close"])
                except ValueError:
                    return None
    return None


def 對得上的日期(代號, 價格, 報告日, 價格目錄=None, 往前=5, 容差=0.005):
    """報告收盤價可能是報告日當天或前幾個交易日的收盤；回傳對得上的日期（YYYY-MM-DD）或 None"""
    d = date.fromisoformat(報告日)
    for i in range(0, 往前 + 1):
        日 = d - timedelta(days=i)
        c = 收盤(代號, 日, 價格目錄)
        if c is not None and abs(c - 價格) <= max(容差, 容差 * 價格):
            return 日.isoformat()
    return None


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["classify"]:
        for n in a[1:]:
            print(*分類檔名(n), n, sep="\t")
    elif a[:1] == ["price"] and len(a) == 4:
        print(對得上的日期(a[1], float(a[2]), a[3]) or "對不上，不要放可核對")
    else:
        print(__doc__)
