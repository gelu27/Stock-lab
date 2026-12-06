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


if __name__ == "__main__":
    main()
