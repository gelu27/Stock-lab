# 自動檢查：每個頁面都能打開、沒有錯誤（GitHub Actions 每次改程式都會跑）
#   本機執行：python tests/test_pages.py
import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

程式 = Path(__file__).resolve().parent.parent / "app.py"


頁面清單 = ["01 / 市場總覽", "02 / 我的股票", "03 / 個股查詢", "04 / 選股", "05 / 月營收", "06 / 主動式 ETF", "07 / 每日評分", "08 / 回測", "09 / 使用統計"]


def 切頁(at, 頁):
    """導覽改成兩層（大項＋頁面）後，直接設定 session 的「頁面」再重跑，等同點選。"""
    at.session_state["頁面"] = 頁
    return at.run()


def main():
    at = AppTest.from_file(str(程式), default_timeout=600)
    at.run()
    錯誤 = []
    if at.exception:
        錯誤.append(("開啟網站", [e.value for e in at.exception]))
    for 頁 in 頁面清單:
        切頁(at, 頁)
        訊息 = [e.value for e in at.exception]
        print(f"{頁}：{'❌ ' + 訊息[0][:200] if 訊息 else '✅ 正常'}")
        if 訊息:
            錯誤.append((頁, 訊息))
    # 首頁完整版面（22 個區塊）：區塊出錯不會丟例外，只會顯示「暫時無法顯示」，所以也要看說明文字
    at.query_params["layout"] = "完整"
    切頁(at, "01 / 市場總覽")
    訊息 = [e.value for e in at.exception] + [c.value for c in at.caption if "暫時無法顯示" in c.value]
    print(f"首頁完整版面：{'❌ ' + 訊息[0][:200] if 訊息 else '✅ 正常'}")
    if 訊息:
        錯誤.append(("首頁完整版面", 訊息))
    # 個股頁：上市、上櫃、ETF 各一檔，6 個分頁都打開檢查（分頁只計算打開的那一個，所以要逐一切換）
    切頁(at, "03 / 個股查詢")
    for 代號 in ("2330", "8069", "0050"):
        選 = at.selectbox(key="個股查詢")
        項 = next((v for v in 選.options if v.startswith(代號 + " ")), None)
        if not 項:
            continue
        選.set_value(項).run()
        for 分頁 in ["📋 總覽", "💰 籌碼", "📊 基本面", "📈 技術", "🤖 AI 分析", "⚖️ 比較"]:
            at.session_state["個股分頁"] = 分頁
            at.run()
            訊息 = [e.value for e in at.exception] + [w.value for w in at.warning if "暫時無法顯示" in w.value]
            print(f"個股 {代號} {分頁}：{'❌ ' + 訊息[0][:200] if 訊息 else '✅ 正常'}")
            if 訊息:
                錯誤.append((f"個股 {代號} {分頁}", 訊息))
    # 新手模式：個股頁多一段白話結論，名詞旁邊有 ❓ 小卡
    at.session_state["新手模式"] = True
    at.session_state["個股分頁"] = "📋 總覽"
    at.run()
    訊息 = [e.value for e in at.exception] + [w.value for w in at.warning if "暫時無法顯示" in w.value]
    有白話 = any("白話一句話" in str(x.label) for x in at.expander)
    print(f"新手模式個股頁：{'❌ ' + 訊息[0][:200] if 訊息 else ('✅ 正常' if 有白話 else '❌ 沒看到白話結論')}")
    if 訊息 or not 有白話:
        錯誤.append(("新手模式個股頁", 訊息 or ["沒看到白話結論"]))
    # 手機模式：首頁改成「今天必須知道」等 3 個重點區塊，個股頁白話結論直接攤開
    at.session_state["新手模式"] = False
    at.session_state["手機模式"] = True
    at.query_params.pop("layout", None)
    at.session_state["首頁版面"] = "手機"
    切頁(at, "01 / 市場總覽")
    訊息 = [e.value for e in at.exception] + [c.value for c in at.caption if "暫時無法顯示" in c.value]
    有必知 = any("今天必須知道" in m.value for m in at.markdown)
    print(f"手機模式首頁：{'❌ ' + 訊息[0][:200] if 訊息 else ('✅ 正常' if 有必知 else '❌ 沒看到今天必須知道')}")
    if 訊息 or not 有必知:
        錯誤.append(("手機模式首頁", 訊息 or ["沒看到今天必須知道"]))
    for 頁 in ("02 / 我的股票", "03 / 個股查詢"):
        切頁(at, 頁)
        訊息 = [e.value for e in at.exception]
        print(f"手機模式 {頁}：{'❌ ' + 訊息[0][:200] if 訊息 else '✅ 正常'}")
        if 訊息:
            錯誤.append((f"手機模式 {頁}", 訊息))
    if 錯誤:
        print(f"\n共 {len(錯誤)} 個頁面有錯誤")
        sys.exit(1)


if __name__ == "__main__":
    main()
