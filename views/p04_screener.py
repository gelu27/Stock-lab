# 04 選股：由 app.py 的 執行頁面() 在同一個命名空間執行，可直接用 app.py 的共用函式與資料。
def _AI引擎():
    設定 = _設定()
    if str(設定.get("GEMINI_API_KEY", "")).strip():
        return "Gemini", engine.清理金鑰(設定["GEMINI_API_KEY"]), str(設定.get("GEMINI_MODEL", "gemini-flash-latest"))
    return "Claude", engine.清理金鑰(設定.get("ANTHROPIC_API_KEY")), str(設定.get("AI_MODEL", "claude-opus-5-5"))


def 券商報告上傳區():
    if not 可編輯():
        st.caption("上傳報告會用到 AI 額度，請先在 01 市場總覽的庫存區輸入密碼解鎖。")
        return
    引擎, 金鑰, 模型 = _AI引擎()
    if not 金鑰:
        st.caption("要讀報告需要在 Secrets 設定 GEMINI_API_KEY。")
        return
    檔們 = st.file_uploader("上傳券商報告 PDF，或「每日研究報告」這類目標價截圖（可一次多個）",
                           type=["pdf", "png", "jpg", "jpeg"], accept_multiple_files=True, key="券商上傳")
    if 檔們 and st.button(f"🤖 讀取 {len(檔們)} 個檔案", key="讀券商", type="primary"):
        新們, 錯們 = [], []
        進度 = st.progress(0.0, "AI 讀報告中…")
        for i, f in enumerate(檔們):
            try:
                新們 += engine.AI讀券商報告(f.getvalue(), f.name, 引擎, 金鑰, 模型)
            except Exception as e:
                錯們.append(f"{f.name}：{e}")
            進度.progress((i + 1) / len(檔們), f"已讀 {i + 1}/{len(檔們)}")
        st.session_state["券商預覽"] = 新們
        for e in 錯們:
            st.warning(e)
    預覽 = st.session_state.get("券商預覽")
    if 預覽:
        st.markdown(f"**讀到 {len(預覽)} 筆**，確認數字沒問題再存檔：")
        表格(engine.券商報告表(預覽).drop(columns=["前次目標價"]), hide_index=True, width="stretch")
        a, b = st.columns(2)
        if a.button("💾 存檔", key="存券商", type="primary"):
            舊 = engine.讀取券商報告(_設定(), 嚴格=True)
            全 = engine.合併券商報告(舊, 預覽)
            永久 = engine.儲存券商報告(_設定(), 全)
            st.session_state.pop("券商預覽", None)
            st.session_state["_券商版本"] = st.session_state.get("_券商版本", 0) + 1
            st.success(f"已存 {len(預覽)} 筆" + ("（GitHub 永久保存）" if 永久 else "（暫存在網站上）"))
        if b.button("✖ 不要存", key="棄券商"):
            st.session_state.pop("券商預覽", None)
            st.rerun()
    st.caption("網站只保存評等、目標價、EPS 等數字和 AI 用自己的話寫的摘要，不保存報告原文（報告有版權）。")


def 券商報告總覽():
    報告們 = 券商報告清單(st.session_state.get("_券商版本", 0))
    段落("BROKER // 券商報告收件匣")
    with st.expander("📥 上傳新報告", expanded=not 報告們):
        券商報告上傳區()
    if not 報告們:
        st.caption("還沒有報告。上傳後這裡會整理目標價與 EPS 的上修／下修、到期驗收和各券商命中率。")
        return
    表 = engine.券商報告表(報告們)
    上 = engine.上修名單(報告們)
    卡片格([卡片("報告筆數", f"{len(表)}", f"{表['代號'].nunique()} 檔、{表['券商'].nunique()} 家券商"),
           卡片("近 30 天上修", f"{len(上)}", "檔（EPS 或目標價）", 紅),
           卡片("看多比例", f"{(表['看法'] == '看多').mean() * 100:.0f}%", f"只計已收件的 {len(表)} 筆報告、非全市場；券商多半偏多，要打折看", 灰)])
    段落("REVISION // 近 30 天被上修的股票")
    if 上:
        今上 = 今日[今日["代號"].isin(上)][["代號", "名稱", "收盤", "漲跌幅", "20日漲幅", "本益比"]]
        if len(今上):
            今上 = 加總分欄(今上)
            點選表(今上, 上色(今上), "上修表")
        st.caption("EPS 被上修通常比評等本身更有資訊（券商幾乎都給買進），可以搭配下面的驗收與自己的選股條件一起看。")
    else:
        st.caption("近 30 天沒有上修紀錄。")
    集 = engine.集體升降評(報告們)
    if 集:
        段落("CONSENSUS SHIFT // 近 3 天集體調整目標價（3 家以上同方向）")
        表格(pd.DataFrame(集, columns=["代號", "名稱", "方向", "家數", "券商"]), hide_index=True, width="stretch")
        st.caption("很多家券商同時改目標價，比任何單一份報告更能代表法人共識在轉向。")
    風 = engine.估值風向(報告們)
    if 風:
        段落("VALUATION // 估值風向（券商在升倍數還是降倍數）")
        卡片格([卡片("近 7 天降倍數", f"{風['降倍數']} 份", f"升倍數 {風['升倍數']} 份", 綠 if 風["降倍數"] > 風["升倍數"] else 紅),
               卡片("雙殺／雙擊", f"{風['雙殺']}／{風['雙擊']}", "獲利與倍數同時下修／同時上修", 灰),
               卡片("財報對答案", f"優 {風['優於預期']}／劣 {風['低於預期']}", "報告理由寫「優於／低於預期」的份數", 灰)])
        st.caption(風["文字"] + "。" + ("降倍數的股票：" + "、".join(風["降倍數名單"][:15]) if 風["降倍數名單"] else ""))
        週 = engine.估值風向週表(報告們)
        if len(週):
            with st.expander("📅 每週估值風向"):
                表格(週, hide_index=True, width="stretch", column_config={"降倍數占比%": st.column_config.NumberColumn(format="%.0f%%")})
                st.caption("只算有前次目標價的報告。降倍數＝券商把本益比（或淨值比）調低 3% 以上：獲利預估不變，目標價也會往下。"
                           "降倍數占比連續升高，代表法人對整個族群的估值在收縮（例如對 AI 投資的疑慮），比單一份報告更值得注意。")
    段落("HEAT // 近 7 天被寫最多的股票")
    熱 = engine.覆蓋熱度(報告們).head(20)
    if len(熱):
        表格(熱, hide_index=True, width="stretch", column_config={"目標價中位數": st.column_config.NumberColumn(format="%.1f")})
    拆 = engine.目標價拆解(報告們)
    if len(拆):
        with st.expander(f"🔍 目標價變動拆解（{len(拆)} 份，其中 {拆['倍數變動%'].notna().sum()} 份拆得出倍數）"):
            表格(拆, hide_index=True, width="stretch", column_config={"日期": st.column_config.DateColumn(format="YYYY-MM-DD")})
            st.caption("目標價＝倍數 × EPS。主要是倍數變的上修，代表券商在追估值，不是獲利變好。"
                       "雙擊＝獲利與倍數同時上修；雙殺＝同時下修；「獲利上修但降倍數」常見於類股估值被下修時（公司本身沒變差）；"
                       "「獲利下修但倍數拉高」要小心，券商可能是用更高的倍數撐住目標價。用營收比、淨值比評價的不能拿 EPS 反推倍數。")
    砍 = engine.目標價大砍(拆)
    if len(砍):
        段落("BIG CUT // 目標價大砍 30% 以上")
        表格(砍, hide_index=True, width="stretch", column_config={"日期": st.column_config.DateColumn(format="YYYY-MM-DD")})
        st.caption("目標價比前次下修 30% 以上。多半是券商把本益比砍低（成長放緩的估值調整），不一定是獲利變差；看「原因」欄，再回頭看個股頁的獲利預估有沒有跟著下修。")
    try:
        降表, 降摘 = engine.降評利空測試(報告們, 指標)
    except Exception:
        降表, 降摘 = pd.DataFrame(), pd.DataFrame()
    if len(降表):
        段落("BAD NEWS TEST // 降評當天「利空不跌」的股票")
        表格(降摘, hide_index=True, width="stretch")
        with st.expander(f"降評事件明細（{len(降表)} 筆，近一年資料）"):
            表格(降表, hide_index=True, width="stretch", column_config={
                "日期": st.column_config.DateColumn(format="YYYY-MM-DD"), "交易日": st.column_config.DateColumn(format="YYYY-MM-DD")})
        st.caption("目標價比前次下修 5% 以上的報告當天：開低走高或收盤不低於昨收算「過關」（利空測試過關），收盤比昨收低算「沒過」。"
                   "常見說法是利空出來股價不破低，代表壞消息已反映；這裡看之後 5、20 日是否真的比較好。"
                   "報告多集中在最近幾週，20 日後樣本還很少，且正逢 11 月初大跌，只能當參考。")
    段落("LIST // 全部報告")
    表 = engine.加潛在空間(表, dict(zip(今日["代號"].astype(str), 今日["收盤"])))
    表格(表.drop(columns=["報告收盤價"]), hide_index=True, width="stretch",
                 column_config={"日期": st.column_config.DateColumn(format="YYYY-MM-DD"),
                                "潛在空間%": st.column_config.NumberColumn(format="%+.1f%%")})
    st.caption("潛在空間＝目標價 ÷ 今天收盤 − 1，每天跟著收盤價更新；負數代表股價已經超過目標價。")
    段落("SCORE // 券商目標價驗收")
    價們 = {c: 個股價格(c) for c in 表["代號"].unique() if str(c).isdigit()}
    命 = engine.券商命中率(報告們, {k: v for k, v in 價們.items() if v is not None})
    if 命.empty:
        st.caption("還沒有可以驗收的報告。")
    else:
        表格(命, width="stretch")
        st.caption("達標率＝已達標 ÷（已達標＋到期未達標）；看多後平均＝這家給看多之後的平均報酬。"
                   "達標＝報告後 6 個月內股價碰到目標價；平均報酬＝報告日收盤到現在（最多 6 個月）。"
                   "多數報告定義「買進」是 6 個月報酬 15～30%，時間還不到 6 個月的算進行中。")


網紅指令 = ("請用繁體中文完整整理這支影片，不要只寫摘要，也不要加入你自己的看法：（貼上影片連結）\n"
          "格式：一、頻道、日期、長度。二、逐段內容（時間點、講什麼、理由），保留所有數字。"
          "三、提到的股票（每檔一行：代號 名稱：看多或看空。理由：…，有價位要寫）。四、所有「如果…就…」的判斷條件（有提到股票名稱、均線天數或價位的要原樣寫出來，例如「台積電站回 20 週均線就買回」）。"
          "五、引用的資料來源。六、畫面上的圖表與字卡。七、影片本身前後矛盾或沒說清楚的地方"
          "（不要用你自己的知識判斷股價、EPS 等數字對不對，你的資料可能不是最新的）。"
          "八、字彙檢核（最後一段，寫完前面七段再檢查）：把你不確定或可能聽錯寫錯的字彙逐項列出，包含股票名稱與代號對不對得上、"
          "同音錯字（例：台績電→台積電）、專有名詞與英文縮寫、數字單位（億／萬／兆、%、倍、元）與位數是否可疑；"
          "格式「原寫法→建議寫法（理由）」，確定沒問題的不用列，完全沒有就寫「無」。前面七段裡明顯的同音錯字請直接改正，但不要自己改動數字。")


def 網紅說法上傳區():
    if not 可編輯():
        st.caption("新增影片要先在 01 市場總覽的庫存區輸入密碼解鎖。")
        return
    with st.popover("📋 給 Gemini 的整理指令（複製用）"):
        st.code(網紅指令, language=None, wrap_lines=True)
    文 = st.text_area("把 Gemini 整理好的文字整段貼上（一次可以貼好幾支）", height=180, key="網紅貼上")
    if 文 and st.button("🔍 解析", key="網紅解析", type="primary"):
        名表 = dict(zip(今日["名稱"], 今日["代號"]))
        片們 = [v for v in (engine.解析影片整理(p, 名表) for p in engine.拆開多支影片(文)) if v]
        st.session_state["網紅預覽"] = 片們
        if not 片們:
            st.warning("看不出格式，請確認有「三、提到的股票」這一段。")
    預覽 = st.session_state.get("網紅預覽")
    if 預覽:
        for v in 預覽:
            st.markdown(f"**{v['頻道']}**（{v['日期'] or '沒有日期'}）：{len(v['股票'])} 檔、{v['條件數']} 個條件"
                        + (f"，🚩 {len(v['紅旗'])}" if v["紅旗"] else ""))
            表格(pd.DataFrame(v["股票"])[["代號", "名稱", "看法", "理由"]], hide_index=True, width="stretch")
        a, b = st.columns(2)
        if a.button("💾 存檔", key="存網紅", type="primary"):
            全 = engine.合併網紅說法(engine.讀取網紅說法(_設定()), 預覽)
            永久 = engine.儲存網紅說法(_設定(), 全)
            st.session_state.pop("網紅預覽", None)
            st.session_state["_網紅版本"] = st.session_state.get("_網紅版本", 0) + 1
            st.success(f"已存 {len(預覽)} 支" + ("（GitHub 永久保存）" if 永久 else "（暫存在網站上）"))
        if b.button("✖ 不要存", key="棄網紅"):
            st.session_state.pop("網紅預覽", None)
            st.rerun()
    st.caption("不用 AI 額度：網站直接讀「三、提到的股票」和「四、如果…就…」兩段。只保存股票、看法和一句理由。")


def 網紅說法總覽():
    影片們 = 網紅說法清單(st.session_state.get("_網紅版本", 0))
    段落("INFLUENCER // 網紅說法收件匣")
    with st.expander("📥 新增影片", expanded=not 影片們):
        網紅說法上傳區()
    if not 影片們:
        st.caption("還沒有影片。存進來後，這裡會整理每位分析師的看法、紅旗，並在 20 個交易日後對答案。")
        return
    排除 = [v for v in 影片們 if engine.是AI工具影片(v)]
    影片們 = [v for v in 影片們 if not engine.是AI工具影片(v)]
    if 排除:
        st.caption(f"已排除 {len(排除)} 支在講 AI 工具用法的影片（不是在講股票）：" + "、".join(str(v.get("標題") or v["頻道"])[:20] for v in 排除[:5]))
    代們 = {str(x["代號"]) for v in 影片們 for x in v.get("股票", []) if str(x.get("代號", "")).isdigit()}
    價們 = {c: 個股價格(c) for c in 代們}
    網紅熱度區(影片們)
    網紅條件區(影片們, 價們)
    with 區塊防護("網紅:條件追蹤"):
        網紅條件追蹤區(影片們, 價們)
    with 區塊防護("網紅:EPS 偏離"):
        網紅EPS偏離區(影片們)
    漲跌停查核區(影片們)
    代號名稱區(影片們)
    價位量級區(影片們)
    網紅價位區(影片們)
    明細, 彙 = engine.網紅對答案(影片們, {k: v for k, v in 價們.items() if v is not None}, 指數K線("TAIEX", _版本))
    段落("SCORE // 誰說得準（20 個交易日後，扣掉大盤漲跌）")
    if 彙.empty:
        st.caption("還沒有可以對答案的資料。")
    else:
        表格(彙, width="stretch", column_config={"平均超額%": st.column_config.NumberColumn(format="%+.1f")})
        st.caption("超額報酬＝個股報酬減同期加權報酬。看多且贏大盤、看空且輸大盤算說對；不到 20 天的算「暫時」，不計入命中率。"
                   "中立的不算。樣本少的時候命中率只是參考。")
    混 = engine.摘要混稿偵測(影片們)
    if 混:
        段落("DUPLICATE // 摘要可能重複或混稿")
        表格(pd.DataFrame(混), hide_index=True, width="stretch",
             column_config={"理由相似度": st.column_config.NumberColumn(format="percent")})
        st.caption("前後 1 天內兩個不同頻道點名 3 檔以上相同股票、理由句子又很像（兩字一組重疊 55% 以上），"
                   "可能是同一支影片整理兩次，或 Gemini 把兩支影片混在一起。這種在「被多個頻道點名」裡等於只算一次，要回去看原影片確認。")
    指表, 指衝 = engine.指數說法查核(影片們)
    if len(指表) and ((指表["判定"] == "不符").any() or len(指衝)):
        段落("NUMBERS // 指數收盤數字對不對")
        表格(指表[指表["判定"] == "不符"], hide_index=True, width="stretch")
        if len(指衝):
            表格(指衝, hide_index=True, width="stretch")
        st.caption("摘要裡寫的指數收盤價對 data 查核，差距超過 0.3% 標不符；同一天不同頻道說法不一致也列出來。以網站資料為準，"
                   "常見原因是語音辨識把數字聽錯，或摘要混到別支影片。")
    段落("FLAGS // 紅旗：哪些說法要打折")
    for v in 影片們:
        旗 = v.get("紅旗") or []
        st.markdown(f"{'🚩' * min(len(旗), 3) or '✅'} **{v['頻道']}**（{v.get('日期') or '—'}）：{len(v.get('股票', []))} 檔、"
                    f"{v.get('條件數', 0)} 個「如果…就…」條件" + (f"。{'；'.join(旗)}" if 旗 else "。沒有明顯紅旗"))
    if not 明細.empty:
        段落("LIST // 每一則看法")
        表格(明細.sort_values("日期", ascending=False), hide_index=True, width="stretch",
                     column_config={"日期": st.column_config.DateColumn(format="YYYY-MM-DD"),
                                    "報酬%": st.column_config.NumberColumn(format="%+.1f"),
                                    "超額%": st.column_config.NumberColumn(format="%+.1f")})
    st.caption("紅旗是規則自動標的：用績效建立可信度、保證獲利用語、業配、沒有條件、幾乎全部看多、點名太多檔、沒有價位。"
               "有紅旗不代表說錯，只是要多查證。")


def 網紅熱度區(影片們):
    熱 = engine.網紅共識熱度(影片們, 天數=14)
    段落("HEAT // 近 14 天被多個頻道點名")
    if 熱.empty:
        st.caption("近 14 天沒有被 2 個以上頻道點名的股票。")
        return
    熱 = 熱.head(15)
    表格(熱, hide_index=True, width="stretch")
    st.caption("同一檔被很多頻道一起講，常是題材最熱的時候；全部看多時要小心是不是已經漲一段。看多／看空是各有幾個頻道。")


def 網紅條件區(影片們, 價們):
    清單 = engine.網紅條件清單(影片們, 天數=30, 名表=dict(zip(今日["名稱"], 今日["代號"])))
    段落("CHECK // 「如果…就…」條件現在成立了嗎（近 30 天影片）")
    if not 清單:
        st.caption("近 30 天的影片沒有條件。")
        return
    匯 = 讀檔("讀取匯率", _版本)
    外 = None
    if 有籌碼:
        近 = 指標[指標["date"] >= 最新日 - pd.Timedelta(days=20)]
        外 = (近["外資買超"] * 1000 * 近["收盤"]).groupby(近["date"]).sum() / 1e8
    K加 = 指數K線("TAIEX", _版本)
    列們 = []
    for r in 清單:
        K = None
        if r["代號"] == "TAIEX":
            K = K加
        elif r["代號"]:
            p = 價們.get(r["代號"]) if r["代號"] in 價們 else 個股價格(r["代號"])
            K = p.rename(columns={"收盤": "close"}) if p is not None else None
        狀, 說 = engine.檢查條件(r["條件"], r["標的"] or "", K, 匯, 外)
        if 狀:
            列們.append({"影片日": r["日期"], "頻道": r["頻道"], "條件": r["條件"],
                       "現在": "✅ 成立" if 狀 == "成立" else "⏳ 還沒", "依據": 說})
    if not 列們:
        st.caption(f"{len(清單)} 個條件裡，沒有網站看得懂的（只會判斷均線、價位、KD 交叉、台幣、外資）。")
        return
    表格(pd.DataFrame(列們), hide_index=True, width="stretch",
         column_config={"影片日": st.column_config.DateColumn(format="MM/DD")})
    st.caption(f"{len(清單)} 個條件裡有 {len(列們)} 個網站能自動判斷，只看條件的前半段（例如「站回 20 週線」）現在是不是真的。"
               "條件成立不代表後半段（就會漲）一定發生。")


def 網紅條件追蹤區(影片們, 價們):
    """影片說「如果站上／守住／跌破 N」，影片日之後真的發生了嗎（只看條件前半段的價位與均線，之後每天自動更新）。"""
    名表 = dict(zip(今日["名稱"], 今日["代號"]))
    清單 = engine.網紅條件清單(影片們, 天數=45, 名表=名表)
    K加 = 指數K線("TAIEX", _版本)

    def 取K(代):
        if 代 == "TAIEX":
            return K加
        p = 價們.get(代) if 代 in 價們 else 個股價格(代)
        return p[["date", "收盤"]].rename(columns={"收盤": "close"}) if p is not None else None
    表 = synthesis_tools.條件追蹤表(清單, 取K)
    段落("TRACK // 說法自動對答案：影片說的條件，之後發生了嗎（近 45 天影片）")
    if 表.empty:
        st.caption("近 45 天的條件裡，沒有網站看得懂的價位或均線條件。")
        return
    圖示 = {"已發生": "✅ 已發生", "守住中": "🟢 守住中", "失守": "❌ 失守", "尚未發生": "⏳ 尚未發生", "逾期未發生": "⌛ 逾期沒發生"}
    彙 = synthesis_tools.條件追蹤彙總(表)
    成 = int(彙["成真"].sum())
    落 = int(彙["落空"].sum())
    卡片格([卡片("看得懂的條件", f"{len(表)}", "站上／守住／跌破 價位或均線", 綠), 卡片("成真", f"{成}", "站上已發生＋守住中", 綠),
          卡片("落空", f"{落}", "守不住＋逾期沒站上", 綠), 卡片("還在等", f"{len(表) - 成 - 落}", "含跌破類與未到期", 綠)])
    只 = st.segmented_control("看哪些", ["全部", "成真", "落空", "還在等"], default="全部", key="條件追蹤篩") or "全部"
    顯 = 表.copy()
    成真 = ((顯["類型"] == "站上") & (顯["狀態"] == "已發生")) | ((顯["類型"] == "守住") & (顯["狀態"] == "守住中"))
    落空 = ((顯["類型"] == "站上") & (顯["狀態"] == "逾期未發生")) | ((顯["類型"] == "守住") & (顯["狀態"] == "失守"))
    顯 = 顯[成真] if 只 == "成真" else 顯[落空] if 只 == "落空" else 顯[~成真 & ~落空] if 只 == "還在等" else 顯
    表格(顯.assign(狀態=顯["狀態"].map(圖示)).drop(columns=["類型"]).sort_values("影片日", ascending=False), hide_index=True, width="stretch",
         column_config={"影片日": st.column_config.DateColumn(format="MM/DD"), "條件": st.column_config.TextColumn(width="large"),
                        "依據": st.column_config.TextColumn(width="large")}, height=min(38 + 35 * len(顯), 460))
    with st.expander("各頻道成績（站上／守住類）"):
        表格(彙.reset_index(), hide_index=True, width="stretch", column_config={"成真率%": st.column_config.NumberColumn(format="%.0f")})
    st.caption("只判斷條件的前半段（例如「守住月線」「站上 42,000」），用影片日「之後」的收盤檢查，不含影片當天；後半段（就會漲）不判斷。"
               "站上類：之後有收盤站上算成真，超過 30 天都沒站上算落空；守住類：之後收盤都沒跌破算守住中，跌破算失守；"
               "跌破類只記錄有沒有發生，不算對錯。「沒有…」的否定句與只講「個股」的泛稱句不判斷。週線以 5 日、月線 20 日、季線 60 日計。"
               "守住中還沒到期，之後仍可能失守。")


def 網紅EPS偏離區(影片們):
    """影片理由裡說的預估 EPS，對照網站的預估共識（A、B、Yahoo 三源中位數）。"""
    預估, 資料日 = engine.讀取預估EPS()
    if 預估 is None:
        return
    t = synthesis_tools.EPS偏離(影片們, 預估, 天數=45, 名稱表=dict(zip(今日["代號"], 今日["名稱"])))
    段落(f"EPS // 影片說的預估 EPS 對共識（共識資料日 {資料日:%m/%d}，近 45 天影片）")
    if t.empty:
        st.caption("近 45 天影片裡，沒有抓到「全年／明年 EPS 估 N 元」這類說法，或這些股票沒有共識資料。")
        return
    計 = t["判讀"].value_counts()
    卡片格([卡片(k, f"{int(計.get(k, 0))}", "則", 綠) for k in ("接近共識", "偏樂觀", "偏悲觀", "差距極大")])
    只 = st.segmented_control("看哪些", ["全部", "偏樂觀", "偏悲觀", "差距極大"], default="全部", key="EPS偏離篩") or "全部"
    顯 = t if 只 == "全部" else t[t["判讀"] == 只]
    表格(顯.drop(columns=["來源數"]).sort_values("影片日", ascending=False), hide_index=True, width="stretch",
         column_config={"影片日": st.column_config.DateColumn(format="MM/DD"), "年度": st.column_config.NumberColumn(format="%d"),
                        "共識EPS": st.column_config.NumberColumn(format="%.2f"), "偏離%": st.column_config.NumberColumn(format="%+.0f"),
                        "共識分歧%": st.column_config.NumberColumn(format="%.0f", help="A、B、Yahoo 三個來源最高減最低，占共識的比例；超過 30% 表示共識本身不可靠"),
                        "原文": st.column_config.TextColumn(width="large")}, height=min(38 + 35 * len(顯), 460))
    站 = t[t["判讀"].isin(["偏樂觀", "偏悲觀", "差距極大"])]
    st.caption("偏離＝（影片說的 − 共識）÷｜共識｜，超過 ±15% 標偏樂觀／偏悲觀；說的是區間（37～40）而共識落在區間內算接近。"
               "超過 ±60% 標「差距極大」，多半是口徑不同（單季、累計、稅前）或字幕位數聽錯，先回原影片確認，不要直接當成樂觀或悲觀。"
               "只收有講年度（全年、今年、明年、2027）的預估，前三季、單季、假設句（若 EPS 達…）不收；"
               "共識是網站匯入的法人預估與 Yahoo 分析師的中位數，不等於真實 EPS。"
               + (f"近 45 天共 {len(t)} 則，{len(站)} 則不在共識附近。" if len(t) else ""))


def 漲跌停查核區(影片們):
    起 = 最新日 - pd.Timedelta(days=45)
    日表 = 指標[指標["date"] >= 起][["date", "代號", "日報酬"]].copy()
    日表["名稱"] = 日表["代號"].map(市場名稱).fillna("")
    t = engine.漲跌停查核(影片們, 日表, 天數=30)
    if t.empty:
        return
    段落("LIMIT // 網紅說「漲停／跌停」，真的有嗎（近 30 天影片）")
    t = t.sort_values("影片日", ascending=False)
    表格(t, hide_index=True, width="stretch",
         column_config={"影片日": st.column_config.DateColumn(format="MM/DD"),
                        "交易日": st.column_config.DateColumn(format="MM/DD"),
                        "實際漲跌%": st.column_config.NumberColumn(format="%+.2f")})
    錯 = int((t["結果"] == "❌ 不符").sum())
    st.caption(f"{len(t)} 則漲跌停說法有 {錯} 則對不上。對不上時，從當天真的漲停（跌停）的股票裡找名字念起來最像的，列在「可能是」；"
               "例如汪海華 11/02 說「萬泰科漲停」，字幕其實是「忘久」，當天漲停的是旺玖（6233）。漲跌幅 9.5% 以上算漲停。")


def 代號名稱區(影片們):
    t = engine.代號名稱核對(影片們, 市場名稱, 天數=14)
    if t.empty:
        return
    段落("NAMES // 說法裡的代號和名稱對不上（近 14 天）")
    表格(t.sort_values("影片日", ascending=False), hide_index=True, width="stretch",
         column_config={"影片日": st.column_config.DateColumn(format="MM/DD")})
    st.caption("摘要整理時常把同音股名配到別檔代號（例如光罩 2338 寫成旺玖 6233）。對不上時，這則說法對答案可能對到別檔股票，"
               "請對照影片原話；「名稱可能是」是用名稱完全一樣或念起來最像找的。")


def 價位量級區(影片們):
    t = engine.價位量級提示(影片們, dict(zip(今日["代號"], 今日["收盤"])), 天數=14)
    if t.empty:
        return
    段落("DIGITS // 影片說的價位跟現價差約 10 倍（近 14 天）")
    表格(t.sort_values("影片日", ascending=False), hide_index=True, width="stretch",
         column_config={"影片日": st.column_config.DateColumn(format="MM/DD"), "現價": st.column_config.NumberColumn(format="%.1f")})
    st.caption("影片說的「…元」比現價低（或高）約 10 倍，常是字幕或口誤漏了一位數（例如景碩 11/12 收 667 元，字幕寫成 66 元）。"
               "只是提醒，請對照影片原話；真的是低價股的正常說法也會被列出來。")


def 網紅價位區(影片們):
    價 = engine.網紅價位(影片們, dict(zip(今日["代號"], 今日["收盤"])), 天數=60)
    if 價.empty:
        return
    段落("PLAN // 評論者給的價位（近 60 天）")
    表格(價.sort_values("日期", ascending=False), hide_index=True, width="stretch",
         column_config={"日期": st.column_config.DateColumn(format="MM/DD"),
                        "距離%": st.column_config.NumberColumn(format="%+.1f")})
    st.caption("從理由裡挑出「支撐、停損、目標價 … 元」。距離%＝價位比現價高或低多少。")


def 三步篩選區():
    """綜合評估 11/22：給最多投資人的篩選順序——先用分數篩，再用烏賊條件找買點。"""
    段落("FUNNEL // 三步篩選：先看分數、再看趨勢、最後找買點")
    try:
        分, d, 大 = 評分資料(_版本)
        表, 數 = engine.三步篩選(分, d, 今日)
    except Exception as e:
        st.caption(f"三步篩選暫時算不出來（{type(e).__name__}）")
        return
    卡片格([卡片("① 可交易的股票", f"{數['全部']:,}", "5 日均量 ≥ 500 張、不含 ETF"),
           卡片(f"② 總分 ≥ {engine.三步篩選門檻}", f"{數['第二步']}", "基本面為主的評分", 紅),
           卡片("③ 站上 20 日線", f"{數['第三步']}", "趨勢沒有壞掉", 青)])
    if len(表):
        欄 = [c for c in ["名稱", "總分", "較昨日", "技術", "籌碼", "基本", "收盤", "漲跌幅", "產業", "烏賊買點"] if c in 表.columns]
        t = 表.reset_index(names="代號")[["代號"] + 欄].head(30)
        點選表(t, 上色(t), "三步篩選表", column_config={"烏賊買點": st.column_config.TextColumn(width="medium")})
    else:
        st.info("今天沒有同時符合三步的股票（大跌時常見：高分股多半跌破 20 日線），可以等站回 20 日線再看。")
    if 大.get("盤勢") == "崩跌":
        st.warning("⚠️ 現在是崩跌盤勢：回測崩跌期（7 期）高分股之後 20 日反而常輸大盤（反彈多由跌深的投機股領漲），"
                   "這份名單請當「體質好的口袋名單」，分批、等站回 20 日線再進場。")
    with st.expander("📊 為什麼這樣排？（2022-11 起 189 期回測，之後 20 日扣掉全部股票平均）"):
        表格(pd.DataFrame([
            ["總分前 20 名", 20, "+2.14%", "67%", "−6.0%"],
            [f"總分 ≥ 75＋站上 20 日線（本表）", 26, "+1.91%", "66%", "−6.3%"],
            ["總分 ≥ 80", 6, "+1.99%", "54%", "−5.8%"],
            ["烏賊多方任一（單獨用）", 126, "−0.22%", "41%", "−6.4%"],
            ["烏賊名單裡總分 ≥ 70", 10, "+1.32%", "54%", "−7.0%"],
            ["烏賊名單裡總分 < 50", 49, "−1.21%", "32%", "−6.1%"],
            ["烏賊（二）量增、近月未漲", 92, "−0.51%", "34%", "−5.2%"],
        ], columns=["篩法", "每期平均檔數", "20 日超額", "贏的期數", "20 日內平均最大回檔"]), hide_index=True, width="stretch")
        st.caption("結論：烏賊條件單獨用沒有優勢，名單太多、雜訊大；但先用分數篩過，再拿烏賊條件找「哪一天買」就有用。"
                   "烏賊名單裡總分低於 50 的股票之後明顯落後，可以直接略過。分盤勢：強多頭、空頭時高分股最有效（+3%），"
                   "一般多頭約 +1%，崩跌期樣本少且偏弱。只是統計，不是買賣建議；沒扣交易成本。")


@st.cache_data(ttl=6 * 3600, show_spinner="計算各策略過去的表現（第一次約 10 秒）…")
def 策略排行資料(版本鍵):
    return engine.策略排行(指標, 基本面=基本面資料(版本鍵), 大盤K線=engine.讀取指數K線("TAIEX"))


def 策略成績():
    """策略排行 → 每個策略的 有用程度、20日超額%、20日贏過大盤次數%（N9 策略頁籤附成績單）。"""
    try:
        總, _ = 策略排行資料(_版本)
    except Exception:
        return None
    if 總 is None or 總.empty:
        return None
    return 總[["策略", "多空", "有用程度", "20日超額%", "20日贏過大盤次數%"]]


def 策略成績文字(名):
    績 = 策略成績()
    if 績 is None:
        return ""
    列 = 績[績["策略"] == 名]
    if not len(列):
        return ""
    x = 列.iloc[0]
    return f"過去一年有用程度 {x['有用程度']:+.2f}%（{'✅ 有用' if x['有用程度'] > 0.3 else ('❌ 沒用' if x['有用程度'] < -0.3 else '➖ 普通')}）"


def 策略排行區():
    st.caption("把站上所有內建選股策略，用同一套方法比：過去一年每 5 個交易日，看那天選出來的股票，"
               "之後 5 日、20 日平均漲多少，再跟同期「全部股票平均」比。多方策略要贏大盤才算有用，空方策略要輸大盤才算有用。")
    總, 明 = 策略排行資料(_版本)
    if 總.empty:
        st.info("資料不足，算不出來。")
        return
    最好, 最差 = 總.iloc[0], 總.iloc[-1]
    卡片格([
        卡片("最有用", 最好["策略"].replace("烏賊", ""), f"20 日{'贏' if 最好['多空'] == '多' else '輸'}大盤 {abs(最好['20日超額%']):.1f} 個百分點", 紅),
        卡片("最沒用", 最差["策略"].replace("烏賊", ""), f"有用程度 {最差['有用程度']:+.1f}", 綠),
        卡片("比較期間", f"{明['日期'].min():%Y/%m}～{明['日期'].max():%Y/%m}", f"取樣 {明['日期'].nunique()} 天"),
    ])
    顯 = 總.rename(columns={"20日方向對%": "20日方向對的比例%"})
    欄 = ["策略", "多空", "有用程度", "20日超額%", "20日贏過大盤次數%", "20日方向對的比例%", "20日平均報酬%",
         "20日內最高漲幅%", "20日內最大回檔%", "曾漲20%機率%",
         "高分入選檔次", "高分曾漲20%機率%", "高分平均最高漲幅%", "5日超額%", "5日平均報酬%", "平均檔數", "出現次數"]
    表格(顯[欄].style.map(lambda v: f"color:{紅 if v == '多' else 綠}", subset=["多空"])
         .map(lambda v: f"color:{漲跌色(v)}", subset=["有用程度", "20日超額%", "5日超額%"])
         .format({c: "{:+.2f}" for c in ("有用程度", "20日超額%", "5日超額%", "20日平均報酬%", "5日平均報酬%", "20日內最高漲幅%", "20日內最大回檔%", "曾漲20%機率%", "高分曾漲20%機率%", "高分平均最高漲幅%")}
                 | {"曾漲20%機率%": "{:.1f}", "高分曾漲20%機率%": "{:.1f}", "高分入選檔次": "{:.0f}", "20日贏過大盤次數%": "{:.0f}", "20日方向對的比例%": "{:.0f}", "平均檔數": "{:.1f}"}),
         hide_index=True, width="stretch")
    圖 = go.Figure()
    for 名 in 總["策略"].head(4).tolist() + 總["策略"].tail(2).tolist():
        m = 明[明["策略"] == 名].sort_values("日期")
        方向 = 1 if m["多空"].iloc[0] == "多" else -1
        圖.add_trace(go.Scatter(x=m["日期"], y=(m["20日超額"] * 方向).cumsum(), name=名.replace("烏賊", ""), mode="lines"))
    圖.update_layout(title="累積有用程度（每次選股之後 20 日的超額，越往上越有用）", hovermode="x unified",
                     legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(圖表外觀(圖, 360), width="stretch")
    st.caption("曾漲 20% 機率＝入選的每一檔股票，之後 20 日內收盤價曾比入選日高 20% 以上的比例；「高分」＝入選當天總分 ≥ 80 的那些（財報部分用最新資料，歷史分數略有偏誤，次數少時僅供參考）。"
               "20 日內最高漲幅／最大回檔＝選股後 20 個交易日內，收盤價相對選股日的最高點與最低點（每檔取平均）；多半沒辦法剛好賣在最高點。"
               "有用程度＝多方看「20 日超額」，空方看它的相反數。贏過大盤次數%＝每次選股後，有幾成次數方向對又贏過大盤。"
               "注意：只有近一年資料，而且這一年大多是多頭，強勢股策略容易看起來特別好；「低價成長股」用到最新一期財報，"
               "會偷看未來，所以沒列入。這是歷史統計，不代表之後也會一樣。")


def 研究筆記區():
    段落("NOTES // 研究筆記")
    st.caption("自己的筆記、券商報告、網紅說法放在同一條時間軸，可以只看某一檔。有設密碼時，自己的筆記會加密後才存到 GitHub。")
    if not 可編輯():
        st.caption("要先到「02 / 我的股票」輸入密碼解鎖，才能看和寫自己的筆記。")
        筆記們 = []
    else:
        with st.expander("✏️ 寫一則筆記", expanded=not 研究筆記()):
            筆記輸入("總頁")
        筆記們 = 研究筆記()
    a, b = st.columns([2, 1])
    股 = a.selectbox("只看這檔", 股票選項, index=None, placeholder="全部股票", key="筆記篩選")
    來源們 = b.pills("來源", ["📝 我的筆記", "🏦 券商報告", "🎬 網紅說法"], selection_mode="multi",
                    default=["📝 我的筆記", "🏦 券商報告", "🎬 網紅說法"], key="筆記來源")
    t = engine.研究時間軸(筆記們, 券商報告清單(st.session_state.get("_券商版本", 0)),
                      網紅說法清單(st.session_state.get("_網紅版本", 0)), 股.split(" ")[0] if 股 else None)
    t = t[t["來源"].isin(來源們 or [])]
    if t.empty:
        st.caption("沒有符合的紀錄。")
    else:
        t["名稱"] = t["代號"].map(市場名稱).fillna("")
        t["日期"] = t["日期"].dt.strftime("%Y/%m/%d")
        表格(t[["日期", "來源", "名稱", "出處", "看法", "內容", "代號"]].style
             .map(lambda v: f"color:{紅}" if v in ("看多", "偏多", "買進") else (f"color:{綠}" if v in ("看空", "偏空", "賣出") else ""), subset=["看法"]),
             hide_index=True, width="stretch", height=min(35 * (len(t) + 1) + 3, 600),
             column_config={"內容": st.column_config.TextColumn(width="large")})
    if 筆記們:
        標籤 = [f"{x['日期']} {x.get('代號') or '（大盤）'} {市場名稱.get(x.get('代號'), '')}：{x['內容'][:30]}" for x in 筆記們]
        刪 = st.multiselect("要刪除的筆記", range(len(筆記們)), format_func=lambda i: 標籤[i], key="刪筆記")
        if 刪 and st.button(f"🗑️ 刪除 {len(刪)} 則", key="刪筆記鈕"):
            存研究筆記([x for i, x in enumerate(筆記們) if i not in set(刪)])
            st.rerun()


@st.cache_data(ttl=6 * 3600, show_spinner="計算長均線（年線、月 10MA、72 週線）…")
def 抄底名單(版本鍵, 距離上限):
    """三條件抄底：先用今天的融資、營收篩，剩下的才讀 1 年半歷史算長均線，省時間也省記憶體。"""
    營, _ = engine.月營收總表()
    年增 = 營["近3月年增"].dropna().to_dict() if len(營) and "近3月年增" in 營 else {}
    t = 今日[今日["代號"].str.fullmatch(r"\d{4}") & (今日["收盤"] > 0)]
    洗 = t["融資洗完"].astype(bool) if "融資洗完" in t.columns else pd.Series(False, index=t.index)
    減 = t["融資20日增減"] <= -10 if "融資20日增減" in t.columns else pd.Series(False, index=t.index)
    t = t[(洗 | 減) & t["代號"].map(lambda c: (年增.get(c) or 0) > 0)]
    if t.empty:
        return pd.DataFrame(), 0
    歷 = engine.讀取資料庫(代號=t["代號"].tolist(), 起日=最新日 - pd.Timedelta(days=560))
    if 歷 is None:
        return pd.DataFrame(), len(t)
    距 = engine.長均線距離(歷)
    del 歷
    return engine.抄底三條件(t, 距, 年增, 距離上限=距離上限), len(t)


def 抄底區():
    段落("DIP BUY // 三條件抄底：跌到長均線＋營收沒壞＋融資洗掉")
    st.caption("網路評論（2026-11-04）的選股法：① 技術面跌到長均線支撐（年線、月 10MA、72 週線任一條，上下幾 % 內）、"
               "② 基本面沒壞（近 3 個月營收年增 > 0）、③ 融資已經退場（🧹 融資洗完，或融資 20 日減少 10% 以上）。")
    距離上限 = st.segmented_control("離均線多近", [2.0, 3.0, 5.0], default=3.0, key="抄底距離",
                                format_func=lambda v: f"±{v:.0f}%") or 3.0
    表, 候選 = 抄底名單(_版本, 距離上限)
    if 表.empty:
        st.caption(f"今天沒有三個條件都符合的股票（融資＋營收先篩出 {候選} 檔，沒有一檔靠近長均線）。")
        return
    表 = 加總分欄(表)
    點選表(表, 上色(表).format({c: "{:+.1f}" for c in ("距年線%", "距月10MA%", "距72週線%", "近3月營收年增", "融資20日增減")}
                             | {"融資維持率": "{:.0f}", "本益比": "{:.1f}"}, na_rep="—"), "抄底表",
          height=min(35 * (len(表) + 1) + 3, 520))
    st.caption(f"融資＋營收先篩出 {候選} 檔，其中 {len(表)} 檔靠近長均線。距離用原始收盤價（沒有還原除權息），"
               "月 10MA＝最近 10 個月底收盤平均（含本月）、72 週線＝最近 72 個週收盤平均（含本週）。"
               "評論者的做法是等震盪中均線不破、再站回 5 週線才加碼；這張表只是觀察名單，"
               "網站回測過「融資洗完」單獨當策略並不好（見 01 跌深榜說明），不是買賣建議。")


@st.cache_data(ttl=6 * 3600, show_spinner="計算營收動能…")
def 營收動能資料(版本鍵):
    return engine.營收動能名單(今日)


def 營收動能區():
    段落("MOMENTUM // 短期營收動能優於長期、營收還在成長")
    st.caption("股魚（2026-11-13）的選股法：下跌是情緒跌、不是獲利跌時，優先選「短期營收動能優於長期、而且獲利持續增長」的公司。"
               "這裡只做營收部分：近 3 個月營收合計年增 > 近 12 個月年增 > 0，且近 3 個月營收（今年與去年同期）都在 3 億以上。"
               "預估 EPS 請對照「📐 預估 EPS」分頁。")
    t = 營收動能資料(_版本)
    if t is None or t.empty:
        st.caption("今天沒有符合的股票，或營收資料不足。")
        return
    st.caption(f"{t['月份'].iloc[0]} 營收，共 {len(t)} 檔（依「近 3 月年增 − 近 12 月年增」由大到小，最多列 80 檔）。")
    欄 = [c for c in ["代號", "名稱", "收盤", "近3月年增", "近12月年增", "動能差", "投信連買", "融資20日增減"] if c in t.columns]
    表格(t[欄], hide_index=True, width="stretch",
         column_config={c: st.column_config.NumberColumn(format="%+.1f") for c in ("近3月年增", "近12月年增", "動能差", "融資20日增減") if c in 欄})
    st.caption("營收年增是落後指標，這張表是觀察名單，不是買賣建議；年增很大的多半是基期低或單一大單。")


def 訂閱清單():
    if "條件訂閱" not in st.session_state:
        try:
            st.session_state["條件訂閱"] = engine.讀取設定檔(_設定(), "subscriptions.json") or {}
        except Exception:
            return {}
    return st.session_state["條件訂閱"]


def 存訂閱(訂閱):
    st.session_state["條件訂閱"] = 訂閱
    try:
        if engine.儲存設定檔(_設定(), "subscriptions.json", 訂閱, "更新選股訂閱"):
            st.toast("選股訂閱已儲存")
        else:
            st.toast("已暫存（網站重新啟動會消失；在 Secrets 設定 GITHUB_TOKEN 就能永久保存）")
    except Exception as e:
        st.error(f"選股訂閱存檔失敗：{e}")


def 條件訂閱區(條件, 範本, 結果):
    with st.expander(f"🔔 訂閱這組條件：每天收盤後 LINE 通知「新符合」「剛剔除」的股票（目前 {len(訂閱清單())} 組）"):
        if not 可編輯():
            st.caption("要先到「02 / 我的股票」輸入密碼解鎖才能訂閱。")
            return
        訂 = 訂閱清單()
        a, b = st.columns([3, 1])
        名 = a.text_input("幫這組條件取個名字", value=範本 if 範本 != "自訂條件" else "", placeholder="例如：高殖利率低本益比",
                         key="訂閱名稱", label_visibility="collapsed")
        if b.button("🔔 訂閱", key="訂閱鈕", disabled=not 名.strip()):
            存訂閱({**訂, 名.strip(): {"條件": 條件, "建立": f"{最新日:%Y-%m-%d}", "檔數": len(結果)}})
            st.rerun()
        if len(結果) > 50:
            st.caption(f"⚠️ 這組條件今天有 {len(結果)} 檔，太多的話每天變動會很多，LINE 只會列前 15 檔。")
        for n, v in list(訂.items()):
            a, b = st.columns([4, 1])
            a.markdown(f"**{n}**　{v.get('建立', '')} 建立，當時 {v.get('檔數', '—')} 檔")
            if b.button("取消", key=f"取消訂閱_{n}"):
                存訂閱({k: x for k, x in 訂.items() if k != n})
                st.rerun()
        st.caption("訂閱的條件存在 ai-reports 分支的 subscriptions.json。第一天只記錄名單、不通知；之後每天收盤摘要會附上變動。")


def 順勢做多區():
    """操盤手視角：只做多、只看強勢股。條件與回測都寫清楚，不承諾報酬。"""
    段落("MOMENTUM // 順勢做多選股：RS 強弱、均線多頭、VCP 帶量突破、法人連買")
    st.caption("白話：RS（相對強度）＝這檔近一年漲得比全市場多少 % 的股票還多，1～99 分，85 就是贏過 85% 的股票；數字越高代表走得比大多數股票強。")
    動 = 動能資料(_版本)
    if "產業" in 今日 and "產業" not in 動:
        動 = 動.join(今日.drop_duplicates("代號").set_index("代號")["產業"])
    實測 = momentum.讀取全市場回測()
    名們 = ["強勢突破", "VCP突破", "領頭羊", "RS強勢", "多頭排列", "法人連買"]
    卡片格([卡片(f"{名} {可信度(名, True)}", f"{int(動[名].sum())}", "檔", 紅 if 名 in ("強勢突破", "領頭羊") else 青) for 名 in 名們])
    st.caption("✅ 回測有效　➖ 沒有優勢　⚠️ 反向　❔ 還沒驗證（每月規則體檢）")
    a, b, c = st.columns([3, 1, 1])
    要 = a.multiselect("條件（全部都要符合）", 名們, default=["多頭排列", "RS強勢"], key="動能條件",
                      help="\n".join(f"{k}：{v}" for k, v in momentum.訊號說明.items()))
    RS下限 = b.number_input("RS 至少", 1, 99, 85, key="動能RS", help="RS 等級 1～99：近一年漲幅贏過全市場多少 % 的股票")
    額下限 = c.number_input("成交值至少（億）", 0.0, 100.0, 1.0, step=0.5, key="動能額", help="太冷門的股票買賣價差大，突破也容易是假的")
    結果 = 動[(動["RS"] >= RS下限) & (動["成交值億"].fillna(0) >= 額下限)]
    for k in 要:
        結果 = 結果[結果[k]]
    結果 = 結果.sort_values("RS", ascending=False).reset_index()
    結果["符合訊號"] = 結果.apply(lambda x: "、".join(k for k in 名們 if x[k]), axis=1)
    結果["距前高%"] = (結果["收盤"] / 結果["前高20"] - 1) * 100
    欄 = ["代號", "名稱", "產業", "收盤", "漲跌幅", "RS", "量倍數", "距前高%", "買點", "停損", "停損%", "目標1", "目標2",
         "外資連買", "投信連買", "符合訊號"]
    表 = 結果[[c for c in 欄 if c in 結果.columns]]
    st.caption(f"符合 {len(表)} 檔（資料日期 {最新日:%Y/%m/%d}），依 RS 由高到低。買點＝已突破就用收盤價，還沒突破就是前 20 日高點；"
               "停損＝買點 − 1.5 倍 ATR（已突破時取突破紅 K 低點，兩者取較近的）；目標 1／2＝風報比 1:2／1:3。點一下看個股的交易計畫卡。")
    if len(表):
        表 = 加總分欄(表)
        樣式 = 上色(表).format({"收盤": "{:,.2f}", "漲跌幅": "{:+.2f}", "RS": "{:.0f}", "量倍數": "{:.1f}", "距前高%": "{:+.1f}",
                               "買點": "{:,.2f}", "停損": "{:,.2f}", "停損%": "{:.1f}", "目標1": "{:,.2f}", "目標2": "{:,.2f}",
                               "外資連買": "{:.0f}", "投信連買": "{:.0f}"}, na_rep="—")
        點選表(表, 樣式, "動能表", height=min(35 * (len(表) + 1) + 3, 520))
    else:
        st.info("今天沒有股票同時符合這些條件，可以少勾一個條件或降低 RS。")

    段落("TRACK RECORD // 這些訊號過去準不準？（全市場 5 年回測）")
    回 = 訊號回測表(實測)
    if 回 is None:
        st.caption("回測結果還沒算（每天收盤後 GitHub Actions 會自動算，約每 25 天重算一次）。")
        return
    表格(回.style.format({"次數": "{:,.0f}", "5日勝率%": "{:.1f}", "5日平均%": "{:+.2f}", "20日勝率%": "{:.1f}",
                          "20日平均%": "{:+.2f}", "20日超額%": "{:+.2f}", "20日內平均最大回撤%": "{:.1f}"}, na_rep="—"),
         hide_index=True, width="stretch", column_config={"說明": st.column_config.TextColumn(width="large")})
    st.caption(f"期間 {實測['起']}～{實測['迄']}，只算 20 日均成交值 ≥ 0.5 億的上市櫃普通股，共 {實測['樣本']:,} 個「股票 × 交易日」樣本。"
               "勝率＝之後 N 個交易日還原股價上漲的比例；超額＝扣掉同一天所有股票平均報酬後多賺的部分；"
               "最大回撤＝之後 20 日內最低收盤相對進場價跌多少（平均值）。")
    計 = 實測.get("計畫模擬") or {}
    if 計:
        段落("PLAN TEST // 照交易計畫卡操作的結果（停損 1.5 ATR、目標 3R、最多抱 20 天）")
        計表 = pd.DataFrame([dict(訊號=k, **v) for k, v in 計.items() if v])
        表格(計表, hide_index=True, width="stretch")
        好 = max(計.items(), key=lambda kv: (kv[1] or {}).get("平均R", -9))
        st.markdown(
            f"**操盤手的誠實結論**：最好的「{好[0]}」平均每筆賺 {好[1]['平均R']:+.2f}R（約 {好[1]['平均報酬%']:+.1f}%／筆），"
            f"但只有 {好[1]['達標率%']:.0f}% 的單會碰到 3R 目標、{好[1]['停損率%']:.0f}% 會先停損。"
            "也就是說順勢突破是「小賠多次、少數大賺」的打法，勝率通常不到一半，靠嚴格停損與部位控制才有正期望值。"
            "月賺 20% 需要每筆都大賺且資金幾乎全壓，歷史數據不支持，請把它當成「找強勢股的篩子」而不是印鈔機。")
    with st.expander("🧑‍💼 操盤手評估：網站哪些指標太慢、這裡補了什麼"):
        st.markdown("""
- **偏落後（只當背景）**：KD、MACD 黃金交叉、本益比位階、月營收年增——多半在股價動了之後才確認。
- **這裡補的領先訊號**：
  - **RS 等級**：近 3 個月占 40%、其餘三季各 20% 的加權報酬，在全市場排百分位（1～99）。強勢股常常在大盤還沒止跌時就先創高。
  - **VCP 收斂突破**：突破前 10 日的平均真實波幅 < 前 50 日的 75%（波動壓縮），今天收盤站上前 20 日高點、量 ≥ 前 5 日均量 2 倍。
  - **領頭羊**：大盤距 60 日高點還有 3% 以上，這檔已經回到 60 日高點 2% 以內，且 RS ≥ 85。
  - **法人連買**：外資或投信連買 3 天以上，而且股價在多頭排列（避免接到法人倒貨前的最後一棒）。
- **還沒有的**：盤中即時突破提醒（需要盤中全市場報價）、大戶持股週變化（集保資料剛開始累積）。
""")


# ---------- 04 選股 ----------
# 只計算打開的分頁；第一個是順勢做多選股
@st.cache_data(ttl=43200, max_entries=2, show_spinner=False)
def 預估修正驗證資料(版本鍵, 快照們):
    """快照們只用來當快取鍵（上傳新快照就重算）。用記憶體裡的 300 天還原價，不另外讀資料庫。"""
    價 = 指標.pivot(index="date", columns="代號", values="還原價").sort_index()
    return engine.預估修正驗證(價)


def 預估上傳區():
    if not 可編輯():
        st.caption("上傳新的預估 EPS 要先在 01 市場總覽的庫存區輸入密碼解鎖。")
        return
    檔 = st.file_uploader("上傳全市場預估 EPS（CSV，跟 11/07 那份同格式：股號、A_2026E_EPS、B_2026E_EPS、Vera_2026E_EPS…）",
                         type=["csv"], key="預估上傳")
    if not 檔:
        return
    try:
        原始 = pd.read_csv(檔, dtype={"股號": str, "代號": str, "code": str}, encoding="utf-8-sig")
        t = engine.轉換預估檔(原始)
    except Exception as e:
        st.error(f"讀不懂這個檔：{e}")
        return
    import re as _re
    m = _re.search(r"(20\d{6})", 檔.name)
    預設 = pd.Timestamp(m.group(1)) if m else pd.Timestamp(最新日)
    日 = st.date_input("這份預估的資料日", value=預設.date(), key="預估資料日")
    st.caption(f"讀到 {len(t)} 檔，欄位：{'、'.join(c for c in t.columns if c != 'code')}")
    if st.button("💾 存成新的一份快照", key="存預估", type="primary"):
        try:
            永久 = engine.存預估檔(t, 日, _設定())
        except Exception as e:
            st.error(f"存檔失敗：{e}")
            return
        st.cache_data.clear()
        st.success(f"已存 {pd.Timestamp(日):%Y-%m-%d} 的預估（" + ("已寫入 GitHub，網站重新部署後全站生效）" if 永久 else "只存在網站上，重啟會消失）"))


def 預估EPS分頁():
    段落("FORECAST // 預估 EPS 快照：上修、下修追蹤")
    快照 = engine.預估檔們()
    卡片格([卡片("快照份數", f"{len(快照)}", "、".join(f"{d:%m/%d}" for d, _ in 快照[-4:]) or "—"),
           卡片("最新一份", f"{快照[-1][0]:%Y-%m-%d}" if 快照 else "—"),
           卡片("涵蓋檔數", f"{int(今日['預估EPS今年'].notna().sum()) if '預估EPS今年' in 今日 else 0}", "有 A 或 B 預估")])
    with st.expander("📥 上傳新的一份預估 EPS", expanded=not 快照):
        預估上傳區()
    st.caption("建議每週（或每月）上傳一份同樣格式的匯出檔。網站會跟上一份比，算出上修、下修，"
               "累積幾份之後自動驗證「預估上修的股票之後有沒有比較會漲」。")
    if "預估修正%" not in 今日.columns:
        st.info("目前只有一份預估快照，等下一份上傳後這裡就會列出上修、下修名單。")
    else:
        t = 今日[今日["預估修正%"].notna() & (今日["成交張數"] >= 200)]
        欄 = [c for c in ["代號", "名稱", "收盤", "漲跌幅", "前期預估EPS今年", "預估EPS今年", "預估修正%", "明年預估修正%",
                         "預估本益比", "明年預估本益比"] if c in t.columns]
        上, 下 = st.columns(2)
        with 上:
            st.markdown("**🔺 上修最多**")
            a = t[t["預估修正%"] > 0].nlargest(20, "預估修正%")
            a = 加總分欄(a[欄])
            點選表(a, 上色(a), "預估上修表", height=400)
        with 下:
            st.markdown("**🔻 下修最多**")
            b = t[t["預估修正%"] < 0].nsmallest(20, "預估修正%")
            b = 加總分欄(b[欄])
            點選表(b, 上色(b), "預估下修表", height=400)
        st.caption("修正%＝今年預估 EPS 共識跟上一份比（只用兩份都有的來源，避免多一個來源被當成修正）；上一份太小（< 0.3 元）的不算。只列成交 200 張以上。")
    財報進度區()
    段落("TEST // 預估上修的股票，之後有比較會漲嗎？")
    結果, 說明 = 預估修正驗證資料(_版本, tuple(str(d) for d, _ in 快照))
    st.markdown(說明)
    if 結果 is not None:
        表格(結果.style.format({"前期": "{:%Y-%m-%d}", "本期": "{:%Y-%m-%d}", "上修超額%": "{:+.2f}", "下修超額%": "{:+.2f}",
                               "上修減下修%": "{:+.2f}"}), hide_index=True, width="stretch")
    st.caption("每兩份相鄰快照：今年預估上修 ≥ 2% 與下修 ≤ −2% 的股票，下一份資料日後 20 個交易日的平均報酬減全體平均。"
               "期數少的時候結果不穩定，至少累積 6 期以上再當參考。")


def 財報進度區():
    """已公布財報的進度 vs 全年共識預估：優於／低於預期名單。"""
    if "財報判斷" not in 今日.columns or 今日["財報判斷"].isna().all():
        return
    段落("EARNINGS // 財報進度優於／低於預期")
    t = 今日[今日["財報判斷"].notna() & (今日["成交張數"] >= 200)]
    卡片格([卡片("優於預期", f"{int((t['財報判斷'] == '優於預期').sum())}", "進度超前過去同期 8 個百分點以上", 紅),
           卡片("符合預期", f"{int((t['財報判斷'] == '符合預期').sum())}"),
           卡片("低於預期", f"{int((t['財報判斷'] == '低於預期').sum())}", "進度落後過去同期 8 個百分點以上", 綠)])
    欄 = [c for c in ["代號", "名稱", "收盤", "漲跌幅", "累計至", "已公布累計EPS", "預估EPS今年", "達成率%", "歷史同期占比%",
                     "達成差%", "預估本益比"] if c in t.columns]
    上, 下 = st.columns(2)
    with 上:
        st.markdown("**🔺 進度超前最多**")
        a = 加總分欄(t[t["財報判斷"] == "優於預期"].nlargest(20, "達成差%")[欄])
        點選表(a, 上色(a), "財報超前表", height=400)
    with 下:
        st.markdown("**🔻 進度落後最多**")
        b = 加總分欄(t[t["財報判斷"] == "低於預期"].nsmallest(20, "達成差%")[欄])
        點選表(b, 上色(b), "財報落後表", height=400)
    st.caption("達成率%＝今年已公布累計 EPS ÷ 全年預估（A、B 中位數）；歷史同期占比%＝過去三年同一季累計 EPS 占全年的中位數；"
               "達成差%＝兩者相減。只算全年預估 ≥ 0.5 元、過去每年都賺 0.3 元以上、成交 200 張以上的股票。"
               "預估如果是財報公布後才更新的，就已經反映最新一季，判斷的是「後面幾季還要多努力」。這個指標還沒經過回測，不納入評分。")


@st.cache_data(ttl=3600, show_spinner=False)
def 關注清單資料(版本鍵):
    return engine.關注清單表(engine.讀取關注清單(), 今日, 指標[["代號", "date", "收盤"]])


@st.cache_data(ttl=3600, show_spinner=False)
def 領頭連動資料(版本鍵):
    return engine.領頭連動(engine.讀取領頭連動(), 指標[[c for c in ("代號", "date", "收盤", "還原價") if c in 指標.columns]])


def 關注清單分頁():
    """市場評論提到的股票清單（不記人名）：加入後表現、共識預估 EPS 成長與預估本益比；規格升級 vs 漲價題材對照；領頭股連動。"""
    明, 彙 = 關注清單資料(_版本)
    if 明.empty:
        st.info("還沒有關注清單（data/watchlists.csv）。")
        return
    段落("LISTS // 各清單彙總（從加入日收盤起算）")
    表格(彙, hide_index=True, width="stretch",
         column_config={c: st.column_config.NumberColumn(format="%+.1f") for c in ("加入後平均%", "超額平均%", "明年EPS成長中位數%", "距60日高平均%")})
    st.caption("超額＝加入後漲跌減同期加權。明年預估本益比(合計)＝清單裡有正預估 EPS 的股票，合計市值 ÷ 合計明年預估獲利。"
               "「規格升級」對照「漲價題材」：市場評論認為明年上半年漲價股的獲利會回落、規格升級股才有持續成長，"
               "這裡用共識預估 EPS 檢查兩組的成長與倍數，並記錄之後的實際表現。")
    清單們 = list(dict.fromkeys(明["清單"]))
    選 = st.segmented_control("清單", 清單們, default=清單們[0], key="關注清單選") or 清單們[0]
    表 = 明[明["清單"] == 選].drop(columns="清單")
    if not (表["標記"] != "").any():
        表 = 表.drop(columns="標記")
    表 = 加總分欄(表)
    點選表(表, 上色(表), "關注清單表",
          column_config={c: st.column_config.NumberColumn(format="%+.1f") for c in ("加入後%", "超額%", "距60日高%", "明年EPS成長%")})
    if "標記" in 表.columns:
        st.caption("標記：新＝設計或規格升級、增＝用量提升、大＝龍頭。")
    st.caption("清單只記錄市場評論提到的股票與日期，不是推薦；點一列可跳到個股查詢。")
    段落("LEADERS // 領頭股連動：領頭股站回月線，同組跟著反攻嗎？")
    狀, 測 = 領頭連動資料(_版本)
    if 狀.empty:
        st.caption("沒有連動組資料（data/leader_groups.csv）。")
        return
    表格(狀.merge(測, on="組", how="left"), hide_index=True, width="stretch",
         column_config={c: st.column_config.NumberColumn(format="%+.1f") for c in 狀.columns.union(測.columns) if str(c).endswith("%")}
         | {"說明": st.column_config.TextColumn(width="large")})
    st.caption("站回＝領頭股前 10 天都在月線（20 日均線）下、今天收盤站上。之後 20 日＝同組跟隨股平均漲跌，跟跟隨股一般日子比。"
               "只用網站常駐的近一年多資料，次數少，只是參考；領頭股今天站回月線時，收盤 LINE 會提醒。")


@st.cache_data(ttl=600, show_spinner=False)
def 黃金記錄(_權杖):
    try:
        return engine.讀取設定檔(_設定(), "golden_log.json") or {}
    except Exception:
        return {}


def 黃金組合區():
    try:
        表 = engine.黃金組合(今日, 評分資料(_版本)[0])
    except Exception as e:
        st.caption(f"黃金組合暫時算不出來：{type(e).__name__}")
        return
    段落("GOLDEN // 黃金組合：總分 ≥ 80 ＋ 強勢類策略")
    st.caption(f"白話：總分（站內 0～100 的綜合評分）夠高、又同時在強勢股榜單上的股票。資料日期 {最新日:%Y/%m/%d}｜來源：TWSE／TPEx 盤後資料＋站內評分｜"
               f"[計算方法與評分驗證](?p=07)｜樣本期間與樣本數：回測當時沒有存檔，下面 45%～60% 只是概略值，請當參考、不是保證。僅供研究，不構成投資建議。")
    if 表.empty:
        st.caption("今天沒有股票同時「總分 ≥ 80」且在強勢類策略（條件（一）短線活躍小型股、強勢股、三&五日強勢股、量大股）名單裡。")
    else:
        st.success(f"🏅 {len(表)} 檔：總分 ≥ 80 且同時在強勢類策略名單，回測 20 日內曾漲 ≥ 20% 約 45%～60%。停損／停利是依回測訂的參考價（停損 {engine.黃金停損}%，停利 +{engine.黃金停利[0]}%／+{engine.黃金停利[1]}%），不是建議。")
        點選表(表, 上色(表).format({"停損價": "{:,.2f}", "停利價1": "{:,.2f}", "停利價2": "{:,.2f}", "總分": "{:.1f}", "較昨日": "{:+.1f}"}, na_rep="—"),
              "黃金組合表", column_config={"符合策略": st.column_config.TextColumn(width="large")})
    st.caption("⚠️ " + engine.黃金風險提示)
    with st.expander("📒 黃金組合每日記錄：當時真的看到的名單，之後表現如何"):
        記錄 = 黃金記錄(str(_設定().get("GITHUB_TOKEN", ""))[:4])
        明細, 摘 = engine.黃金實際追蹤(記錄, 指標)
        if 明細.empty:
            st.caption("還沒有記錄。每天收盤後 LINE 推播時會把黃金組合存起來（從下一次推播開始），之後這裡會顯示每檔第一次入選後的表現。")
        else:
            卡片格([卡片("累計入選", f"{摘['檔數']}", "檔（每檔只算第一次）", 青),
                   卡片("已有後續", f"{摘['已有後續']}", "檔（入選日之後至少 1 個交易日）"),
                   卡片("平均報酬", "—" if pd.isna(摘["平均報酬%"]) else f"{摘['平均報酬%']:+.2f}%", "到最新收盤", 漲跌色(摘["平均報酬%"]) if pd.notna(摘["平均報酬%"]) else 灰),
                   卡片("勝率", "—" if pd.isna(摘["勝率%"]) else f"{摘['勝率%']:.0f}%", "目前報酬 > 0")])
            表格(明細.style.format({"入選日": "{:%m/%d}", "入選價": "{:,.2f}", "總分": "{:.1f}", "目前報酬%": "{:+.2f}", "最高漲幅%": "{:+.2f}", "最大回檔%": "{:+.2f}"}, na_rep="—")
                 .map(lambda v: f"color:{漲跌色(v)}" if isinstance(v, (int, float)) and pd.notna(v) else "", subset=["目前報酬%", "最高漲幅%", "最大回檔%"]),
                 hide_index=True, width="stretch")
            st.caption("沒有回補偏誤：記錄是當天推播時算出來的名單。報酬用還原價算到最新收盤，不含手續費與稅。")


with 區塊防護("黃金組合"):
    黃金組合區()
@st.cache_data(ttl=3600, show_spinner="篩選投信作帳股中…", max_entries=4)
def 投信作帳資料(版本鍵, 買超天數, 累計張數, 漲幅上限):
    表 = 指標[指標["date"] >= 指標["date"].max() - pd.Timedelta(days=60)][["date", "code", "名稱", "收盤", "trust"]]
    表 = 表.rename(columns={"名稱": "name", "收盤": "close"})
    營收 = pd.read_csv(engine.資料夾 / "fundamental" / "revenue.csv", dtype={"code": str})
    年增 = dict(zip(營收["code"], 營收["rev_yoy"]))
    return engine.投信作帳名單(表, engine.讀取股數(), 買超天數=買超天數, 累計張數=累計張數, 漲幅上限=漲幅上限, 營收年增=年增.get)


def 投信作帳區():
    段落("TRUST // 投信作帳股：近 30 個交易日投信買超天數多、累計買超多、股本小、還沒大漲")
    a, b, c = st.columns(3)
    天 = a.slider("買超天數（30 天內，大於）", 10, 25, 15, key="作帳天數")
    張 = b.slider("累計買超張數（大於）", 1000, 20000, 5000, 500, key="作帳張數")
    漲 = c.slider("區間漲幅上限 %", 5, 80, 30, 5, key="作帳漲幅")
    表 = 投信作帳資料(_版本, 天, 張, 漲)
    if not len(表):
        st.info("目前沒有符合的股票，可以放寬上面的條件。")
    else:
        表格(表, hide_index=True, width="stretch", column_config={
            "累計買超張": st.column_config.NumberColumn(format="%d"), "區間漲幅%": st.column_config.NumberColumn(format="%+.1f"),
            "股本億": st.column_config.NumberColumn(format="%.1f"), "營收年增%": st.column_config.NumberColumn(format="%+.1f")})
    st.caption("條件來自網紅整理的投信作帳選股法：股本小於 100 億、30 天內投信買超天數大於 15、累計買超大於 5,000 張、區間漲幅不太大、營收年增為正。"
               "股本用「發行股數 × 10 元」估算。投信買超不等於會漲（第 3 季 ETF 申購也會造成被動買超），僅供研究參考，不構成投資建議。")


@st.cache_data(ttl=6 * 3600, show_spinner="整理爆量長紅防守價…")
def 爆量防守資料(版本鍵):
    return synthesis_tools.爆量防守全市場(指標, 回看=20, 倍數=2.0, 最小漲幅=3.0)


def 全市場爆量防守區():
    """近 20 個交易日出現爆量長紅（量 ≥ 前 20 日均量 2 倍、收紅、漲 3% 以上）的股票，爆量那天最低價（防守價）現在守住還是失守。"""
    st.markdown("**④ 爆量長紅防守價追蹤**（近 20 個交易日）")
    t = 爆量防守資料(_版本)
    if t.empty:
        st.caption("近 20 個交易日沒有符合條件的爆量長紅。")
        return
    計 = t["狀態"].value_counts()
    卡片格([卡片("爆量長紅", f"{len(t)}", "次（近 20 個交易日）", 綠), 卡片("守住中", f"{int(計.get('守住中', 0))}", "收盤都在防守價上", 綠),
          卡片("已失守", f"{int(計.get('已失守', 0))}", "收盤跌破防守價", 綠)])
    選 = st.segmented_control("看哪些", ["已失守", "守住中", "全部"], default="已失守", key="爆量防守篩") or "已失守"
    顯 = t if 選 == "全部" else t[t["狀態"] == 選]
    顯 = 顯.assign(狀態=顯["狀態"].map({"守住中": "🟢 守住中", "已失守": "🔴 已失守", "剛爆量": "🟡 剛爆量"}))
    表格(顯.sort_values("爆量日", ascending=False).head(150), hide_index=True, width="stretch",
         column_config={"爆量日": st.column_config.DateColumn(format="MM/DD"), "失守日": st.column_config.DateColumn(format="MM/DD"),
                        "漲幅%": st.column_config.NumberColumn(format="%+.1f"), "距防守%": st.column_config.NumberColumn(format="%+.1f"),
                        "量倍": st.column_config.NumberColumn(format="%.1f"), "收盤": st.column_config.NumberColumn(format="%.2f"),
                        "防守價": st.column_config.NumberColumn(format="%.2f"), "現價": st.column_config.NumberColumn(format="%.2f")})
    回 = 讀爆量回測()
    st.caption("爆量長紅：成交量 ≥ 前 20 日均量 2 倍、收紅、漲幅 3% 以上，只看四位數代號且近 20 日均量夠大的股票；防守價＝爆量那天的最低價。"
               + (f"回測（{回['樣本'][:7]} 起，{回['全部'][0]['筆數'] + 回['全部'][1]['筆數']:,} 次）：{回['結論']}" if 回 else "")
               + "　個股頁的價位區也有單檔追蹤。")


@st.cache_data(ttl=6 * 3600, show_spinner="計算位階與籌碼警示…")
def 位階警示資料(版本鍵):
    import lab1118
    return lab1118.跌破20週線(指標), lab1118.今日底高(指標), lab1118.讀集保近六週()


def 位階與籌碼警示區():
    """2026-11-18 網紅摘要：權值股跌破 20 週線、投信連賣＋散戶持股上升、底高訊號、風險標記。"""
    import lab1118
    段落("WATCH // 位階與籌碼警示")
    破, 底, 集 = 位階警示資料(_版本)
    st.markdown("**① 權值股跌破 20 週線**（成交值前 150 名，週收盤低於 20 週均線）")
    if 破.empty:
        st.caption("目前沒有權值股的週收盤在 20 週線以下。")
    else:
        剛 = int((破["狀態"] == "本週剛跌破").sum())
        卡片格([卡片("跌破 20 週線", f"{len(破)}", "檔（權值前 150 名）", 綠), 卡片("本週剛跌破", f"{剛}", "上週收盤還在線上", 綠)])
        表格(破, hide_index=True, width="stretch",
             column_config={"收盤": st.column_config.NumberColumn(format="%.2f"), "距20週線%": st.column_config.NumberColumn(format="%+.1f"),
                            "外資5日買賣超(張)": st.column_config.NumberColumn(format="%+,.0f")})
        st.caption("宏爺／老王的說法：跌破 20 週線是中期轉弱，要站回才轉強。這是位階提醒，不是賣出訊號；"
                   "外資 5 日買賣超可以看跌破時外資還在不在賣。")
    st.markdown("**② 投信連賣＋散戶持股上升**（籌碼從法人移到散戶手上）")
    下限 = st.segmented_control("投信連賣至少幾天", [3, 5, 7, 10], default=5, key="投信連賣下限", format_func=lambda v: f"{v} 天") or 5
    投 = lab1118.投信連賣散戶升(指標, 集, 連賣下限=下限)
    if 投.empty:
        st.caption(f"目前沒有股票「投信連賣 ≥ {下限} 天，且 50 張以下散戶持股比上次增加」。")
    else:
        表格(投, hide_index=True, width="stretch",
             column_config={"投信累計賣超張": st.column_config.NumberColumn(format="%,.0f"), "漲跌幅": st.column_config.NumberColumn(format="%+.2f"),
                            "20日漲幅": st.column_config.NumberColumn(format="%+.1f"), "散戶持股%": st.column_config.NumberColumn(format="%.1f"),
                            "散戶持股變化(個百分點)": st.column_config.NumberColumn(format="%+.2f")})
    st.caption("集保每週公布一次，散戶＝持股 50 張以下；變化對照約 4 週前（資料不足時用最早一筆）。網站只存近一年資料，"
               "這個訊號還沒有回測，先當觀察用。")
    st.markdown("**③ 底高訊號**（跌深後，新的波段低點比前一個低點高）")
    if 底.empty:
        st.caption("近 5 個交易日沒有剛確認底高的股票。")
    else:
        表格(底, hide_index=True, width="stretch", column_config={"收盤": st.column_config.NumberColumn(format="%.2f")})
    測 = lab1118.讀底高回測()
    if 測:
        列 = [{"持有": k, "樣本": v["樣本"], "平均報酬%": v["平均報酬%"], "平均超額%（扣大盤）": v["平均超額%"],
              "勝率%": v["勝率%"], "全部日子平均超額%": v["全部日子平均超額%"]} for k, v in 測.items() if isinstance(v, dict)]
        with st.expander(f"📊 回測：底高訊號有用嗎？（{測.get('資料區間', '')}，{測.get('事件數', 0):,} 次訊號）"):
            表格(pd.DataFrame(列), hide_index=True, width="stretch")
            st.caption("定義：前一個波段低點比之前 120 日高點低 15% 以上，之後 60 天內出現更高的波段低點（左右各 3 天確認）。"
                       "結果：訊號之後的超額報酬跟「所有股票所有日子」差不多（20 日 −1.2% 對 −0.9%，60 日 −3.8% 對 −3.1%），"
                       "沒有比較好。所以底高只能當「先試一小部分」的紀律，不是買進訊號。")
    with 區塊防護("警示:爆量防守價"):
        全市場爆量防守區()
    st.markdown("**⑤ 風險標記**（手動整理，來源是券商目標價調整與財經節目說法）")
    風 = lab1118.讀風險標記()
    if 風.empty:
        st.caption("目前沒有風險標記。")
    else:
        名 = dict(zip(今日["代號"], 今日["名稱"]))
        表格(風.assign(名稱=風["code"].map(名))[["code", "名稱", "風險", "依據", "更新日"]].rename(columns={"code": "代號"}),
             hide_index=True, width="stretch", column_config={"依據": st.column_config.TextColumn(width="large")})
        st.caption("新增一列到 GitHub 的 data/risk_notes.csv（code, 風險, 依據, 更新日）就會出現，個股頁也會顯示。")


@st.cache_data(ttl=6 * 3600, show_spinner="計算網紅補強資料…")
def 網紅補強1120資料(版本鍵):
    import lab1120
    inc = pd.read_csv(engine.資料夾 / "fundamental" / "income.csv", dtype={"code": str})
    象, 季 = lab1120.營益四象限(inc)
    名 = 指標.drop_duplicates("代號").set_index("代號")["名稱"]
    象["名稱"] = 象["code"].map(名)
    存 = engine.資料夾 / "fundamental" / "odm_inventory.csv"
    odm = lab1120.ODM存貨銷售比(inc, pd.read_csv(存, dtype={"code": str}) if 存.exists() else None)
    K = 指數K線("TAIEX", 版本鍵)
    加權 = K.set_index("date")["close"] if K is not None else pd.Series(dtype=float)
    個 = 指標[指標["代號"].astype(str).str.fullmatch(r"\d{4}")]
    成交值 = 個.groupby("date")["成交值億"].sum()
    台積電 = 個[個["代號"] == "2330"].set_index("date")["收盤"]
    谷 = lab1120.谷底量(成交值.tail(200), 加權) if len(加權) else pd.DataFrame()
    墊 = lab1120.領頭羊墊高(台積電, 加權) if len(加權) else pd.Series(dtype=bool)
    return 象, 季, odm, 加權, 谷, 墊


def 網紅補強1120區():
    """2026-11-20 網紅摘要：台指 VIX、營業利益四象限、ODM 存貨銷售比、限空令事件追蹤、谷底量與領頭羊墊高底部。"""
    import lab1120
    段落("LAB 1120 // 網紅補強")
    象, 季, odm, 加權, 谷, 墊 = 網紅補強1120資料(_版本)
    測 = lab1120.讀回測()

    st.markdown("**① 台指選擇權波動率（台指 VIX）**")
    vix = lab1120.讀台指VIX()
    現 = lab1120.VIX現況(vix)
    if 現 is None:
        st.caption("台指 VIX 資料還在累積：每天更新時會從期交所補（2021-11 起）。期交所有時會擋雲端主機，補不到的話資料夾裡不會有 tw_vix.csv。")
    else:
        卡片格([卡片("台指 VIX", f"{現['VIX']}", f"{現['日期']:%m/%d}", 綠), 卡片("歷史分位", f"{現['分位%']}%", f"資料 {現['起']:%Y-%m} 起", 綠),
              卡片("近 5 日最高", f"{現['近5日最高']}", "", 綠)])
    if 測.get("VIX"):
        with st.expander(f"📊 回測：台指 VIX 站上門檻之後，加權指數怎麼走？（{測.get('VIX區間', '')}）"):
            表格(pd.DataFrame(測["VIX"]), hide_index=True, width="stretch")
            st.caption("同一段高 VIX 20 個交易日內只算第一次。兩位講者說的「VIX 超過 40% 是長線買點」可以對照這張表；樣本通常很少，不能當保證。")

    st.markdown("**② 營業利益四象限**（單季營益年增，對照上一季年增）")
    計 = 象["象限"].value_counts()
    卡片格([卡片(k, f"{int(計.get(k, 0))}", f"{季} 檔數", 綠) for k in ("成長加速", "成長放緩", "衰退加深", "衰退收斂")])
    選 = st.segmented_control("看哪一組", ["成長加速", "成長放緩", "衰退加深", "衰退收斂"], default="成長放緩", key="四象限組") or "成長放緩"
    表 = 象[象["象限"] == 選].sort_values("單季營益", ascending=False).head(60)
    表格(表[["code", "名稱", "單季營益", "年增", "上季年增"]].rename(columns={"code": "代號", "單季營益": "單季營益(千元)", "年增": "營益年增%", "上季年增": "上季營益年增%"}),
         hide_index=True, width="stretch", column_config={"單季營益(千元)": st.column_config.NumberColumn(format="%,.0f"),
                                                         "營益年增%": st.column_config.NumberColumn(format="%+.1f"), "上季營益年增%": st.column_config.NumberColumn(format="%+.1f")})
    if 測.get("四象限"):
        with st.expander("📊 回測：哪一組財報公布後比較好？"):
            表格(pd.DataFrame(測["四象限"]), hide_index=True, width="stretch")
            st.caption(f"每季財報截止後（季底＋75 天）買進、持有 60 個交易日，對照同期全市場平均（等權）；{測.get('資料區間', '')}，每組至少 10 檔才算一季。"
                       "結論：衰退加深最差；「成長放緩先跌」沒有被資料支持，放緩組並不比加速組差。營益不含業外，年增只在去年同季營益為正時計算。")

    st.markdown("**③ ODM 存貨銷售比**（鴻海、廣達、緯創：期末存貨 ÷ 單季營收）")
    if odm.empty:
        st.caption("存貨資料還在累積：每天更新時會向 FinMind 補三檔的存貨（data/fundamental/odm_inventory.csv）。")
    else:
        for 話 in lab1120.ODM警訊(odm):
            st.warning(話)
        表格(odm, hide_index=True, width="stretch", column_config={"存貨銷售比": st.column_config.NumberColumn(format="%.3f"), "較上季": st.column_config.NumberColumn(format="%+.3f")})
        st.caption("說法：存貨高但營收開始放緩，會領先台積電反映 AI 需求轉弱。這只是觀察，還沒有回測；單季營收由年初至今累計相減而來。")

    st.markdown("**④ 限空令事件追蹤**（從事件日收盤起算的加權報酬）")
    追 = lab1120.限空事件追蹤(加權) if len(加權) else pd.DataFrame()
    if 追.empty:
        st.caption("加權指數資料不足。")
    else:
        表格(追.rename(columns={"至今天數": "至今(交易日)", "至今%": "至今報酬%"}), hide_index=True, width="stretch",
             column_config={c: st.column_config.NumberColumn(format="%+.1f") for c in 追.columns if c.endswith("%")})
        st.caption("2022、2025 兩列用國安基金決議日近似（當時限空措施不同期）；2026 兩列是 11/9 第一波、11/20 第二波。網紅說加強版限空令後 20 日平均雙位數反彈，"
                   "網站只有這幾次可驗證，樣本太少，2020 年之前的要等長期指數補齊。")

    st.markdown("**⑤ 落底訊號：谷底量、領頭羊墊高底部**")
    if len(谷):
        最 = 谷.iloc[-1]
        墊今 = bool(墊.iloc[-1]) if len(墊) else False
        卡片格([卡片("成交值 ÷ 近 60 日最高", f"{最['比高峰'] * 100:.0f}%", "≤ 50% 且不破 10 日低點才算谷底量", 綠),
              卡片("量縮不破底", "是" if bool(最["量縮不破底"]) else "否", f"{谷.index[-1]:%m/%d}", 綠),
              卡片("台積電墊高底部", "是" if 墊今 else "否", "台積電 5 日低點高於前 5 日、大盤沒有", 綠)])
    if 測.get("落底訊號"):
        with st.expander("📊 回測：這些訊號有用嗎？（只看加權離 120 日高點跌 8% 以上的日子）"):
            表格(pd.DataFrame(測["落底訊號"]), hide_index=True, width="stretch")
            st.caption("連續訊號 20 日內只算一次。樣本只有個位數（2021-11 起只有一兩段空頭），20 日多半上漲但和「跌深日子」對照差不多，"
                       "目前不能說這兩個訊號比單純跌深買進更準，先當檢查表用。")
    st.caption(f"回測算於 {測.get('算於', '—')}，指令：python lab1120.py backtest。僅供研究參考，不構成投資建議。")


# 分頁依任務分組（找股票／看說法／我的／策略驗證）。下面各段仍用原本的編號取分頁，這裡只負責排順序。
_原序 = ["🚀 順勢做多", "條件選股", "烏賊每日功課", "烏賊策略總覽", "🏆 策略排行榜", "券商報告", "網紅說法", "📝 研究筆記", "🧲 三條件抄底",
       "📐 預估 EPS", "⭐ 關注清單", "📈 營收動能", "📋 投信作帳", "🧭 位階與籌碼警示", "🧪 網紅補強"]
_新序 = ["🚀 順勢做多", "條件選股", "🧲 三條件抄底", "📈 營收動能", "📋 投信作帳", "烏賊每日功課",
       "券商報告", "網紅說法", "🧪 網紅補強", "📝 研究筆記",
       "⭐ 關注清單",
       "🏆 策略排行榜", "烏賊策略總覽", "📐 預估 EPS", "🧭 位階與籌碼警示"]
st.caption("**找股票**：順勢做多、條件選股、三條件抄底、營收動能、投信作帳、烏賊每日功課　｜　**看說法**：券商報告、網紅說法、網紅補強、研究筆記　｜　"
           "**我的**：關注清單　｜　**策略驗證**：策略排行榜、烏賊策略總覽、預估 EPS、位階與籌碼警示")
_顯示分頁 = st.tabs(_新序, key="選股分頁", on_change="rerun")
選股分頁 = [_顯示分頁[_新序.index(x)] for x in _原序]
with 選股分頁[0], 區塊防護("順勢做多"):
    if 選股分頁[0].open:
        順勢做多區()
with 選股分頁[13], 區塊防護("位階與籌碼警示"):
    if 選股分頁[13].open:
        位階與籌碼警示區()
with 選股分頁[14], 區塊防護("網紅補強1120"):
    if 選股分頁[14].open:
        網紅補強1120區()
with 選股分頁[12], 區塊防護("投信作帳"):
    if 選股分頁[12].open:
        投信作帳區()
with 選股分頁[11], 區塊防護("營收動能"):
    if 選股分頁[11].open:
        營收動能區()
with 選股分頁[10], 區塊防護("關注清單"):
    if 選股分頁[10].open:
        關注清單分頁()
with 選股分頁[9], 區塊防護("預估EPS"):
    if 選股分頁[9].open:
        預估EPS分頁()
with 選股分頁[8], 區塊防護("三條件抄底"):
    if 選股分頁[8].open:
        抄底區()
with 選股分頁[7], 區塊防護("研究筆記"):
    if 選股分頁[7].open:
        研究筆記區()
with 選股分頁[4], 區塊防護("策略排行榜"):
    if 選股分頁[4].open:
        策略排行區()
with 選股分頁[5], 區塊防護("券商報告"):
    if 選股分頁[5].open:
        券商報告總覽()
with 選股分頁[6], 區塊防護("網紅說法"):
    if 選股分頁[6].open:
        網紅說法總覽()
with 選股分頁[3], 區塊防護("烏賊策略總覽"):
    if 選股分頁[3].open:
        st.caption("來源：烏賊 0530 選股課程講義的五組條件與多空策略，用站內資料自行實作；這頁把各策略今天符合的檔數彙整起來。")
        總表, 名單, 重複 = engine.烏賊總覽(今日)
        多 = 總表[總表["多空"] == "多"]["符合檔數"].sum()
        空 = 總表[總表["多空"] == "空"]["符合檔數"].sum()
        卡片格([卡片("多方策略符合", f"{多}", "檔次（可能重複）", 紅), 卡片("空方策略符合", f"{空}", "檔次（可能重複）", 綠),
               卡片("同時符合 2 個以上", f"{len(重複)}", "檔", 青)])
        st.caption("多＝適合找買點（講義：強勢股買拉回、盤整突破）；空＝轉弱、避開或減碼（講義：跌破十日線、弱勢股）。"
                   "資料日期 " + 最新日.strftime("%Y-%m-%d"))
        三步篩選區()
        try:
            提 = engine.烏賊多方高分重疊(今日, 評分資料(_版本)[0], 評分累計資料(_版本))
        except Exception:
            提 = None
        if 提 is not None and len(提):
            st.warning(f"⭐ 特別提醒：{len(提)} 檔同時符合「烏賊多方策略」與「高分（總分 ≥ {engine.提醒高分門檻}）或分數大增（1 日 ≥ +10、3 日累計 ≥ +15、5 日累計 ≥ +20，且大增後總分 ≥ 70）」")
            點選表(提, 上色(提), "烏賊高分提醒表", column_config={"符合策略": st.column_config.TextColumn(width="large")})
        else:
            st.caption("⭐ 今天沒有股票同時符合「烏賊多方策略」與「高分（≥ 80）或分數大增（1 日 +10／3 日 +15／5 日 +20，且總分 ≥ 70）」。")
        with st.expander("📈 追蹤這個提醒策略的績效（近半年逐日重播）"):
            if not st.toggle("計算並顯示績效（第一次約 15 秒）", key="烏賊績效開"):
                st.caption("打開上面的開關才會計算，避免每次進來都等。")
            else:
                try:
                    事, 彙 = 烏賊高分績效資料(_版本)
                except Exception as e:
                    事, 彙 = None, None
                    st.caption(f"績效暫時算不出來：{type(e).__name__}")
                if 事 is not None and len(事) and len(彙):
                    st.caption("每個交易日重播「烏賊多方（一）～（四）× 總分 ≥ 80，或分數大增且總分 ≥ 70」的訊號，同一檔 10 個交易日內只算第一次；"
                               "之後 5／10／20 日報酬（還原價）與扣掉加權指數後的超額。條件（五）要當時財報，無法重播所以不含；"
                               "評分裡的財報部分用最新資料，回補分數略有偏誤。這是追蹤紀錄，不是買賣建議。")
                    卡們 = []
                    for _, r in 彙.iterrows():
                        卡們.append(卡片(f"{r['持有']}平均超額", f"{r['平均超額%']:+.2f}%", f"{r['次數']} 次，勝率 {r['勝率%']:.0f}%、贏大盤 {r['贏大盤%']:.0f}%",
                                     漲跌色(r["平均超額%"])))
                    卡片格(卡們)
                    表們 = {"全部訊號": 彙.assign(類型="全部")}
                    for 名, 遮 in (("高分（≥ 80）", 事["原因"].str.contains("高分")), ("分數大增", 事["原因"].str.contains("大增|日 \\+"))):
                        if 遮.any():
                            _, 子 = engine.彙總訊號績效(事[遮])
                            表們[名] = 子.assign(類型=名)
                    對比 = pd.concat(表們.values(), ignore_index=True)
                    對比 = 對比[[c for c in ["類型", "持有", "次數", "平均報酬%", "勝率%", "平均超額%", "贏大盤%", "平均最高漲幅%", "最高漲幅中位%", "曾漲10%比例", "平均最大回檔%"]
                                                  if c in 對比.columns]]
                    表格(對比.style.format({"平均報酬%": "{:+.2f}", "平均超額%": "{:+.2f}", "勝率%": "{:.0f}", "贏大盤%": "{:.0f}",
                                  "平均最高漲幅%": "{:+.1f}", "最高漲幅中位%": "{:+.1f}", "曾漲10%比例": "{:.0f}", "平均最大回檔%": "{:+.1f}"}, na_rep="—"),
                         hide_index=True, width="stretch")
                    分組 = engine.訊號績效分組(事, engine.讀取指數K線("TAIEX"))
                    if len(分組):
                        段落("SPLIT // 分月份、分行情看（優勢是不是只在某幾個月）")
                        表格(分組.style.format({"20日平均報酬%": "{:+.1f}", "20日平均超額%": "{:+.1f}", "贏大盤%": "{:.0f}", "20日最高平均%": "{:+.1f}"}, na_rep="—"),
                             hide_index=True, width="stretch")
                        st.caption("月份＝訊號出現的月份；行情＝訊號當天加權指數在季線（60 日均線）上或下。最近一個月的 20 日報酬還沒走完，只算已滿 20 日的訊號。")
                    段落("TRACKING // 最近的訊號與目前報酬")
                    近 = 事.head(60)[["訊號日", "代號", "名稱", "訊號價", "總分", "原因", "符合策略", "5日超額%", "10日超額%", "20日超額%", "20日最高%", "20日回檔%", "目前報酬%", "目前超額%"]]
                    點選表(近, 近.style.format({"訊號日": "{:%m/%d}", "訊號價": "{:,.2f}", "總分": "{:.0f}", **{c: "{:+.2f}" for c in 近.columns if c.endswith("%")}}, na_rep="—")
                          .map(lambda v: f"color:{漲跌色(v)}" if isinstance(v, (int, float)) and pd.notna(v) else "",
                               subset=[c for c in 近.columns if c.endswith("%")]), "烏賊高分追蹤表", height=380)
                elif 事 is not None:
                    st.caption("資料天數不足，還算不出績效。")
        段落("SUMMARY // 各策略符合檔數與過去成績")
        績 = 策略成績()
        if 績 is not None and "策略" in 總表.columns:
            總表 = 總表.merge(績.drop(columns="多空"), on="策略", how="left")
        表格(總表.style.map(lambda v: f"color:{紅 if v == '多' else 綠}", subset=["多空"])
             .map(lambda v: f"color:{漲跌色(v)}" if isinstance(v, (int, float)) and pd.notna(v) else "", subset=[c for c in ("有用程度",) if c in 總表.columns])
             .format({c: "{:+.2f}" for c in ("有用程度", "20日超額%")} | {"20日贏過大盤次數%": "{:.0f}"}, na_rep="—"),
                     hide_index=True, width="stretch",
                     column_config={"說明": st.column_config.TextColumn(width="large")})
        st.caption("成績＝過去一年每 5 個交易日用這個策略選股，之後 20 日的平均超額（空方策略看相反數，越大越有用）；"
                   "詳細在「策略排行榜」分頁。")
        段落("OVERLAP // 同時符合多個策略")
        if 重複.empty:
            st.write("今天沒有股票同時符合 2 個以上的策略。")
        else:
            重複 = 加總分欄(重複)
            點選表(重複, 上色(重複).map(lambda v: f"color:{紅 if v == '多' else (綠 if v == '空' else '#FFC24B')}",
                                    subset=["多空"]), "重複表")
        段落("DETAIL // 各策略名單")
        清單欄 = ["代號", "名稱", "市場", "收盤", "漲跌幅", "成交張數", "量對5日均", "3日漲幅", "5日漲幅", "20日漲幅",
                 "40日漲幅", "週轉率", "股本億", "法人5日買超", "法人10日買超", "營收年增率", "近三季EPS"]
        # （二）量增、近月未漲回測無效（189 期 20 日超額 −0.51%），放到最後、標示僅供參考
        for 名, 結果 in sorted(名單.items(), key=lambda x: "（二）" in x[0] and engine.烏賊條件[x[0]]["方向"] == "多"):
            方向 = engine.烏賊條件[名]["方向"]
            成 = 策略成績文字(名)
            with st.expander(f"{'🔴 多' if 方向 == '多' else '🟢 空'}｜{名.replace('烏賊', '')}｜{len(結果)} 檔" + (f"｜{成}" if 成 else "") + ("｜⚠️ 回測無效・僅供參考" if "（二）" in 名 and 方向 == "多" else "")):
                if "（二）" in 名 and 方向 == "多":
                    st.caption("回測（2022-11 起 189 期）：入選後 20 日平均輸全部股票 0.51%，只有 34% 的期數贏；近一年曾漲 ≥ 20% 的機率 16%（隨機 13.5%）。"
                               "網站的三步篩選、烏賊高分提醒和 LINE 都不採用這組，建議不要照著買。")
                st.caption(engine.烏賊條件[名]["說明"])
                if len(結果):
                    結果 = 加總分欄(結果[[c for c in 清單欄 if c in 結果.columns]])
                    點選表(結果, 上色(結果), f"策略表{名}")
with 選股分頁[2], 區塊防護("烏賊每日功課"):
    if 選股分頁[2].open:
        st.caption("來源：烏賊 0530 選股課程講義的做法，用站內資料自行實作，不是官方榜單。講義「每天的功課」：每天看這六張榜，熟悉股性。三&五日強勢股的重點是找貼近 5 日或 10 日線、"
                   "均線剛勾起來的股票（★）；股本小、量大、有題材最好。")
        功課 = engine.每日功課(今日)
        功課欄 = [c for c in ["代號", "名稱", "市場", "收盤", "漲跌幅", "3日漲幅", "5日漲幅", "振幅", "成交張數",
                            "量對5日均", "股本億", "外資買超", "投信買超", "重點"] if c in 今日.columns or c == "重點"]
        for 標籤, 分頁表 in zip(功課, st.tabs(list(功課))):
            with 分頁表:
                表 = 功課[標籤]
                if "股本億" not in 表.columns:
                    表 = 表.join(讀檔("_股本表", _版本), on="代號")
                表 = 加總分欄(表[[c for c in 功課欄 if c in 表.columns]])
                點選表(表, 上色(表), f"功課表{標籤}", height=420)
        with st.expander("課程重點：盤整、上升、下降趨勢怎麼操作"):
            st.markdown("""
- **盤整格局**：找出最高點與最低點畫成箱型（框框），注意箱子左右兩邊爆量的日子；**收盤突破箱頂**、量放大是轉強訊號。
- **上升趨勢**：沿著 5 日、10 日線走，突破前波高點後一路墊高；**怎麼買？靠近昨天高點買**，強勢股別人追高，你買拉回點。
- **下降趨勢**：**跌破十日線後**轉弱，反彈到壓力就該小心；弱勢股別人追空，你買反彈點。
- **五分 K**：用盤中 5 分鐘 K 線找當日進出場點，避免看到大單就追或被嚇跑（本站目前只有日線資料）。
- **烏賊的話**：勇於嘗試＋嚴格停損；隔日沖反應不如預期就砍；小波段請把握反轉點或跌破關鍵價位。

這些規則已做成「個股回測」裡的 **盤整突破（烏賊）** 與 **均線勾起（烏賊）** 兩個策略，「條件選股」分頁的「策略範本」可直接套用五組選股條件。
""")
with 選股分頁[1], 區塊防護("條件選股"):
    if 選股分頁[1].open:
        with st.expander("⚙️ 選股條件（組合回測也用這組）", expanded=True):
            條件, 範本 = 選股條件區()
        結果 = engine.選股(今日, 條件)
        卡們 = [
            卡片("符合條件", f"{len(結果)}", "檔", 青),
            卡片("資料日期", 最新日.strftime("%Y-%m-%d")),
            卡片("排序", 條件["排序"]),
        ]
        if 範本 != "自訂條件":
            績 = 策略成績()
            列 = 績[績["策略"] == 範本] if 績 is not None else None
            if 列 is not None and len(列):
                x = 列.iloc[0]
                卡們.append(卡片("這個策略過去一年", f"{x['有用程度']:+.2f}%", f"20 日超額（{'多方看贏大盤' if x['多空'] == '多' else '空方看輸大盤'}），"
                                 f"方向對 {x['20日贏過大盤次數%']:.0f}% 次", 漲跌色(x["有用程度"])))
        卡片格(卡們)
        段落("RESULT // 選股結果")
        顯示欄 = [c for c in ["代號", "名稱", "市場", "收盤", "漲跌幅", "本益比", "殖利率", "淨值比",
                            "營收年增率", "營收月增率", "累計營收年增率", "EPS", "成交張數",
                            "外資買超", "投信買超", "法人5日買超", "外資連買", "投信連買", "融資5日增減",
                            "20日漲幅", "RSI", "量比", "距52週高點"] if c in 結果.columns]
        for 鍵, 欄們 in (("外資持股比下限", ["外資持股比", "外資持股20日變化"]), ("外資持股20日變化下限", ["外資持股比", "外資持股20日變化"]),
                       ("當沖比率上限", ["當沖比率"]), ("負債比上限", ["負債比", "流動比"]),
                       ("自由現金流為正", ["近四季營業現金流億", "近四季自由現金流億"]),
                       ("合約負債年增下限", ["合約負債億", "合約負債年增", "能見度月"]), ("能見度月下限", ["合約負債億", "合約負債年增", "能見度月"]),
                       ("預估本益比上限", ["預估EPS今年", "預估本益比", "預估EPS明年", "明年預估本益比", "明年EPS成長%", "預估分歧%", "預估業外占比%"]), ("明年預估本益比上限", ["預估EPS今年", "預估本益比", "預估EPS明年", "明年預估本益比", "明年EPS成長%", "預估分歧%", "預估業外占比%"]), ("明年EPS成長下限", ["預估EPS今年", "預估本益比", "預估EPS明年", "明年預估本益比", "明年EPS成長%", "預估分歧%", "預估業外占比%"]),
                       ("預估業外占比上限", ["預估EPS今年", "預估本業EPS", "預估業外占比%", "預估本益比", "本業預估本益比"]),
                       ("預估修正下限", ["預估EPS今年", "前期預估EPS今年", "預估修正%", "預估本益比"]), ("排除預估分歧", ["預估EPS今年", "預估本益比", "預估EPS明年", "明年預估本益比", "明年EPS成長%", "預估分歧%", "預估業外占比%"])):
            if 條件.get(鍵) is not None:
                顯示欄 += [c for c in 欄們 if c in 結果.columns and c not in 顯示欄]
        if str(條件.get("排序", "")).startswith(("預估", "明年")):
            顯示欄 += [c for c in ["預估EPS今年", "預估本益比", "預估EPS明年", "明年預估本益比", "明年EPS成長%", "預估修正%"]
                      if c in 結果.columns and c not in 顯示欄]
        if 範本 != "自訂條件":  # 烏賊條件多看幾個相關欄位
            顯示欄[3:3] = [c for c in ["週轉率", "股本億", "量對5日均", "5日均量", "10日漲幅", "30日漲幅", "40日漲幅",
                                     "法人10日買超", "近三季EPS"] if c in 結果.columns]
        選股明細 = 加總分欄(加健檢欄(結果[顯示欄]))
        if "外資連買" in 顯示欄 or "總分" in 選股明細.columns:
            崩跌模式提示()
        點選表(選股明細, 上色(選股明細), "選股表", height=420, column_config=健檢欄設定)
        st.caption("點一下任何一列，就會跳到那檔股票的個股查詢。")
        with st.expander("🩺 健檢、徽章、估值怎麼看"):
            健檢圖例()
        st.download_button("下載 CSV", 選股明細.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"選股_{最新日:%Y%m%d}.csv")
        條件訂閱區(條件, 範本, 結果)

        段落("CHART // 個股走勢")
        選項 = (結果["代號"] + " " + 結果["名稱"]).tolist() or (今日["代號"] + " " + 今日["名稱"]).tolist()
        選擇 = st.selectbox("選一檔股票", 選項)
        個股 = 指標[指標["代號"] == 選擇.split()[0]].tail(250)
        圖 = go.Figure(go.Candlestick(
            x=個股["date"], open=個股["open"], high=個股["high"], low=個股["low"], close=個股["收盤"],
            increasing=dict(line=dict(color=紅), fillcolor=紅),
            decreasing=dict(line=dict(color=綠), fillcolor=綠), name="K 線"))
        # 均線用還原價算，換算回原始股價的比例來畫
        比例 = 個股["收盤"] / 個股["還原價"]
        for 天數, 色 in ((5, "#FFFFFF"), (20, 青), (60, "#FF00E5")):
            圖.add_trace(go.Scatter(x=個股["date"], y=個股[f"MA{天數}"] * 比例, name=f"MA{天數}",
                                    line=dict(color=色, width=1)))
        圖.update_layout(xaxis_rangeslider_visible=False)
        st.plotly_chart(圖表外觀(圖, 420), width="stretch")
