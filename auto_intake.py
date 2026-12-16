# 自動收件：不用再把 Gemini 的整理結果複製貼上，也不用每晚開 Claude 分案讀檔。
#   python auto_intake.py videos    讀 ai-reports 的 video_sources.json（頻道 RSS＋手動網址），請 Gemini 直接看 YouTube 影片，
#                                   照網站的整理指令寫成重點，解析後存進 influencer_notes.json
#   python auto_intake.py brokers   讀 Google 雲端資料夾（分享給「知道連結的人」）裡的新 PDF／截圖，
#                                   請 Gemini 抽成 JSON 存進 broker_reports.json
#   python auto_intake.py all       兩個都跑（排程用）
#   python auto_intake.py remind    只看頻道 RSS 有沒有新影片，傳 LINE 提醒（連結＋整理指令），不用 Gemini
#   python auto_intake.py daily    每日收尾：補跑影片收件 → 去重掃描 → 寫 influencer_daily.json（開盤日沒更新就 LINE 提醒）
#   python auto_intake.py usage     傳 LINE：近 7 天 Gemini 呼叫次數
# 需要的 Secrets：GEMINI_API_KEY、GITHUB_TOKEN；券商報告另需 GOOGLE_API_KEY、DRIVE_FOLDER_ID。
# 失敗會傳 LINE 通知；每日呼叫上限 AI_DAILY_CAP（預設 80 次）。
import datetime as dt
import os
import re
import sys
import time
import traceback
import urllib.parse

import pandas as pd
import requests

import engine

台北 = dt.timezone(dt.timedelta(hours=8))
倉庫 = os.environ.get("GITHUB_REPOSITORY", "gelu27/Stock-lab")
失敗上限 = 3          # 同一支影片累計失敗幾次就不再自動重試（改由 LINE 新片提醒＋手動貼 Gemini）
影片時限秒 = 30 * 60   # 超過這個時間就不再開始新的影片，剩下的下次再做（workflow 上限 45 分鐘）
影片逾時秒 = 600       # 長片 Gemini 要 3～5 分鐘才回；11 月只等 240 秒，常常白白逾時
影片取樣fps = 0.2      # 畫面每 5 秒取一格（聲音全收），81 分鐘直播約 19 萬 token，不會超過每分鐘上限
sys.stdout.reconfigure(line_buffering=True)   # Actions 上才看得到即時進度

字彙檢核指令 = ("八、字彙檢核（最後一段，寫完前面七段再檢查）：把你不確定或可能聽錯寫錯的字彙逐項列出，包含股票名稱與代號對不對得上、"
            "同音錯字（例：台績電→台積電）、專有名詞與英文縮寫、數字單位（億／萬／兆、%、倍、元）與位數是否可疑；"
            "格式「原寫法→建議寫法（理由）」，確定沒問題的不用列，完全沒有就寫「無」。"
            "前面七段裡明顯的同音錯字請直接改正，但不要自己改動數字。")

# 與 views/p04_screener.py 的「網紅指令」相同（網站解析器 engine.解析影片整理 吃這個格式）
網紅指令 = ("請用繁體中文完整整理這支影片，不要只寫摘要，也不要加入你自己的看法。\n"
          "格式：一、基本資料，頻道、日期（YYYY-MM-DD）、長度各占一行，例如「頻道：xxx」「日期：2026-11-07」。二、逐段內容（時間點、講什麼、理由），保留所有數字。"
          "三、提到的股票（每檔一行：代號 名稱：看多或看空。理由：…，有價位要寫）。四、所有「如果…就…」的判斷條件（有提到股票名稱、均線天數或價位的要原樣寫出來，例如「台積電站回 20 週均線就買回」）。"
          "五、引用的資料來源。六、畫面上的圖表與字卡。七、影片本身前後矛盾或沒說清楚的地方"
          "（不要用你自己的知識判斷股價、EPS 等數字對不對，你的資料可能不是最新的）。"
          + 字彙檢核指令)


頻道名 = {}   # 影片id → 頻道名稱（RSS 讀到時記下，提醒訊息用）
發布時間 = {}   # 影片id → 台北時間 "MM/DD HH:MM"（提醒訊息用）
發布排序 = {}   # 影片id → ISO 時間（排序用）


def _設定():
    設 = {k: os.environ.get(k, "") for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_MODEL", "GITHUB_TOKEN")}
    設 = {k: v for k, v in 設.items() if v}
    設["AI_REPO"] = 倉庫
    return 設


def _通知(文字, 類別="自動收件"):
    try:
        import notify
        notify.推播(文字, 類別)
    except Exception as e:
        print("LINE 通知失敗：", repr(e))


def _上限通知一次(上限, 流程):
    """達上限的 LINE 通知每天只發一次（12/16 排程＋接續執行一天發了 4 則）。"""
    今 = dt.datetime.now(台北).strftime("%Y-%m-%d")
    try:
        import notify
        狀態, sha = notify.讀設定("alert_state.json")
        if 狀態.get("Gemini上限") == 今:
            print("今天已通知過上限，不重複推播")
            return
        _通知(f"⚠️ 自動收件（{流程}）略過：今天 Gemini 呼叫已達上限 {上限} 次。今天剩下的影片明天再做。")
        狀態["Gemini上限"] = 今
        notify.寫設定("alert_state.json", 狀態, sha)
    except Exception as e:
        print("上限通知記錄失敗：", repr(e))


def _額度夠(設, 流程):
    上限 = int(os.environ.get("AI_DAILY_CAP") or 80)
    用了 = engine.AI今日呼叫數(設)
    if 用了 >= 上限:
        print(f"今天 Gemini 已呼叫 {用了} 次，達上限 {上限}，{流程}略過")
        _上限通知一次(上限, 流程)
        return False
    return True


略過數 = [0]   # 最近一次 影片清單 因為「雲端資料夾已有整理」而略過幾支


def _已看(設):
    表 = engine.讀取設定檔(設, "intake_seen.json") or {}
    return 表, set(表.get("影片", [])), set(表.get("檔案", []))



def _標題鍵(標題):
    """去掉頻道前綴、日期、「_詳細整理」與標點，留中文／英數字，取前 12 字當比對鍵。"""
    t = re.sub(r"^.{0,45}?\d{4}-\d{2}-\d{2}\s*", "", 標題 or "", count=1)
    t = re.sub(r"_?詳細整理\s*$", "", t)
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", t))[:12]


def 已整理清單(設):
    """ai-reports 的 influencer_drive_seen.json（每晚 22:00 的網紅摘要整理會寫進雲端資料夾已整理的影片「標題」與日期）
    → [(日期, 標題鍵)]，用來和 YouTube 新片交叉檢核，避免同一支影片重複整理。"""
    表 = engine.讀取設定檔(設, "influencer_drive_seen.json") or {}
    結果 = []
    for x in 表.get("seen", []):
        鍵 = _標題鍵(x.get("title") or "")
        日 = pd.to_datetime(x.get("date"), errors="coerce")
        if len(鍵) >= 6 and pd.notna(日):
            結果.append((日, 鍵))
    return 結果


def 已整理過(標題, 日期, 清單, 容許天=2):
    """影片標題前 12 字與雲端已整理的標題相同，且日期差不超過 容許天 → True。"""
    鍵 = _標題鍵(標題)
    日 = pd.to_datetime(日期, errors="coerce")
    if len(鍵) < 6 or pd.isna(日):
        return False
    return any(k == 鍵 and abs((d - 日).days) <= 容許天 for d, k in 清單)


def 雲端即時檔名(設=None):
    """有設定 GOOGLE_API_KEY＋DRIVE_FOLDER_ID（資料夾「知道連結可檢視」）才會即時列出雲端資料夾的檔名，否則回傳空清單。
    即時列表能補上「剛上傳、22:00 排程還沒記進 seen 檔」的檔案；失敗不影響主流程。"""
    金鑰, 資料夾 = os.environ.get("GOOGLE_API_KEY", "").strip(), os.environ.get("DRIVE_FOLDER_ID", "").strip()
    if not (金鑰 and 資料夾):
        return []
    結果, 頁 = [], None
    try:
        for _ in range(8):
            參 = {"q": f"'{資料夾}' in parents and trashed=false", "key": 金鑰, "pageSize": 200,
                  "orderBy": "createdTime desc", "fields": "nextPageToken,files(name,createdTime)"}
            if 頁:
                參["pageToken"] = 頁
            r = requests.get("https://www.googleapis.com/drive/v3/files", params=參, timeout=30)
            r.raise_for_status()
            j = r.json()
            結果 += [(f["name"], (f.get("createdTime") or "")[:10]) for f in j.get("files", [])]
            頁 = j.get("nextPageToken")
            if not 頁:
                break
    except Exception as e:
        print(f"雲端資料夾即時列表失敗（改用 seen 檔）：{e!r}")
    return 結果


def 雲端名稱清單(設):
    """seen 檔（22:00 排程記錄）＋雲端資料夾即時檔名 → [(檔名, 日期字串)]。"""
    表 = engine.讀取設定檔(設, "influencer_drive_seen.json") or {}
    清單 = [(x.get("name") or "", x.get("date") or "") for x in 表.get("seen", [])]
    return 清單 + 雲端即時檔名(設)


def _拆檔名(名稱, 備用日期=""):
    """「緯來1126吳官隆」「[宏爺講股] 宏爺1124.txt」「dup郭1120short」→ (前綴, 月日 4 碼, 關鍵字)。拆不出月日回 None。"""
    n = re.sub(r"\.(txt|docx?)$", "", 名稱 or "", flags=re.I)
    n = re.sub(r"_?詳細整理|（重傳）|\(重傳\)|^dup", "", n, flags=re.I)
    d = re.search(r"\d{4}-(\d{2})-(\d{2})", n)
    m = re.search(r"(?<!\d)(\d{2})(\d{2})(?!\d)", n)
    if d:
        月日, 位 = d.group(1) + d.group(2), d.span()
    elif m and 1 <= int(m.group(1)) <= 12 and 1 <= int(m.group(2)) <= 31:
        月日, 位 = m.group(1) + m.group(2), m.span()
    else:
        return None
    前 = "".join(re.findall(r"[\u4e00-\u9fffA-Za-z]", n[:位[0]]))
    後 = "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", n[位[1]:]))
    return 前, 月日, 後


def 比對雲端檔名(待, 名稱清單, 頻道對照=None):
    """待＝[(vid, 網址, 標題, 日期)]。回傳「雲端資料夾已有對應整理檔」的 vid 集合。
    檔名通常是「頻道簡稱＋月日＋幾個關鍵字」（例「緯來1126吳官隆」），所以：
    1) 簡稱要出現在頻道名稱裡，月日與影片發布日相差 ≤1 天；
    2) 檔名有關鍵字的，要有連續 2 字出現在影片標題（直播／short 另認「直播」「shorts」）才算同一支；
    3) 檔名沒關鍵字的（例「通勤族1126」），同頻道同日有幾份就視為對應幾支（由最早發布者起算），不會整批吞掉。"""
    頻道對照 = 頻道對照 or 頻道名
    解 = [x for x in (_拆檔名(n, d) for n, d in 名稱清單) if x and x[0]]
    已 = set()
    for 前, 月日, 後 in 解:
        for v in 待:
            if v[0] in 已:
                continue
            日 = pd.to_datetime(v[3], errors="coerce")
            if pd.isna(日) or 前 not in (頻道對照.get(v[0]) or ""):
                continue
            if abs((pd.Timestamp(year=日.year, month=int(月日[:2]), day=int(月日[2:])) - 日).days) > 1:
                continue
            標 = (v[2] or "").lower()
            if not 後:
                continue
            字 = [後[i:i + 2].lower() for i in range(len(後) - 1)]
            if (any(g in 標 for g in 字 if not g.isdigit())) or (後.lower().startswith("short") and "short" in 標):
                已.add(v[0])
                break
    # 無關鍵字的檔名：以頻道＋月日計份數
    份數 = {}
    for 前, 月日, 後 in 解:
        if not 後:
            份數[(前, 月日)] = 份數.get((前, 月日), 0) + 1
    for (前, 月日), 份 in 份數.items():
        候選 = sorted((v for v in 待 if v[0] not in 已 and 前 in (頻道對照.get(v[0]) or "")
                     and pd.notna(pd.to_datetime(v[3], errors="coerce"))
                     and abs((pd.Timestamp(year=pd.to_datetime(v[3]).year, month=int(月日[:2]), day=int(月日[2:])) - pd.to_datetime(v[3])).days) <= 1),
                    key=lambda v: 發布排序.get(v[0], v[3]))
        for v in 候選[:份]:
            已.add(v[0])
    return 已


# ---------- 影片 ----------
def 影片清單(設, 已看影片, 天數=3, 略過直播=True, 略過已整理=False):
    """回傳 [(影片id, 網址, 標題, 日期)]：頻道 RSS 近 天數 天的新片＋手動網址。"""
    來源 = engine.讀取設定檔(設, "video_sources.json") or {}
    結果 = {}
    下限 = dt.datetime.now(台北) - dt.timedelta(days=天數)
    for 頻 in 來源.get("頻道", []):
        try:
            r = requests.get("https://www.youtube.com/feeds/videos.xml", params={"channel_id": 頻["channel_id"]}, timeout=20)
            r.raise_for_status()
        except Exception as e:
            print(f"RSS 失敗 {頻.get('名稱')}：{e!r}")
            continue
        for 項 in re.findall(r"<entry>(.*?)</entry>", r.text, re.S):
            vid = re.search(r"<yt:videoId>([^<]+)", 項)
            發 = re.search(r"<published>([^<]+)", 項)
            標 = re.search(r"<title>([^<]*)", 項)
            if not (vid and 發):
                continue
            時 = dt.datetime.fromisoformat(發.group(1)).astimezone(台北)
            if 時 >= 下限:
                頻道名[vid.group(1)] = 頻.get("名稱", "")
                發布時間[vid.group(1)] = f"{時:%m/%d %H:%M}"
                發布排序[vid.group(1)] = 時.isoformat()
                結果[vid.group(1)] = (vid.group(1), f"https://www.youtube.com/watch?v={vid.group(1)}",
                                    (標.group(1) if 標 else ""), f"{時:%Y-%m-%d}")
    網址們 = list(來源.get("網址", [])) + [u for u in os.environ.get("VIDEO_URLS", "").split() if u]
    for u in 網址們:
        m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", u)
        if m:
            結果.setdefault(m.group(1), (m.group(1), f"https://www.youtube.com/watch?v={m.group(1)}", "", ""))
    略過 = [k for k in (來源.get("略過關鍵字") or ["直播"]) if k]   # 直播常常好幾個小時，額度吃不消
    整理 = 已整理清單(設) if 略過已整理 else []
    名稱們 = 雲端名稱清單(設) if 略過已整理 else []
    現在 = dt.datetime.now(台北)

    def 可能直播中(v):
        """標題有「直播」且發布不到 18 小時 → 可能還在播，先略過；超過 18 小時視為已結束，當一般影片整理（12/13 TAi：不要漏直播回放）。"""
        if not (略過直播 and any(k in v[2] for k in 略過)):
            return False
        發 = 發布排序.get(v[0])
        if not 發:
            return True
        return (現在 - dt.datetime.fromisoformat(發)).total_seconds() < 18 * 3600

    def 要處理(v):
        return v[0] not in 已看影片 and not 可能直播中(v)
    待 = [v for v in 結果.values() if 要處理(v)]
    if 整理 or 名稱們:
        已有 = 比對雲端檔名(待, 名稱們) if 名稱們 else set()
        留 = [v for v in 待 if v[0] not in 已有 and not 已整理過(v[2], v[3], 整理)]
        略過數[0] = len(待) - len(留)
        return 留
    略過數[0] = 0
    return 待


批次指令 = ("請用繁體中文完整整理以下所有影片，不要只寫摘要，也不要加入你自己的看法。一個影片一個文字檔案\n"
          "格式：一、基本資料，頻道、日期（YYYY-MM-DD）、長度各占一行，例如「頻道：xxx」「日期：2026-11-07」。"
          "二、逐段內容（時間點、講什麼、理由），保留所有數字。"
          "三、提到的股票（每檔一行：代號 名稱：看多或看空。理由：…，有價位要寫）。"
          "四、所有「如果…就…」的判斷條件（有提到股票名稱、均線天數或價位的要原樣寫出來，例如「台積電站回 20 週均線就買回」）。"
          "五、引用的資料來源。六、畫面上的圖表與字卡。"
          "七、影片本身前後矛盾或沒說清楚的地方（不要用你自己的知識判斷股價、EPS 等數字對不對，你的資料可能不是最新的）。"
          + 字彙檢核指令)
預設雲端資料夾 = "https://drive.google.com/drive/folders/1OIjaCrzeQ06C2XwsoqKsI4PfetCOIudt"


每則影片數 = 10


def 提醒訊息(新, 資料夾網址=預設雲端資料夾, 每則=每則影片數):
    """組成可一次複製貼上的 LINE 訊息：整理指令＋雲端資料夾連結＋影片清單（含發布時間）。
    每 10 部影片一則，超過就多則；每則都完整，可單獨貼給 Gemini。"""
    開頭 = (批次指令 + "\n\n做完把整理文字存成 .txt 上傳雲端資料夾\n" + 資料夾網址 + "\n\n\n影片連結如下\n\n")
    項目 = [f"▪ {頻道名.get(vid, '')}｜{標題[:45]}\n發布：{發布時間.get(vid) or 日期}\n{網址}" for vid, 網址, 標題, 日期 in 新]
    組們 = [項目[i:i + 每則] for i in range(0, len(項目), 每則)]
    多 = len(組們) > 1
    return [(f"【第 {n} / {len(組們)} 批，本批 {len(組)} 部】\n" if 多 else "") + 開頭 + "\n".join(組)
            for n, 組 in enumerate(組們, 1)]


def 新片提醒(設):
    """不用 Gemini：看頻道 RSS 有沒有新影片，有就傳 LINE（整理指令＋雲端資料夾＋影片連結，可一次複製），每支只提醒一次。"""
    表 = engine.讀取設定檔(設, "intake_seen.json") or {}
    已知 = set(表.get("影片", [])) | set(表.get("已通知", []))
    新 = 影片清單(設, 已知, 天數=2, 略過直播=False, 略過已整理=True)[:40]
    if not 新:
        print("沒有新影片")
        return 0
    新.sort(key=lambda v: 發布排序.get(v[0], v[3]), reverse=True)   # 最新的在前
    來源 = engine.讀取設定檔(設, "video_sources.json") or {}
    訊息們 = 提醒訊息(新, 來源.get("雲端資料夾") or 預設雲端資料夾)
    import notify
    notify.送出([{"type": "text", "text": t} for t in 訊息們[:5]], "新片提醒")
    表["已通知"] = sorted(set(表.get("已通知", [])) | {v[0] for v in 新})[-1000:]
    engine.儲存設定檔(設, "intake_seen.json", 表, f"新片提醒 {len(新)} 支")
    return len(新)


def 取字幕(vid):
    """用 youtube-transcript-api 抓字幕（文字比影片便宜很多）。抓不到（被 YouTube 擋、沒字幕）回傳 None。"""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        段 = YouTubeTranscriptApi().fetch(vid, languages=["zh-TW", "zh-Hant", "zh", "zh-Hans", "en"])
        文 = " ".join(x.text for x in 段).strip()
        return 文 if len(文) > 200 else None
    except Exception as e:
        print(f"  字幕抓不到（{type(e).__name__}），改請 Gemini 直接看影片", flush=True)
        return None


自動格式補充 = ("\n（輸出要求：直接輸出整理結果，不要寫思考過程；不要用 Markdown 符號（# * **）；"
             "第三段每檔股票只能寫成一行，格式「代號 名稱：看多／看空／中立。理由：…」。）")


def 清理整理(文字):
    """Gemini 有時把思考過程寫在前面、或用 Markdown 粗體：只留最後一份「一、基本資料」之後的正文，去掉 * 與 #。"""
    文字 = str(文字 or "")
    i = 文字.rfind("一、基本資料")
    if i > 0:
        文字 = 文字[i:]
    文字 = re.sub(r"\*\*|^#+\s*", "", 文字, flags=re.M)
    return re.sub(r"^\s*[*]\s+", "", 文字, flags=re.M)


def 抓字彙檢核(文字):
    """第八段「字彙檢核」：回傳 ['原寫法→建議寫法（理由）', …]；寫「無」或沒有這段就是空清單。"""
    m = re.search(r"八、\s*字彙檢核[^\n：:]*[：:]?(.*)", str(文字 or ""), re.S)
    if not m:
        return []
    行們 = [re.sub(r"^[\s\-•▪·\d.、)）]+", "", x).strip() for x in m.group(1).splitlines()]
    行們 = [x for x in 行們 if x and x not in ("無", "无", "沒有", "無。")]
    return 行們[:15]


def _影片id們(網址文字):
    return re.findall(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", str(網址文字 or ""))


def 掃描重複(影片們):
    """回傳 (清理後清單, 說明)：同一支影片（同 YouTube id）出現在不同筆、或同頻道同日同標題重複的，保留較完整的那筆。
    influencer_notes 以「頻道＋日期」為一筆，但 22:00 Claude 排程／Drive 補收／自動收件若各寫一份，可能混進同一支。"""
    說明, 留 = [], []
    見id, 見標題 = {}, {}
    for x in sorted(影片們, key=lambda r: -len(r.get("股票") or [])):   # 股票多的先佔位
        ids = set(_影片id們(x.get("影片")))
        標 = (x.get("頻道"), x.get("日期"), (x.get("標題") or "")[:30])
        撞 = bool(ids) and all(i in 見id for i in ids)   # 全部影片都已出現在別筆才算重複（合併筆有新影片就保留）
        if not ids and x.get("標題") and 標 in 見標題:
            撞 = True
        if 撞:
            說明.append(f"{x.get('頻道')} {x.get('日期')} {(x.get('標題') or '')[:20]} 重複")
            continue
        for i in ids:
            見id[i] = True
        if x.get("標題"):
            見標題[標] = True
        留.append(x)
    return 留, 說明


def 每日狀態(設, 影片們=None, 今=None):
    """寫 influencer_daily.json（近 30 個日期：筆數、來源）並回傳「最新開盤日」當天的筆數。
    收尾排在「開盤日前一晚」（週日～週四 22:40）：檢查資料庫最新的開盤日（週日晚上就是上週五）有沒有網紅摘要，
    一筆都沒有 → LINE 提醒。"""
    影片們 = 影片們 if 影片們 is not None else engine.讀取網紅說法(設)
    表 = {}
    for x in 影片們:
        d = x.get("日期")
        if not d:
            continue
        e = 表.setdefault(d, {"筆數": 0, "來源": {}})
        e["筆數"] += 1
        來 = x.get("來源") or "手動"
        e["來源"][來] = e["來源"].get(來, 0) + 1
    近 = {k: 表[k] for k in sorted(表)[-30:]}
    目標 = 今
    if not 目標:
        try:
            目標 = str(engine.讀取資料庫(最近天數=7)["date"].max())[:10]
        except Exception as e:
            print("讀不到資料庫日期：", repr(e))
    n = 近.get(目標, {}).get("筆數", 0) if 目標 else 0
    近["_檢查"] = {"最新開盤日": 目標, "當日筆數": n, "檢查於": dt.datetime.now(台北).isoformat(timespec="minutes")}
    engine.儲存設定檔(設, "influencer_daily.json", 近, f"網紅每日狀態 {目標}")
    if 目標 and not n:
        _通知(f"⚠️ 最新開盤日 {目標} 還沒有任何一支網紅摘要。\n"
            "自動收件已再補跑一次；可到 04 網紅收件匣手動貼 Gemini 整理。", "網紅每日檢查")
    return n


def 每日整理(設):
    """開盤日前一晚（週日～週四）22:40 收尾：補跑一次影片收件 → 去重掃描 → 寫每日狀態（沒更新就 LINE 提醒）。"""
    try:
        收影片(設)
    except Exception:
        traceback.print_exc()
    try:   # 收尾時還沒整理的影片：合成一則 LINE 附連結（你在 22:00 前沒來得及處理的，隔天開盤前還能手動補）
        表, 已看影片, _ = _已看(設)
        剩 = 影片清單(設, 已看影片, 略過已整理=True)
        if 剩:
            _通知("🎬 仍有 %d 支影片沒整理（自動失敗或額度用完），可貼 Gemini 手動整理：\n" % len(剩)
                + "\n".join(f"{頻道名.get(v[0], '')}｜{v[2][:30]}\n{v[1]}" for v in 剩[:8]), "網紅每日檢查")
    except Exception as e:
        print("剩餘影片檢查失敗：", repr(e))
    影片們 = engine.讀取網紅說法(設)
    清, 說明 = 掃描重複(影片們)
    if 說明:
        print("清掉重複：", "；".join(說明))
        engine.儲存網紅說法(設, 清)
        影片們 = 清
    n = 每日狀態(設, 影片們)
    print(f"今天網紅摘要 {n} 筆；重複清掉 {len(說明)} 筆")


def 同集只留一版(待):
    """同頻道、同一天、標題【】裡相同的影片（例如 60 秒、字幕版、直播三個版本）只整理一版：
    優先完整版（非 shorts／60秒），省免費額度。其餘回傳給呼叫端記為已看。"""
    def 核心(標題):
        m = re.search(r"【([^】]{4,})】", 標題 or "")
        return m.group(1) if m else None
    def 短(標題):
        return bool(re.search(r"shorts|60秒|一分鐘", 標題 or "", re.I))
    留, 略 = [], []
    組 = {}
    for v in 待:
        k = 核心(v[2])
        if not k:
            留.append(v)
            continue
        組.setdefault((頻道名.get(v[0], ""), v[3], k), []).append(v)
    for 們 in 組.values():
        們 = sorted(們, key=lambda v: 短(v[2]))
        留.append(們[0])
        略 += 們[1:]
    return 留, 略


def 併入同日(舊們, v):
    """influencer_notes 以「頻道＋日期」為一筆：同頻道同一天第二支影片要併進去（股票、條件、標題），不能覆蓋。"""
    for x in 舊們:
        if x.get("頻道") == v.get("頻道") and x.get("日期") == v.get("日期"):
            if v.get("影片") and v["影片"] in str(x.get("影片", "")):
                return 舊們   # 同一支已收過
            已 = {(s.get("代號") or s.get("名稱"), s.get("看法")) for s in x.get("股票", [])}
            x["股票"] = list(x.get("股票", [])) + [s for s in v.get("股票", []) if (s.get("代號") or s.get("名稱"), s.get("看法")) not in 已]
            x["條件"] = list(x.get("條件", [])) + [c for c in v.get("條件", []) if c not in x.get("條件", [])]
            x["條件數"] = int(x.get("條件數") or 0) + int(v.get("條件數") or 0)
            x["紅旗"] = sorted(set(x.get("紅旗", [])) | set(v.get("紅旗", [])))
            x["查核"] = list(x.get("查核", [])) + list(v.get("查核", []))
            x["標題"] = "／".join(t for t in (x.get("標題"), v.get("標題")) if t)
            x["影片"] = " ".join(t for t in (x.get("影片"), v.get("影片")) if t)
            return 舊們
    return engine.合併網紅說法(舊們, [v])


短片每批 = 5   # 12/06 實測 8 支一次會超過 10 分鐘等候，改 5 支


def 是短片(vid, 標題=""):
    """Shorts／60 秒短片：先看標題，再問 youtube.com/shorts/ 網址（短片回 200，一般影片會轉址）。"""
    if re.search(r"#?shorts|60秒|一分鐘|1分鐘", 標題 or "", re.I):
        return True
    try:
        r = requests.head(f"https://www.youtube.com/shorts/{vid}", allow_redirects=False, timeout=10)
        return r.status_code == 200
    except Exception:
        return False


def 排工作(待):
    """長片一支一次；短片每 短片每批 支打包成一次呼叫（免費額度是算「次數」，短片打包最省）。"""
    長, 短 = [], []
    for v in 待:
        (短 if 是短片(v[0], v[2]) else 長).append(v)
    return [[v] for v in 長] + [短[i:i + 短片每批] for i in range(0, len(短), 短片每批)]


def 批次說明(n):
    return (f"以下共有 {n} 支影片。請依照影片給的順序，分別完整整理每一支，"
            f"每支開頭單獨一行寫「=====影片 k=====」（k 是 1 到 {n}），接著照下面的格式。\n")


def 拆批次(文字, n):
    """依「=====影片 k=====」切開打包的回答，回傳長度 n 的清單（缺的是 None）。"""
    段們 = [None] * n
    for m in re.finditer(r"=+\s*影片\s*(\d+)\s*=+(.*?)(?==+\s*影片\s*\d+\s*=+|\Z)", 文字 or "", re.S):
        k = int(m.group(1)) - 1
        if 0 <= k < n and "三、" in m.group(2):
            段們[k] = m.group(2).strip()
    return 段們


def _金鑰們(設):
    return [k for k in (engine.清理金鑰(設.get(n)) if str(設.get(n, "")).strip() else "" for n in ("GEMINI_API_KEY", "GEMINI_API_KEY_2")) if k]


def 收影片(設):
    金鑰們 = _金鑰們(設)
    if not 金鑰們:
        print("沒有 GEMINI_API_KEY，略過影片")
        return 0, 0
    表, 已看影片, 已看檔 = _已看(設)
    待 = 影片清單(設, 已看影片, 略過已整理=True)   # 雲端資料夾已經有人工整理的就不再做
    失敗表 = 表.setdefault("失敗次數", {})
    放棄 = [v for v in 待 if 失敗表.get(v[0], 0) >= 失敗上限]
    if 放棄:
        print(f"{len(放棄)} 支影片已累計失敗 {失敗上限} 次以上（私人／會員／無可用格式等），不再重試：" + "、".join(v[0] for v in 放棄))
    待 = [v for v in 待 if 失敗表.get(v[0], 0) < 失敗上限]
    待.sort(key=lambda v: 發布排序.get(v[0], v[3]))   # 舊的先做
    待, 同集 = 同集只留一版(待)
    if 同集:
        print(f"同一集的其他版本 {len(同集)} 支不重複整理")
        已看影片 |= {v[0] for v in 同集}
    待 = 待[: int(os.environ.get("INTAKE_MAX") or 20)]
    print(f"待處理影片 {len(待)} 支（金鑰 {len(金鑰們)} 把）")
    if not 待:
        if 同集:
            表["影片"] = sorted(已看影片)[-1000:]
            engine.儲存設定檔(設, "intake_seen.json", 表, "自動收件：同集其他版本")
        return 0, 0
    今 = engine.讀取資料庫(最近天數=7)
    今 = 今[今["date"] == 今["date"].max()]
    名稱表 = dict(zip(今["name"], 今["code"]))
    名表 = dict(zip(今["code"], 今["name"]))
    長片模型 = os.environ.get("INTAKE_MODEL") or "gemini-flash-latest"
    省模型 = os.environ.get("INTAKE_LITE_MODEL") or "gemini-flash-lite-latest"
    新, 失敗, 開始, 待人工 = [], 0, time.time(), []
    用盡 = set()   # (模型, 金鑰) 今天額度用完的組合
    忙線重試 = set()

    def 呼叫(部分們, 短片=False):
        """長片先用 Flash（品質好），額度用完或忙線就改 Flash-Lite；短片打包直接用 Flash-Lite（每天 500 次，最省）。
        第 2 把金鑰先用：第 1 把網站其他 AI 功能也在用。"""
        內容 = {"contents": [{"role": "user", "parts": 部分們}],
              "generationConfig": {"temperature": 0.2, "maxOutputTokens": 30000,
                                 "mediaResolution": "MEDIA_RESOLUTION_LOW",   # 低解析度：影片用的字數約少 2/3，省額度
                                 "thinkingConfig": {"thinkingLevel": "low"}}}
        模型們 = [省模型] if 短片 else [長片模型, 省模型]
        組合 = [(m, k) for m in 模型們 for k in reversed(金鑰們) if (m, k) not in 用盡]
        最後 = None
        for m, k in 組合:
            try:
                # 遇到 429（每分鐘上限）等 65 秒再試一次，還是不行就換下一把金鑰／省額度模型
                回應, _ = engine.Gemini呼叫(內容, k, m, 每個試幾次=2, 逾時=影片逾時秒, 換模型=False, 等429秒=65)
                if m != 模型們[0]:
                    print(f"  改用 {m} 完成", flush=True)
                候選 = (回應.json().get("candidates") or [{}])[0]
                return "".join(p.get("text", "") for p in (候選.get("content") or {}).get("parts", []) if not p.get("thought")).strip()
            except RuntimeError as e:
                最後 = e
                if "額度" in str(e):
                    用盡.add((m, k))
                    print(f"  {m} 第 {金鑰們.index(k) + 1} 把金鑰額度用完，換下一個", flush=True)
                    continue
                if "忙線" in str(e):
                    continue
                raise
        raise 最後 or RuntimeError("Gemini 額度用完了")

    def 收下(項, 文字):
        vid, 網址, 標題, 日期 = 項
        v = engine.解析影片整理(清理整理(文字), 名稱表)
        if not v:
            return False
        v["頻道"] = 頻道名.get(vid) or v.get("頻道")   # 用 RSS 的頻道全名，和雲端整理的名稱一致
        v["日期"] = 日期 or v.get("日期")             # 用 YouTube 發布日（Gemini 偶爾把年份看錯）
        v["標題"] = 標題 or v.get("標題")
        v["影片"] = 網址
        v["來源"] = "自動收件"
        v["字彙檢核"] = 抓字彙檢核(文字)
        v["查核"] = engine.初步查核網紅(v, 名表)
        新.append(v)
        已看影片.add(vid)
        # 每支做完就存檔：中途被截斷也不會白做
        engine.儲存網紅說法(設, 併入同日(engine.讀取網紅說法(設), v))
        表["影片"] = sorted(已看影片)[-1000:]
        engine.儲存設定檔(設, "intake_seen.json", 表, f"自動收件：影片 {vid}")
        print(f"  完成 {標題[:30]}（{len(v['股票'])} 檔股票）", flush=True)
        return True

    工作 = 排工作(待)   # 長片一支一次；短片每批最多 短片每批 支打包，省「每天次數」額度
    print(f"排成 {len(工作)} 次呼叫（短片打包 {sum(len(w) for w in 工作 if len(w) > 1)} 支）", flush=True)
    while 工作:
        組 = 工作.pop(0)
        if time.time() - 開始 > 影片時限秒:
            print("已超過時間上限，剩下的影片下次再處理")
            break
        if not _額度夠(設, "影片"):
            break
        t0 = time.time()
        print("處理 " + "、".join(f"{u} {t[:25]}" for _, u, t, _ in 組), flush=True)
        try:
            if len(組) == 1:
                vid, 網址, 標題, _ = 組[0]
                字幕 = 取字幕(vid)
                if 字幕:
                    print(f"  用字幕（{len(字幕)} 字）", flush=True)
                    素材 = {"text": "以下是這支影片的逐字稿（YouTube 自動字幕，可能有同音錯字，請依上下文修正股票與公司名稱；沒有畫面資訊，第六點請寫「無」）：\n"
                                   + 字幕[:200000] + f"\n\n影片標題：{標題}\n影片網址：{網址}"}
                else:
                    素材 = {"file_data": {"file_uri": 網址}, "video_metadata": {"fps": 影片取樣fps}}
                文字 = 呼叫([素材, {"text": 網紅指令 + 自動格式補充}])
                if not 收下(組[0], 文字):
                    raise RuntimeError("解析不出「三、提到的股票」")
            else:
                部分們 = [{"file_data": {"file_uri": u}, "video_metadata": {"fps": 影片取樣fps}} for _, u, _, _ in 組]
                文字 = 呼叫(部分們 + [{"text": 批次說明(len(組)) + 網紅指令 + 自動格式補充}], 短片=True)
                段們 = 拆批次(文字, len(組))
                沒成 = [項 for 項, 段 in zip(組, 段們) if not (段 and 收下(項, 段))]
                if 沒成:   # 打包的回答缺了幾支：那幾支改成一支一次重做
                    print(f"  打包有 {len(沒成)} 支沒整理好，改成一支一次重試", flush=True)
                    工作 = [[項] for 項 in 沒成] + 工作
            print(f"  （{time.time() - t0:.0f} 秒）", flush=True)
        except Exception as e:
            print(f"  失敗（{time.time() - t0:.0f} 秒）：{e!r}", flush=True)
            if "忙線" in str(e) and 組[0][0] not in 忙線重試:   # Gemini 忙線：排到最後再試一次
                忙線重試.add(組[0][0])
                工作.append(組)
                continue
            if len(組) > 1 and "額度" not in str(e):   # 打包整批失敗（例如太長）：拆成一支一次
                工作 = [[項] for 項 in 組] + 工作
                continue
            永久 = any(k in str(e) for k in ("cannot be processed", "does not have permission", "no supported video format"))
            for 項 in 組:   # 記失敗次數：Gemini 說影片無法處理／沒權限就一次放棄，其餘累計 3 次放棄，避免每輪都白燒呼叫次數
                失敗表[項[0]] = 失敗表.get(項[0], 0) + (失敗上限 if 永久 else 1)
            try:
                engine.儲存設定檔(設, "intake_seen.json", 表, "自動收件：記錄影片失敗次數")
            except Exception as e2:
                print("記錄失敗次數失敗：", repr(e2))
            失敗 += len(組)
            待人工 += [f"{t[:30]} {u}" for _, u, t, _ in 組]
            if "額度" in str(e):   # 金鑰都用完，後面的影片只會一樣失敗，直接列給人工處理
                待人工 += [f"{t[:30]} {u}" for w in 工作 for _, u, t, _ in w]
                print("額度用完，剩下的影片改列人工清單", flush=True)
                break
    print(f"本次完成 {len(新)} 支、失敗 {失敗} 支；剩下的影片會出現在下一次 LINE 新片提醒")
    if (新 or 失敗) and os.environ.get("INTAKE_LINE") == "1":   # 預設不另外推播，省 LINE 額度
        旗 = [f"{v['頻道']} {v['日期']}：" + "；".join(v["查核"]) for v in 新 if v["查核"]]
        _通知(f"🎬 自動收到 {len(新)} 支網紅影片摘要" + (f"（{失敗} 支失敗）" if 失敗 else "")
            + ("\n🚩 初步查核：\n" + "\n".join(旗) if 旗 else "")
            + ("\n\n✋ 這些沒整理成功，可貼連結到 Gemini 手動整理（指令在網站 04 選股 → 網紅收件匣）：\n" + "\n".join(待人工[:8]) if 待人工 else ""))
    return len(新), 失敗


# ---------- 券商報告 ----------
def 雲端檔案(資料夾, 金鑰):
    r = requests.get("https://www.googleapis.com/drive/v3/files", timeout=30, params={
        "q": f"'{資料夾}' in parents and trashed=false", "key": 金鑰, "pageSize": 200, "orderBy": "createdTime desc",
        "fields": "files(id,name,mimeType,createdTime)"})
    r.raise_for_status()
    return [f for f in r.json().get("files", []) if f["mimeType"] in ("application/pdf", "image/jpeg", "image/png")]


def 收券商(設):
    金鑰 = engine.清理金鑰(設.get("GEMINI_API_KEY"))
    谷歌, 資料夾 = os.environ.get("GOOGLE_API_KEY", "").strip(), os.environ.get("DRIVE_FOLDER_ID", "").strip()
    if not (金鑰 and 谷歌 and 資料夾):
        print("沒有設定 GEMINI_API_KEY／GOOGLE_API_KEY／DRIVE_FOLDER_ID，略過券商報告")
        return 0, 0
    表, _, 已看檔 = _已看(設)
    待 = [f for f in 雲端檔案(資料夾, 谷歌) if f["id"] not in 已看檔][: int(os.environ.get("INTAKE_MAX") or 15)]
    print(f"待處理檔案 {len(待)} 個")
    if not 待:
        return 0, 0
    模型 = 設.get("GEMINI_MODEL") or "gemini-flash-latest"
    筆數, 失敗, 全 = 0, 0, engine.讀取券商報告(設, 嚴格=True)
    for f in 待:
        if not _額度夠(設, "券商報告"):
            break
        try:
            檔 = requests.get(f"https://www.googleapis.com/drive/v3/files/{urllib.parse.quote(f['id'])}",
                            params={"alt": "media", "key": 谷歌}, timeout=120)
            檔.raise_for_status()
            列 = engine.AI讀券商報告(檔.content, f["name"], "Gemini", 金鑰, 模型)
            全 = engine.合併券商報告(全, 列)
            筆數 += len(列)
            已看檔.add(f["id"])   # 讀成功（就算 0 筆，例如不是報告）才登記，失敗的下次再試
        except Exception as e:
            失敗 += 1
            print(f"檔案 {f['name']} 失敗：{e!r}")
    if 已看檔 - set(表.get("檔案", [])):
        if 筆數:
            engine.儲存券商報告(設, 全)
        表["檔案"] = sorted(已看檔)[-2000:]
        engine.儲存設定檔(設, "intake_seen.json", 表, f"自動收件：券商報告 {筆數} 筆")
        _通知(f"📑 自動收到券商報告 {筆數} 筆" + (f"（{失敗} 個檔案失敗，下次重試）" if 失敗 else ""))
    return 筆數, 失敗


if __name__ == "__main__":
    模式 = sys.argv[1] if len(sys.argv) > 1 else "all"
    設 = _設定()
    if 模式 == "remind":
        新片提醒(設)
        sys.exit(0)
    if 模式 == "daily":
        每日整理(設)
        sys.exit(0)
    if 模式 == "usage":
        _通知(engine.AI用量小卡(設), "Gemini用量")
        sys.exit(0)
    出錯 = []
    for 名, 函 in (("videos", 收影片), ("brokers", 收券商)):
        if 模式 in ("all", 名):
            try:
                _, 敗 = 函(設)
                if 敗 and 名 != "videos":   # 影片失敗（忙線、逾時）沒記成已看，下一輪會自動重試，不另外發 LINE
                    出錯.append(f"{名}：{敗} 筆失敗")
            except Exception as e:
                traceback.print_exc()
                出錯.append(f"{名}：{e!r}"[:200])
            finally:
                try:
                    engine.AI用量紀錄(設, "自動收件-" + 名)
                except Exception as e:
                    print("用量紀錄失敗：", repr(e))
    if 出錯:
        _通知("❌ 自動收件有問題\n" + "\n".join(出錯) + "\n（可到 GitHub Actions 看詳細紀錄）")
        sys.exit(1)
