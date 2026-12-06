# 自動收件可行性實測（只測不寫入、不傳 LINE）：python intake_probe.py
# 對頻道 RSS 近 2 天的影片（或 VIDEO_URLS 指定的網址），用 Gemini 直接看 YouTube，
# 記錄每支花多久、用了多少 token、能不能解析成網站格式，並把整理全文印在紀錄裡供比對品質。
import json
import os
import re
import sys
import time

import requests

import auto_intake as ai
import engine

sys.stdout.reconfigure(line_buffering=True)


def 呼叫(金鑰, 模型, 網址, fps, 逾時, 思考):
    部分 = {"file_data": {"file_uri": 網址}}
    if fps:
        部分["video_metadata"] = {"fps": fps}
    生成 = {"temperature": 0.2, "maxOutputTokens": 12000, "mediaResolution": "MEDIA_RESOLUTION_LOW"}
    if 思考:
        生成["thinkingConfig"] = {"thinkingLevel": 思考}
    內容 = {"contents": [{"role": "user", "parts": [部分, {"text": ai.網紅指令}]}], "generationConfig": 生成}
    t0 = time.time()
    try:
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{模型}:generateContent",
                          headers={"x-goog-api-key": 金鑰}, json=內容, timeout=逾時)
    except requests.RequestException as e:
        return {"狀態": type(e).__name__, "秒": round(time.time() - t0)}, ""
    秒 = round(time.time() - t0)
    if r.status_code != 200:
        try:
            訊息 = r.json()["error"]["message"][:300]
        except Exception:
            訊息 = r.text[:300]
        return {"狀態": r.status_code, "秒": 秒, "訊息": 訊息}, ""
    j = r.json()
    u = j.get("usageMetadata", {})
    細 = {d.get("modality"): d.get("tokenCount") for d in u.get("promptTokensDetails", [])}
    文字 = ai.engine._Gemini文字(r)
    i = 文字.rfind("一、基本資料")
    if i > 0:
        文字 = 文字[i:]   # 有時會把思考過程寫在前面，只留最後一份正式整理
    return {"狀態": 200, "秒": 秒, "模型版本": j.get("modelVersion"), "輸入": u.get("promptTokenCount"),
            "影像": 細.get("VIDEO"), "聲音": 細.get("AUDIO"), "輸出": u.get("candidatesTokenCount"),
            "思考": u.get("thoughtsTokenCount"), "約分鐘": round((細.get("AUDIO") or 0) / 32 / 60, 1)}, 文字


def main():
    設 = ai._設定()
    金鑰們 = [engine.清理金鑰(os.environ.get(k)) for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_2") if os.environ.get(k, "").strip()]
    print(f"金鑰 {len(金鑰們)} 把")
    模型們 = [m for m in (os.environ.get("PROBE_MODELS") or "gemini-flash-latest").split(",") if m]
    fps = float(os.environ.get("PROBE_FPS") or 0.2)
    思考 = os.environ.get("PROBE_THINKING", "low")
    上限 = int(os.environ.get("PROBE_MAX") or 6)
    逾時 = int(os.environ.get("PROBE_TIMEOUT") or 600)
    if os.environ.get("VIDEO_URLS", "").strip():
        待 = ai.影片清單(設, set(), 天數=0)
    else:
        待 = ai.影片清單(設, set(), 天數=2, 略過直播=False)
    待 = 待[:上限]
    print(f"測 {len(待)} 支，模型 {模型們}，fps={fps}，思考={思考}，逾時 {逾時} 秒")
    今 = engine.讀取資料庫(最近天數=7)
    今 = 今[今["date"] == 今["date"].max()]
    名稱表 = dict(zip(今["name"], 今["code"]))
    結果 = []
    for i, (vid, 網址, 標題, 日期) in enumerate(待):
        for 模型 in 模型們:
            金鑰 = 金鑰們[i % len(金鑰們)]
            r, 文字 = 呼叫(金鑰, 模型, 網址, fps, 逾時, 思考)
            if r["狀態"] == 400 and 思考 and "thinking" in r.get("訊息", "").lower():
                r, 文字 = 呼叫(金鑰, 模型, 網址, fps, 逾時, "")
                r["備註"] = "不支援 thinkingLevel，改不設"
            解析 = engine.解析影片整理(文字, 名稱表) if 文字 else None
            r.update({"影片": vid, "頻道": ai.頻道名.get(vid, ""), "標題": 標題[:40], "模型": 模型,
                      "金鑰": i % len(金鑰們) + 1, "字數": len(文字), "解析股票數": len(解析["股票"]) if 解析 else None})
            結果.append(r)
            print("結果 " + json.dumps(r, ensure_ascii=False))
            if 文字:
                print(f"=====全文 {vid} {模型}=====\n{文字}\n=====全文結束=====")
            time.sleep(5)
    print("總表")
    for r in 結果:
        print(json.dumps(r, ensure_ascii=False))
    with open(os.environ.get("GITHUB_STEP_SUMMARY", "/dev/null"), "a") as f:
        f.write("| 頻道 | 標題 | 模型 | 金鑰 | 狀態 | 秒 | 約分鐘 | 輸入 token | 解析股票數 |\n|---|---|---|---|---|---|---|---|---|\n")
        for r in 結果:
            f.write(f"| {r['頻道']} | {r['標題']} | {r['模型']} | {r['金鑰']} | {r['狀態']} | {r['秒']} | {r.get('約分鐘')} | {r.get('輸入')} | {r['解析股票數']} |\n")





def 打包測試():
    """PROBE_BATCH=1：用自動收件同一套排法（長片一支、短片打包），只印結果不寫入。"""
    設 = ai._設定()
    金鑰 = engine.清理金鑰(os.environ.get("GEMINI_API_KEY_2") or os.environ.get("GEMINI_API_KEY"))
    待 = ai.影片清單(設, set(), 天數=0 if os.environ.get("VIDEO_URLS", "").strip() else 2, 略過直播=False)
    工作 = ai.排工作(待[: int(os.environ.get("PROBE_MAX") or 12)])
    print(f"排成 {len(工作)} 次：" + str([len(w) for w in 工作]))
    今 = engine.讀取資料庫(最近天數=7)
    今 = 今[今["date"] == 今["date"].max()]
    名稱表 = dict(zip(今["name"], 今["code"]))
    for 組 in 工作:
        if len(組) == 1:
            continue   # 長片前面已經測過，這裡只測打包
        部分們 = [{"file_data": {"file_uri": u}, "video_metadata": {"fps": ai.影片取樣fps}} for _, u, _, _ in 組]
        內容 = {"contents": [{"role": "user", "parts": 部分們 + [{"text": ai.批次說明(len(組)) + ai.網紅指令 + ai.自動格式補充}]}],
              "generationConfig": {"temperature": 0.2, "maxOutputTokens": 30000, "mediaResolution": "MEDIA_RESOLUTION_LOW",
                                 "thinkingConfig": {"thinkingLevel": "low"}}}
        t0 = time.time()
        r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent",
                          headers={"x-goog-api-key": 金鑰}, json=內容, timeout=600)
        print(f"打包 {len(組)} 支：狀態 {r.status_code}，{time.time() - t0:.0f} 秒，用量 {r.json().get('usageMetadata', {}).get('promptTokenCount') if r.ok else r.text[:200]}")
        if not r.ok:
            continue
        文 = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"] if not p.get("thought"))
        for (vid, u, t, _), 段 in zip(組, ai.拆批次(文, len(組))):
            v = engine.解析影片整理(ai.清理整理(段), 名稱表) if 段 else None
            print(f"結果 {vid} {t[:30]}：" + (f"{len(v['股票'])} 檔股票" if v else "沒整理到"))
        print("=====打包全文=====\n" + 文[:6000] + "\n=====打包全文結束=====")


if __name__ == "__main__":
    打包測試() if os.environ.get("PROBE_BATCH") == "1" else main()
