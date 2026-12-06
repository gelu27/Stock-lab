# 02 我的股票：由 app.py 的 執行頁面() 在同一個命名空間執行，可直接用 app.py 的共用函式與資料。
市場對照 = dict(zip(今日["代號"], 今日["市場"]))


def 標警示(表):
    """名稱前面加 ⚠️（處置股、注意股）。"""
    警 = 警示表(_版本)
    if 警 and "代號" in 表.columns and "名稱" in 表.columns:
        表 = 表.copy()
        表["名稱"] = [("⚠️ " + n if c in 警 else n) for c, n in zip(表["代號"], 表["名稱"])]
    return 表


# ---------- 我的庫存 ----------
def 我的庫存():
    """庫存來源：Streamlit 的 Secrets（不會出現在公開的 GitHub），或交易日記推算（加密存放）。"""
    設定 = _設定()
    密碼 = str(設定.get("password", ""))
    if 密碼 and not st.session_state.get("已解鎖"):
        段落("PORTFOLIO // 我的庫存")
        輸入 = st.text_input("輸入密碼查看庫存", type="password")
        if 輸入 and 核對密碼(輸入):
            記住登入()
            st.rerun()
        return

    持股, 來源 = 目前持股()
    if 持股 is None:
        段落("PORTFOLIO // 我的庫存")
        st.info("尚未設定庫存。用下面的「✏️ 新增／移除庫存」直接輸入，或在「交易日記」記下買賣，就會顯示。")
        庫存管理(None, "")
    else:
        if 來源 == "交易日記":
            st.caption("📒 這裡的庫存是由下方「交易日記」的買賣紀錄推算出來的。")
        庫存區(持股)
        try:
            套牢自救區(持股)
        except Exception as e:
            st.caption(f"套牢自救卡暫時算不出來（{type(e).__name__}）")
        庫存管理(持股, 來源)
        try:
            庫存歷史區(持股)
        except Exception as e:
            st.caption(f"庫存走勢暫時算不出來（{type(e).__name__}）")
        try:
            股利預估區(持股)
        except Exception as e:
            st.caption(f"股利預估暫時算不出來（{type(e).__name__}）")
        try:
            風險體檢區(持股)
        except Exception as e:
            st.caption(f"庫存體檢暫時算不出來（{type(e).__name__}）")
        try:
            分倉區(持股)
        except Exception as e:
            st.caption(f"長中短分倉暫時算不出來（{type(e).__name__}）")
    交易日記區()
    if 密碼:
        a, b = st.columns([4, 1])
        a.caption("已在這台裝置記住登入 30 天（存在瀏覽器，不在網址裡，分享網址不會把登入分享出去）。公用電腦用完請按登出。")
        if b.button("🔒 登出", key="登出"):
            忘記登入()
            st.rerun()


def 庫存管理(持股, 來源):
    """在網站上直接新增、加碼、減碼、移除庫存（存在交易日記同一個加密檔裡，不用再改 Secrets）。"""
    日記 = 交易日記()
    說 = {"網站": "網站上的庫存清單", "Secrets": "Streamlit Secrets 的 holdings", "交易日記": "交易日記的買賣紀錄"}.get(來源, "還沒有")
    with st.expander("✏️ 新增／移除庫存"):
        st.markdown(f"目前庫存來源：**{說}**。在這裡改過之後，就會改用「網站上的庫存清單」"
                    + ("（第一次修改會先把現在的庫存複製過來）。" if 來源 != "網站" else "。"))
        if 來源 == "交易日記" and 日記.get("當作庫存"):
            st.caption("你目前勾選「用交易日記當我的庫存」，請在交易日記記一筆買進／賣出，或到「⚙️ 匯入匯出」取消勾選再用這裡。")
            return
        現有 = (持股[["代號", "股數", "總成本"]].assign(代號=持股["代號"].astype(str).str.strip())
              .groupby("代號", as_index=False)[["股數", "總成本"]].sum() if 持股 is not None else
              pd.DataFrame(columns=["代號", "股數", "總成本"]))

        def 存(新表, 訊息):
            新表 = 新表[新表["股數"] > 0]
            存交易日記({**日記, "當作庫存": False,
                       "庫存清單": [{"代號": str(r["代號"]), "股數": float(r["股數"]), "總成本": float(r["總成本"])}
                                for _, r in 新表.iterrows()]})
            st.toast(訊息)
            st.rerun()

        加, 減, 匯 = st.tabs(["➕ 新增／加碼", "➖ 減碼／移除", "📄 匯入集保 e 存摺"])
        with 匯:
            存摺匯入(現有, 存)
        with 加:
            with st.form("新增庫存", clear_on_submit=True):
                股 = st.selectbox("股票", 股票選項, index=None, placeholder="輸入代號或名稱")
                a, b = st.columns(2)
                股數 = a.number_input("股數", min_value=1, value=1000, step=1000, help="一張 = 1000 股；零股直接填股數")
                成本 = b.number_input("買進總成本（元，含手續費）", min_value=0.0, value=0.0, step=1000.0,
                                    help="不知道總成本可以填「均價 × 股數」")
                if st.form_submit_button("加入庫存", type="primary"):
                    if not 股 or 成本 <= 0:
                        st.error("請選股票、填總成本。")
                    else:
                        代 = 股.split(" ")[0]
                        新 = 現有.copy()
                        if 代 in set(新["代號"]):
                            列 = 新["代號"] == 代
                            新.loc[列, "股數"] = 新.loc[列, "股數"].astype(float) + 股數
                            新.loc[列, "總成本"] = 新.loc[列, "總成本"].astype(float) + 成本
                        else:
                            新 = pd.concat([新, pd.DataFrame([{"代號": 代, "股數": 股數, "總成本": 成本}])], ignore_index=True)
                        存(新, f"已加入 {股} {股數:,.0f} 股")
            st.caption("已經有的股票會自動加碼（股數、成本相加）。")
        with 減:
            if 現有.empty:
                st.caption("目前沒有庫存。")
            else:
                標 = {c: f"{c} {市場名稱.get(c, '')}（{n:,.0f} 股）" for c, n in zip(現有["代號"], 現有["股數"])}
                代 = st.selectbox("股票", list(標), format_func=標.get, key="減碼股")
                全 = float(現有.set_index("代號").at[代, "股數"])
                減數 = st.number_input("賣出股數（全部賣掉就是移除）", min_value=1.0, max_value=全, value=全, step=1000.0,
                                     key=f"減碼數{代}")
                if st.button("✔ 確認減碼" if 減數 < 全 else "🗑 從庫存移除", key="減碼鈕"):
                    新 = 現有.copy()
                    列 = 新["代號"] == 代
                    新.loc[列, "總成本"] *= (全 - 減數) / 全   # 成本依剩下的股數等比例減少
                    新.loc[列, "股數"] = 全 - 減數
                    存(新, f"{標[代]} 已{'減碼' if 減數 < 全 else '移除'}")
                st.caption("減碼後成本依剩下股數等比例計算（均價不變）。想記錄賣出損益，請同時在下方「交易日記」記一筆賣出。")
        if 來源 == "網站" and st.button("↩️ 改回使用 Secrets 的庫存", key="改回Secrets"):
            存交易日記({k: v for k, v in 日記.items() if k != "庫存清單"})
            st.rerun()
        st.caption("庫存清單和交易日記存在同一個檔案（有設密碼時會加密）。每天的 LINE 收盤摘要還是用 GitHub 的 HOLDINGS 設定，"
                   "要一起改請到 GitHub → Settings → Secrets 更新 HOLDINGS。")


def 讀存摺檔(檔):
    """上傳的 e 存摺／券商庫存檔 → engine.解析存摺 的結果。PDF 抽文字；CSV、Excel 直接讀表。"""
    名 = 檔.name.lower()
    if 名.endswith(".pdf"):
        from pypdf import PdfReader
        文字 = "\n".join((頁.extract_text() or "") for 頁 in PdfReader(檔).pages)
        return engine.解析存摺(文字, 已知代號=set(市場名稱)), 文字
    if 名.endswith(".xlsx"):
        表 = pd.read_excel(檔, dtype=str)
    else:
        原 = 檔.getvalue()
        for 編碼 in ("utf-8-sig", "cp950", "big5"):
            try:
                表 = pd.read_csv(io.BytesIO(原), dtype=str, encoding=編碼)
                break
            except Exception:
                表 = None
        if 表 is None:
            return engine.解析存摺(""), ""
    return engine.解析存摺(表, 已知代號=set(市場名稱)), 表.to_csv(index=False)


def 存摺匯入(現有, 存):
    """T2：上傳集保 e 存摺（或券商 App）匯出的庫存，對照網站庫存後一次更新股數。"""
    st.markdown("在 **集保 e 存摺 App** 的「庫存」頁匯出／列印成 PDF（或券商 App 匯出庫存 CSV／Excel），上傳後網站會讀出代號與股數，"
                "跟目前庫存逐筆對照，確認後才寫入。")
    檔 = st.file_uploader("上傳 e 存摺 PDF、CSV 或 Excel", type=["pdf", "csv", "xlsx"], key="存摺檔")
    if 檔 is None:
        st.caption("集保 e 存摺沒有開放給個人網站的連線 API，所以用匯出檔代替；檔案只在這次讀取，不會另外保存。"
                   "e 存摺沒有成本資料：股數有變的依原本均價換算、新股票先用最近收盤估，請在表格裡改成你的實際成本。")
        return
    try:
        讀到, 原文 = 讀存摺檔(檔)
    except Exception as e:
        st.error(f"讀不出這個檔案（{type(e).__name__}）。PDF 如果是掃描圖片，請改用 CSV／Excel，或用上面「新增／加碼」手動輸入。")
        return
    if 讀到.empty:
        st.warning("檔案裡找不到股票代號和股數。可以打開下面的「讀到的文字」看看格式，再把截圖給 Claude 調整讀法。")
        with st.expander("讀到的文字"):
            st.text(原文[:3000] or "（空白）")
        return
    收盤 = dict(zip(今日["代號"], 今日["收盤"]))
    對照 = engine.存摺對照(讀到, 現有, 收盤)
    對照["名稱"] = [n or 市場名稱.get(c, "") for c, n in zip(對照["代號"], 對照["名稱"])]
    st.caption(f"讀到 {len(讀到)} 檔；相同 {int((對照['狀態'] == '相同').sum())} 檔、變動 {int((對照['差'] != 0).sum())} 檔。"
               "「總成本」欄可以直接改；不想動的股票把「套用」取消勾選。存摺裡沒有的股票預設不刪，要刪請自己勾。")
    對照.insert(0, "套用", ~對照["狀態"].isin(["相同", "存摺沒有（會移除）"]))  # 存摺沒列的預設不刪（可能在別的帳戶）
    改 = st.data_editor(對照, hide_index=True, width="stretch", key="存摺對照表",
                       disabled=["代號", "名稱", "網站股數", "存摺股數", "差", "狀態"],
                       column_config={"總成本": st.column_config.NumberColumn("總成本（可改）", format="%d", min_value=0),
                                      "網站股數": st.column_config.NumberColumn(format="%d"),
                                      "存摺股數": st.column_config.NumberColumn(format="%d"),
                                      "差": st.column_config.NumberColumn(format="%+d")})
    with st.expander("讀到的文字（核對用）"):
        st.text(原文[:3000])
    要 = 改[改["套用"]]
    if st.button(f"✔ 套用 {len(要)} 筆到我的庫存", type="primary", key="存摺套用", disabled=要.empty):
        新 = 現有.assign(代號=現有["代號"].astype(str)).set_index("代號")[["股數", "總成本"]].astype(float)
        for _, x in 要.iterrows():
            新.loc[x["代號"], ["股數", "總成本"]] = [float(x["存摺股數"]), float(x["總成本"])]
        存(新.reset_index(), f"已依 e 存摺更新 {len(要)} 檔")


def 股利預估區(持股):
    t = engine.股利預估(持股)
    if t.empty:
        return
    年 = pd.Timestamp.now().year
    段落(f"DIVIDEND // {年} 年股利收入預估")
    已 = t[t["狀態"] == "已除息"]["金額"].sum()
    待 = t[t["狀態"] != "已除息"]["金額"].sum()
    保 = t["補充保費"].sum()
    卡片格([
        卡片("今年合計（預估）", f"{已 + 待:,.0f}", f"{t['代號'].nunique()} 檔、{len(t)} 次", 紅),
        卡片("已入帳", f"{已:,.0f}", "已經除息"),
        卡片("還會領", f"{待:,.0f}", "已公告＋估計"),
        卡片("二代健保補充保費", f"{保:,.0f}", "單次 ≥ 2 萬元扣 2.11%", 綠 if 保 else "#EDEDED"),
    ])
    顯 = t.assign(名稱=t["代號"].map(市場名稱).fillna(t["代號"]), 日期=t["除息日"].dt.strftime("%m/%d"))
    表格(顯[["日期", "名稱", "狀態", "每股", "股數", "金額", "補充保費", "代號"]].style
         .map(lambda v: f"color:{灰}" if v == "已除息" else (f"color:{青}" if v == "已公告" else "color:#FFC24B"), subset=["狀態"])
         .format({"每股": "{:.2f}", "股數": "{:,.0f}", "金額": "{:,.0f}", "補充保費": "{:,.0f}"}), hide_index=True, width="stretch")
    st.caption("以目前股數計算。已除息、已公告用交易所資料；去年同期有配、今年還沒公告的，用最近一次的金額估計（黃色）。"
               "權息一起發的用交易所的權息合計值估，含配股價值。現金股利約在除息後 1 個月內入帳。股利所得可選合併計稅（8.5% 抵減，上限 8 萬）或 28% 分開計稅。")


@st.cache_data(ttl=3600, show_spinner=False)
def 風險資料(持股, 版本鍵):
    產業 = dict(zip(今日["代號"], 今日["產業"])) if "產業" in 今日.columns else {}
    K = 指數K線("TAIEX", 版本鍵)
    return portfolio.庫存風險(持股, 指標, K.set_index("date")["close"], 產業, 名稱表=市場名稱)


def 停損全觸發區(持股):
    """組合層級風險：全部停損都被打到會賠多少（佔總資產 %）、單檔占比燈號、現金水位。"""
    日記 = 交易日記()
    現價 = dict(zip(今日["代號"].astype(str), 今日["收盤"].astype(float)))
    庫 = 持股.assign(代號=持股["代號"].astype(str).str.strip())
    try:
        停表 = engine.停損目標檢查(日記.get("交易") or [], 庫, 現價)
        停損表 = {} if 停表.empty else dict(zip(停表["代號"], 停表["停損"].where(停表["停損"].notna(), None)))
    except Exception:
        停損表 = {}
    with st.expander("🛑 停損全觸發試算、單檔占比、現金水位", expanded=False):
        現金 = st.number_input("現金（元，會存在加密的交易日記；不填就只算股票）", min_value=0.0, step=10000.0,
                             value=float(日記.get("現金") or 0), key="庫存現金")
        if 現金 != float(日記.get("現金") or 0) and st.button("💾 記住現金", key="存現金"):
            存交易日記({**日記, "現金": 現金})
        表, 總 = portfolio.停損全觸發(庫, 現價, 停損表, 現金=現金)
        if 總 is None:
            st.caption("沒有可計算的持股。")
            return
        卡片格([
            卡片("停損全部觸發", f"{總['總損失']:+,.0f}", f"約占總資產 {總['占總資產%']:.1f}%", 綠),
            卡片("股票水位", f"{總['股票水位%']:.0f}%", f"現金 {總['現金']:,.0f}", "#EDEDED"),
            卡片("總資產", f"{總['總資產']:,.0f}", "股票市值＋現金", "#EDEDED"),
        ])
        if 總["占總資產%"] > 10:
            st.warning(f"⚠️ 停損全部被打到會少 {總['占總資產%']:.1f}% 總資產（常見上限是 6%～10%），可以考慮把停損拉近或降低部位。")
        表["名稱"] = 表["代號"].map(市場名稱).fillna(表["代號"])
        表格(表[["名稱", "占比燈", "占總資產%", "現價", "停損", "停損來源", "觸發損失", "代號"]].style
             .format({"占總資產%": "{:.1f}", "現價": "{:,.2f}", "停損": "{:,.2f}", "觸發損失": "{:+,.0f}"}, na_rep="—"),
             hide_index=True, width="stretch")
        st.caption(f"停損價用交易日記最近一筆買進記的停損；沒記的 {總['用預設']} 檔先用「現價 −8%」估。"
                   "單檔占總資產超過 30% 標 🔴、超過 20% 標 🟡。這是最壞情況的試算，不是買賣建議。")


def 風險體檢區(持股):
    r = 風險資料(持股[["代號", "股數"]].assign(代號=持股["代號"].astype(str).str.strip()), _版本)
    if not r:
        return
    段落("RISK // 庫存風險體檢")
    卡片格([
        卡片("整體 Beta", f"{r['Beta']:.2f}", "大盤漲跌 1%，庫存平均漲跌幾 %", 紅 if r["Beta"] > 1.2 else "#EDEDED"),
        卡片("大盤跌 10% 估計", f"{r['跌10%']:+,.0f}", f"約 {r['Beta'] * -10:+.1f}%（用 Beta 推算）", 綠),
        卡片("近一年最大單日跌", f"{r['最大單日'] * 100:+.1f}%",
             f"{r['最大單日日']:%Y/%m/%d}" if r["最大單日日"] is not None else "", 綠),
        卡片("近一年最大回撤", f"{r['最大回撤'] * 100:.1f}%", f"大盤同期 {r['大盤最大回撤'] * 100:.1f}%",
             綠 if r["最大回撤"] < r["大盤最大回撤"] else "#EDEDED"),
    ])
    for 句 in r["提醒"]:
        st.warning("⚠️ " + 句)
    if not r["提醒"]:
        st.success("沒有明顯過度集中：單一股票不到 3 成、同產業不到一半、整體 Beta 不高。")
    停損全觸發區(持股)
    左, 右 = st.columns([1, 1])
    with 左:
        產 = r["產業"].sort_values()
        圖 = go.Figure(go.Bar(x=產.values * 100, y=產.index, orientation="h", marker_color=青,
                              text=[f"{v * 100:.0f}%" for v in 產.values], textposition="outside"))
        圖.update_layout(title="產業占比（依市值）", xaxis_title="%")
        st.plotly_chart(圖表外觀(圖, 60 + 32 * len(產)), width="stretch")
    with 右:
        表 = r["占比"].reset_index(names="代號")
        表["名稱"] = 表["代號"].map(市場名稱).fillna(表["代號"])
        表格(表[["名稱", "占比%", "Beta", "產業", "市值", "代號"]].style.format({"占比%": "{:.1f}", "Beta": "{:.2f}", "市值": "{:,.0f}"}, na_rep="—"),
             hide_index=True, width="stretch")
    if r["相關"]:
        st.caption("走勢最同步的組合（相關係數，1＝完全同漲同跌）：" + "、".join(
            f"{市場名稱.get(a, a)}－{市場名稱.get(b, b)} {v:.2f}" for a, b, v in r["相關"]))
    st.caption(f"用近 {r['天數']} 個交易日的每日漲跌計算。Beta＝個股跟加權指數一起動的程度（1＝跟大盤一樣，1.5＝大盤跌 1% 它平均跌 1.5%）；"
               "「大盤跌 10%」是用 Beta 推算的平均情況，實際可能更多或更少。")


def 分倉區(持股):
    """2026-11-17 網路心法「長線越跌越買、波段停損＋水位、短線只用賺來的錢」：把庫存分三倉，看比例、額度與每檔紀律。
    分倉與目標比例存在交易日記同一個檔（有密碼時加密）。"""
    段落("BUCKETS // 長中短分倉：長線越跌越買、波段守停損、短線只用賺來的錢")
    日記 = 交易日記()
    設 = dict(日記.get("分倉") or {})
    分倉表 = dict(設.get("每檔") or {})
    目標 = {"長線": 50, "波段": 30, "短線": 5, "現金": 15, **(設.get("目標") or {})}
    現價 = dict(zip(今日["代號"].astype(str), 今日["收盤"].astype(float)))
    庫 = 持股.assign(代號=持股["代號"].astype(str).str.strip())
    try:
        _, _, 摘 = engine.交易日記統計(日記.get("交易") or [], 現價)
        已實現 = float(摘.get("已實現損益") or 0) if 摘 else 0.0
    except Exception:
        已實現 = 0.0
    已實現 = float(設.get("已實現獲利手填") or 0) or 已實現
    大型 = engine.讀取0050成分() or []
    明細, 各倉, 總 = portfolio.分倉配置(庫, 現價, 分倉表, 現金=float(日記.get("現金") or 0), 目標=目標, 已實現獲利=已實現, 大型股=大型)
    if 總 is None:
        st.caption("沒有可計算的持股。")
        return
    K = 指數K線("TAIEX", _版本)
    階 = engine.分倉加碼階梯(engine.讀取長期指數(K))
    燈 = engine.波段新倉燈(K)
    卡們 = []
    for _, r in 各倉.iterrows():
        差 = r["差距%"]
        卡們.append(卡片(r["分倉"], f"{r['目前%']:.0f}%", f"目標 {r['目標%']:.0f}%（{'多' if 差 > 0 else '少'} {abs(差):.0f} 點）" if abs(差) >= 1 else f"目標 {r['目標%']:.0f}%，剛好",
                       紅 if 差 > 5 else (綠 if 差 < -5 else "#EDEDED")))
    卡片格(卡們)
    卡片格([
        卡片("長線：加碼階梯", f"第 {階['階']} / {階['階數']} 階" if 階 else "—",
             (f"加權離一年高點 {階['距高%']:+.1f}%" + (f"，下一階 {階['下一階']}% ≈ {階['下一階點位']:,}" if 階['下一階'] else "")) if 階 else "", 青),
        卡片("波段：新倉燈", f"{燈['燈']}" if 燈 else "—", 燈["說明"] if 燈 else "", "#EDEDED"),
        卡片("短線：可用額度", f"{總['短線額度']:,.0f}", f"短線市值 {總['短線市值']:,.0f}" + (f"，超出 {總['短線超出']:,.0f}" if 總["短線超出"] > 0 else ""),
             紅 if 總["短線超出"] > 0 else "#EDEDED"),
    ])
    if 總["短線超出"] > 0:
        st.warning(f"⚠️ 短線倉 {總['短線市值']:,.0f} 元，超過「賺來的錢」{總['短線額度']:,.0f} 元：照心法，超出的部分等於拿本金在投機。")
    if (各倉["分倉"] == "現金").any() and float(日記.get("現金") or 0) <= 0:
        st.caption("還沒填現金：到上面「🛑 停損全觸發試算、單檔占比、現金水位」填一次，現金比例才會準。")
    try:
        停表 = engine.停損目標檢查(日記.get("交易") or [], 庫, 現價)
        停損表 = {} if 停表.empty else {k: v for k, v in zip(停表["代號"], 停表["停損"]) if pd.notna(v)}
    except Exception:
        停損表 = {}
    近 = 指標[指標["代號"].isin(明細["代號"]) & (指標["date"] >= 指標["date"].max() - pd.Timedelta(days=400))]
    線們 = {c: g.sort_values("date")["收盤"].astype(float).reset_index(drop=True) for c, g in 近.groupby("代號")}
    紀 = portfolio.分倉紀律(明細, 線們, 燈, 停損表)
    表 = 明細.merge(紀, on="代號", how="left")
    表["名稱"] = 表["代號"].map(市場名稱).fillna(表["代號"])
    表["占比%"] = 表["市值"] / 總["總資產"] * 100
    表 = 表.sort_values(["分倉", "市值"], ascending=[True, False])
    表格(表[["分倉", "名稱", "占比%", "報酬%", "紀律", "設定", "代號"]].style.format({"占比%": "{:.1f}", "報酬%": "{:+.1f}"}, na_rep="—"),
         hide_index=True, width="stretch")
    with st.expander("⚙️ 設定每檔分倉、目標比例、短線額度"):
        with st.form("分倉設定"):
            st.caption("沒設定的先猜：ETF 與 0050 成分股＝長線，其他＝波段。")
            編 = st.data_editor(表[["代號", "名稱", "分倉"]].reset_index(drop=True), hide_index=True, width="stretch", key="分倉編輯",
                               column_config={"分倉": st.column_config.SelectboxColumn(options=list(portfolio.分倉名), required=True),
                                              "代號": st.column_config.TextColumn(disabled=True), "名稱": st.column_config.TextColumn(disabled=True)})
            a, b, c, d = st.columns(4)
            新目標 = {"長線": a.number_input("長線目標 %", 0, 100, int(目標["長線"]), 5), "波段": b.number_input("波段目標 %", 0, 100, int(目標["波段"]), 5),
                     "短線": c.number_input("短線目標 %", 0, 100, int(目標["短線"]), 1), "現金": d.number_input("現金目標 %", 0, 100, int(目標["現金"]), 5)}
            手填 = st.number_input("短線額度（元，0＝用交易日記的已實現損益）", min_value=0.0, value=float(設.get("已實現獲利手填") or 0), step=10000.0)
            if st.form_submit_button("💾 儲存分倉設定"):
                if sum(新目標.values()) != 100:
                    st.warning(f"目標比例加起來是 {sum(新目標.values())}%，要等於 100%。")
                else:
                    存交易日記({**日記, "分倉": {"每檔": dict(zip(編["代號"].astype(str), 編["分倉"])), "目標": 新目標, "已實現獲利手填": float(手填)}})
                    st.rerun()
    if 階 is not None:
        with st.expander("📊 長線：大盤離高點跌多少之後，歷史上表現如何（2000 年以來）"):
            表格(階["統計"], hide_index=True, width="stretch")
            st.caption(f"第一次跌破 −20% 的 {階['跌20次數']} 次裡，之後一年內再往下跌的中位數 {階['跌20後再跌中位數%']}%、最差 {階['跌20後再跌最差%']}%："
                       "所以越跌越買要分批（例如 −10%、−20%、−30% 各用一份），不要一次用完。價格指數不含股利。")
    with st.expander("🧪 這套分倉心法的回測重點"):
        for k in ("長線", "長線個股", "水位", "波段", "短線"):
            st.markdown(f"- **{k}**：{engine.分倉回測摘要[k]}")
        st.caption("加權 2000～2026、個股 2021-11～2026-11（偏多頭期）。已扣手續費與證交稅；停損用收盤價判斷，跳空會賠更多。只是統計，不是買賣建議。")


交易欄 = ["日期", "代號", "買賣", "股數", "價格", "手續費", "稅", "停損", "目標", "理由"]


def 交易日記區():
    段落("JOURNAL // 交易日記")
    if not _密碼():
        st.caption("⚠️ 網站沒有設密碼，交易日記會以明文存到公開的 GitHub 分支；在 Secrets 設 password 就會自動加密。")
    if 錯 := st.session_state.pop("交易日記讀取錯誤", None):
        st.error(f"交易日記讀不到：{錯}")
    日記 = 交易日記()
    交易們 = 日記["交易"]
    現價 = dict(zip(今日["代號"], 今日["收盤"]))
    實, 庫, 摘 = engine.交易日記統計(交易們, 現價)
    if 交易們:
        數 = lambda v, f="{:+,.0f}": f.format(v) if pd.notna(v) else "—"
        卡片格([
            卡片("已實現損益", 數(摘["已實現損益"]), f"賣出 {摘['賣出筆數']} 筆", 漲跌色(摘["已實現損益"])),
            卡片("勝率", 數(摘["勝率"], "{:.0f}%"), "賣出時賺錢的比例"),
            卡片("賺賠比", 數(摘["賺賠比"], "{:.2f}"), f"平均賺 {數(摘['平均賺'])}／平均賠 {數(摘['平均賠'])}"),
            卡片("平均持有", 數(摘["平均持有天數"], "{:.0f} 天"), "從買進到賣出"),
            卡片("未實現損益", 數(摘["未實現損益"]), f"還持有 {len(庫)} 檔", 漲跌色(摘["未實現損益"])),
        ])
    else:
        st.caption("把每一筆買賣記下來（含當時的理由與停損），網站會自動算已實現損益、勝率、平均持有天數，"
                   "之後回頭對答案。有設密碼時，紀錄會加密後才存到 GitHub，別人看不到內容。")
    分頁 = st.tabs(["➕ 記一筆", "📒 全部紀錄", "✅ 已實現損益", "🎯 停損／目標", "⚙️ 匯入匯出"])
    with 分頁[0]:
        with st.form("記一筆", clear_on_submit=True):
            a, b, c = st.columns([2, 1, 1])
            股 = a.selectbox("股票", 股票選項, index=None, placeholder="輸入代號或名稱")
            買賣 = b.segmented_control("買賣", ["買", "賣"], default="買")
            日 = c.date_input("日期", value=dt.date.today())
            a, b, c = st.columns(3)
            股數 = a.number_input("股數", min_value=1, value=1000, step=1000, help="一張 = 1000 股；零股直接填股數")
            價格 = b.number_input("成交價", min_value=0.0, value=0.0, step=0.05, format="%.2f")
            折扣 = c.number_input("手續費折扣", min_value=0.1, max_value=1.0, value=float(日記.get("折扣", 1.0)), step=0.05,
                                help="例如 6 折填 0.6；手續費＝成交金額 × 0.1425% × 折扣，最低 20 元")
            a, b = st.columns(2)
            停損 = a.number_input("停損價（買進時填，可空白）", min_value=0.0, value=0.0, step=0.05, format="%.2f")
            目標 = b.number_input("目標價（可空白）", min_value=0.0, value=0.0, step=0.05, format="%.2f")
            理由 = st.text_input("理由（為什麼買／賣）", placeholder="例如：站回 5 週線、月營收創新高、跌破停損")
            送出 = st.form_submit_button("記下來", type="primary")
        if 送出:
            if not 股 or 價格 <= 0 or not 買賣:
                st.error("請選股票、填成交價。")
            else:
                代 = 股.split(" ")[0]
                費, 稅 = engine.交易費用(代, 買賣, 股數, 價格, 折扣)
                持有 = 庫.set_index("代號")["股數"].get(代, 0) if len(庫) else 0
                if 買賣 == "賣" and 股數 > 持有:
                    st.warning(f"日記裡 {代} 只有 {持有:,.0f} 股，賣出 {股數:,.0f} 股會有一部分配不到買進紀錄（之前的買進可以補記）。")
                新 = {"日期": f"{日:%Y-%m-%d}", "代號": 代, "買賣": 買賣, "股數": int(股數), "價格": float(價格),
                     "手續費": 費, "稅": 稅, "停損": float(停損) or None, "目標": float(目標) or None, "理由": 理由.strip()}
                存交易日記({**日記, "交易": 交易們 + [新], "折扣": float(折扣)})
                st.rerun()
    with 分頁[1]:
        if not 交易們:
            st.caption("還沒有紀錄。")
        else:
            表 = pd.DataFrame(交易們).reindex(columns=交易欄)
            表["名稱"] = 表["代號"].map(市場名稱).fillna("")
            表["金額"] = (表["股數"] * 表["價格"]).round()
            表 = 表.sort_values("日期", ascending=False)
            表格(表[["日期", "名稱", "買賣", "股數", "價格", "金額", "手續費", "稅", "停損", "目標", "理由", "代號"]]
                 .style.map(lambda v: f"color:{紅 if v == '買' else 綠}", subset=["買賣"])
                 .format({"股數": "{:,.0f}", "價格": "{:,.2f}", "金額": "{:,.0f}", "手續費": "{:,.0f}", "稅": "{:,.0f}",
                          "停損": "{:,.2f}", "目標": "{:,.2f}"}, na_rep="—"), hide_index=True, width="stretch")
            標籤 = [f"{t['日期']} {t['買賣']} {t['代號']} {市場名稱.get(t['代號'], '')} {t['股數']:,} 股 @{t['價格']:g}" for t in 交易們]
            刪 = st.multiselect("要刪除的紀錄", range(len(交易們)), format_func=lambda i: 標籤[i], key="刪交易")
            if 刪 and st.button(f"🗑️ 刪除 {len(刪)} 筆", key="刪交易鈕"):
                存交易日記({**日記, "交易": [t for i, t in enumerate(交易們) if i not in set(刪)]})
                st.rerun()
    with 分頁[2]:
        if 實.empty:
            st.caption("還沒有賣出紀錄。")
        else:
            顯 = 實.assign(名稱=實["代號"].map(市場名稱).fillna("")).sort_values("賣出日", ascending=False)
            表格(顯[["賣出日", "名稱", "股數", "買進均價", "賣出價", "損益", "報酬率(%)", "持有天數", "理由", "代號"]].style
                 .map(lambda v: f"color:{漲跌色(v)}", subset=["損益", "報酬率(%)"])
                 .format({"股數": "{:,.0f}", "買進均價": "{:,.2f}", "賣出價": "{:,.2f}", "損益": "{:+,.0f}", "報酬率(%)": "{:+.2f}"}),
                 hide_index=True, width="stretch")
            st.caption("先進先出：賣出時先配最早買進的那幾筆。損益已扣買賣手續費與證交稅。")
    with 分頁[3]:
        檢 = engine.停損目標檢查(交易們, 庫, 現價) if len(庫) else pd.DataFrame()
        if 檢.empty:
            st.caption("還持有的股票沒有記停損／目標價。")
        else:
            檢["名稱"] = 檢["代號"].map(市場名稱).fillna("")
            表格(檢[["名稱", "狀態", "現價", "停損", "距停損%", "目標", "距目標%", "買進理由", "代號"]].style
                 .format({"現價": "{:,.2f}", "停損": "{:,.2f}", "目標": "{:,.2f}", "距停損%": "{:+.1f}", "距目標%": "{:+.1f}"}, na_rep="—"),
                 hide_index=True, width="stretch")
            st.caption("距停損%＝現價比停損價高多少（越小越危險）；距目標%＝還要漲多少才到目標。用最近一次有填的買進紀錄。")
    with 分頁[4]:
        設定 = _設定()
        if "holdings" in 設定 and len(庫):
            當 = st.toggle("用交易日記當「我的庫存」（不用再改 Secrets）", value=bool(日記.get("當作庫存")), key="日記當庫存")
            if 當 != bool(日記.get("當作庫存")):
                存交易日記({**日記, "當作庫存": 當})
                st.rerun()
            秘 = pd.read_csv(io.StringIO(str(設定["holdings"]).strip()), dtype={"代號": str})
            秘 = 秘.assign(代號=秘["代號"].astype(str).str.strip()).groupby("代號")["股數"].sum()
            差 = pd.concat([秘.rename("Secrets"), 庫.set_index("代號")["股數"].rename("交易日記")], axis=1).fillna(0)
            差 = 差[差["Secrets"] != 差["交易日記"]]
            if len(差):
                st.caption("Secrets 庫存和交易日記不一致的股票（日記少記的買進可以補上）：" + "、".join(
                    f"{市場名稱.get(c, c)} {r['Secrets']:,.0f}／{r['交易日記']:,.0f} 股" for c, r in 差.iterrows()))
            else:
                st.caption("✅ Secrets 庫存和交易日記推算的股數一致。")
        if 交易們:
            st.download_button("⬇️ 下載交易日記 CSV", pd.DataFrame(交易們).reindex(columns=交易欄).to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"交易日記_{dt.date.today():%Y%m%d}.csv", mime="text/csv")
        上傳 = st.file_uploader("匯入 CSV（欄位：日期,代號,買賣,股數,價格，可加 手續費,稅,停損,目標,理由）", type=["csv"], key="匯入日記")
        if 上傳 is not None and st.button("匯入", key="匯入日記鈕"):
            try:
                新表 = pd.read_csv(上傳, dtype={"代號": str})
                新們 = []
                for _, r in 新表.iterrows():
                    代, 買賣 = str(r["代號"]).strip(), str(r["買賣"]).strip()[:1]
                    股數, 價 = int(r["股數"]), float(r["價格"])
                    費, 稅 = engine.交易費用(代, 買賣, 股數, 價, float(日記.get("折扣", 1.0)))
                    取 = lambda k, 預設: r[k] if k in 新表.columns and pd.notna(r[k]) else 預設
                    新們.append({"日期": str(pd.Timestamp(r["日期"]).date()), "代號": 代, "買賣": "賣" if 買賣 == "賣" else "買",
                               "股數": 股數, "價格": 價, "手續費": float(取("手續費", 費)), "稅": float(取("稅", 稅)),
                               "停損": float(取("停損", 0)) or None, "目標": float(取("目標", 0)) or None, "理由": str(取("理由", ""))})
                存交易日記({**日記, "交易": 交易們 + 新們})
                st.success(f"已匯入 {len(新們)} 筆")
                st.rerun()
            except Exception as e:
                st.error(f"匯入失敗：{e}")


def 庫存歷史區(持股):
    """以目前持股回推近一年的市值走勢，加上這段期間領到的股利（以目前股數估算）。"""
    股數 = 持股.assign(代號=持股["代號"].astype(str).str.strip()).groupby("代號")["股數"].sum()
    價 = 指標[指標["代號"].isin(股數.index)].pivot_table(index="date", columns="代號", values="收盤")
    價 = 價[價.index >= 價.index.max() - pd.Timedelta(days=365)].ffill()
    有 = [c for c in 股數.index if c in 價.columns and 價[c].notna().any()]
    if not 有:
        return
    價 = 價[有].bfill()
    市值 = (價 * 股數[有]).sum(axis=1)
    除 = 讀檔("讀取全部除權息", _版本)
    除 = 除[除["code"].isin(有) & (除["date"] > 價.index.min()) & (除["date"] <= 價.index.max())]
    除 = 除.assign(金額=除["value"] * 除["code"].map(股數))
    累積股利 = 除.groupby("date")["金額"].sum().reindex(市值.index, fill_value=0).cumsum()
    段落("HISTORY // 庫存市值走勢（以目前持股回推一年）")
    基準 = 指標[指標["代號"] == "0050"].set_index("date")["還原價"].reindex(市值.index).ffill()
    卡片格([
        卡片("一年前市值", f"{市值.iloc[0]:,.0f}", f"{市值.index[0]:%Y/%m/%d}"),
        卡片("現在市值", f"{市值.iloc[-1]:,.0f}", f"{(市值.iloc[-1] / 市值.iloc[0] - 1) * 100:+.1f}%",
             漲跌色(市值.iloc[-1] - 市值.iloc[0])),
        卡片("期間股利（估）", f"{累積股利.iloc[-1]:,.0f}", f"{len(除)} 次除權息，含股票股利換算"),
        卡片("含息報酬", f"{((市值.iloc[-1] + 累積股利.iloc[-1]) / 市值.iloc[0] - 1) * 100:+.1f}%",
             f"同期 0050 {(基準.iloc[-1] / 基準.iloc[0] - 1) * 100:+.1f}%" if 基準.notna().all() else ""),
    ])
    圖 = go.Figure([go.Scatter(x=市值.index, y=市值 + 累積股利, name="市值＋領到的股利", line=dict(color="#FFC24B", width=1.4)),
                    go.Scatter(x=市值.index, y=市值, name="股票市值", line=dict(color=青, width=2))])
    if 基準.notna().all():
        圖.add_trace(go.Scatter(x=市值.index, y=基準 / 基準.iloc[0] * 市值.iloc[0], name="同金額買 0050（含息）",
                                line=dict(color=灰, width=1, dash="dot")))
    圖.update_layout(hovermode="x unified", legend=dict(orientation="h", y=1.12))
    圖.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
    st.plotly_chart(圖表外觀(圖, 300), width="stretch")
    預 = 讀檔("讀取全部除權息", _版本, True)
    預 = 預[預["code"].isin(股數.index) & (預["date"] >= pd.Timestamp.now().normalize())]
    if len(預):
        st.markdown("**📅 即將除權息**　" + "；".join(
            f"{r['date']:%m/%d} {市場名稱.get(r['code'], r['code'])} 除{r['type']}"
            + (f"，現金 {r['cash']:g} 元 × {股數[r['code']]:,.0f} 股 ≈ {r['cash'] * 股數[r['code']]:,.0f} 元" if pd.notna(r["cash"]) and r["cash"] else "")
            for _, r in 預.sort_values("date").iterrows()))
    沒 = [c for c in 股數.index if c not in 有]
    st.caption("假設這一年都持有「目前的股數」回推，不是實際的買賣紀錄；股利以除權息日的權值＋息值 × 目前股數估算。"
               + (f"沒有歷史股價、未計入：{'、'.join(沒)}" if 沒 else ""))


@st.fragment(run_every=刷新秒(30))
def 損益瀑布圖(明細, 最多=10):
    """今天的損益由哪幾檔貢獻：由賺最多排到賠最多，最後一根是合計。超過 最多 檔的小額部位併成「其他」。"""
    t = 明細.dropna(subset=["今日損益"])
    t = t[t["今日損益"] != 0].sort_values("今日損益", ascending=False)
    if t.empty:
        return None
    名 = (t["代號"].astype(str) + " " + t["名稱"].astype(str).str.replace(r"^\d+\s*", "", regex=True)).tolist()
    值 = t["今日損益"].astype(float).tolist()
    if len(值) > 最多:
        留 = sorted(range(len(值)), key=lambda i: -abs(值[i]))[:最多 - 1]
        留 = sorted(留, key=lambda i: -值[i])
        其他 = sum(v for i, v in enumerate(值) if i not in 留)
        名 = [名[i] for i in 留] + [f"其他 {len(值) - len(留)} 檔"]
        值 = [值[i] for i in 留] + [其他]
    圖 = go.Figure(go.Waterfall(
        orientation="h", y=名 + ["今日合計"], x=值 + [0], measure=["relative"] * len(值) + ["total"],
        increasing=dict(marker=dict(color=紅)), decreasing=dict(marker=dict(color=綠)),
        totals=dict(marker=dict(color=青 if sum(值) >= 0 else "#00A870")),
        connector=dict(line=dict(color="#333", width=1)),
        text=[f"{v:+,.0f}" for v in 值] + [f"{sum(值):+,.0f}"], textposition="outside", cliponaxis=False,
        textfont=dict(color="#DADADA", size=13 if 手機 else 12), hovertemplate="%{y}：%{x:+,.0f} 元<extra></extra>"))
    圖表外觀(圖, 70 + 34 * (len(值) + 1)).update_layout(
        hovermode="closest", showlegend=False, yaxis=dict(autorange="reversed", gridcolor="rgba(0,0,0,0)"),
        xaxis=dict(visible=False), margin=dict(l=4, r=60, t=8, b=8))
    return 圖


def 庫存注意欄(明細, 已息):
    """持股每檔加：佔比%、含息報酬%（含今年已除息股利）、注意（分數）、注意理由（停損紀律、評分、虧損、處置、估值）。"""
    if 明細 is None or not len(明細):
        return 明細
    t = 明細.copy()
    c = t["代號"].astype(str)
    市值 = t["股價"] * t["股數"]
    t["佔比%"] = (市值 / 市值.sum() * 100).round(1)
    t["含息報酬%"] = ((t["總損益"] + c.map(已息).fillna(0)) / t["總成本"] * 100).round(2)
    try:
        分 = 評分資料(_版本)[0]
    except Exception:
        分 = None
    線們 = 近期收盤(tuple(c), _版本, 天數=30)
    健 = 健檢欄(tuple(c), 動能=False)
    警 = 警示表(_版本)
    今 = 今日.set_index("代號")
    分數們, 理由們 = [], []
    for _, x in t.iterrows():
        代 = str(x["代號"])
        r = 今.loc[代].to_dict() if 代 in 今.index else {}
        r.update({"報酬率(%)": x["報酬率(%)"], "漲跌幅": x["漲跌幅"]})
        線 = 線們.get(代, [])
        停 = engine.停損紀律狀態(pd.DataFrame({"close": 線})) if len(線) >= 25 else None
        分列 = 分.loc[代] if 分 is not None and 代 in 分.index else None
        位 = 健.at[代, "位階"] if 代 in 健.index else np.nan
        n, 理 = glance.注意分數(r, 分列, 停, 警.get(代, ""), 位)
        分數們.append(n)
        理由們.append(理)
    t["注意"] = 分數們
    t["注意理由"] = 理由們
    欄 = list(明細.columns)
    i = 欄.index("報酬率(%)") + 1 if "報酬率(%)" in 欄 else len(欄)
    return t[欄[:i] + ["含息報酬%", "佔比%", "注意理由"] + 欄[i:] + ["注意"]]


@st.cache_data(ttl=30, show_spinner=False)
def 台指期即時():
    try:
        return engine.台指期()
    except Exception:
        return {}


def 庫存區(持股):
    """盤中每 30 秒自動抓一次即時報價；收盤後用資料庫的收盤價。"""
    輪詢檢查()  # 開盤／收盤時切換自動更新頻率
    即時 = None
    if engine.盤中時間():
        try:
            即時 = engine.即時報價(持股["代號"].astype(str).str.strip().tolist(), 市場對照)
        except Exception:
            st.caption("即時報價暫時抓不到，先顯示最近收盤價。")
    明細, 合計 = engine.計算庫存(持股, 今日, 讀檔("讀取上櫃最新", _版本), 讀檔("讀取興櫃最新", _版本), 即時)
    日期 = 合計["日期"].strftime("%Y/%m/%d") if pd.notna(合計["日期"]) else "—"
    if 即時 is not None and not 即時.empty:
        日期 += f" {即時['time'].dropna().max()} 即時"
    段落(f"PORTFOLIO // 我的庫存　{日期}")
    try:
        息 = engine.股利預估(持股)
        已息 = 息[息["狀態"] == "已除息"].groupby("代號")["金額"].sum() if len(息) else pd.Series(dtype=float)
        待息 = 息[息["狀態"] != "已除息"]["金額"].sum() if len(息) else 0.0
    except Exception:
        已息, 待息 = pd.Series(dtype=float), 0.0
    含息 = 合計["累積損益"] + float(已息.sum())
    期卡 = []
    if 即時 is not None:   # 盤中才放台指期即時卡（對照庫存今天跟大盤期貨誰強）
        期 = 台指期即時().get("日盤")
        if 期:
            差 = 合計["今日損益(%)"] - 期["幅度"]
            期卡 = [卡片(f"台指期近月 · {期['時間']}", f"{期['價']:,.0f}", f"{期['漲跌']:+,.0f}（{期['幅度']:+.2f}%）｜"
                       f"庫存{'強' if 差 >= 0 else '弱'}於期貨 {abs(差):.2f} 個百分點", 漲跌色(期["漲跌"]))]
    卡片格([
        卡片(f"今日損益 · {日期}", f"{合計['今日損益']:+,.0f}", f"{合計['今日損益(%)']:+.2f}%",
           漲跌色(合計["今日損益"])),
        卡片("累積損益", f"{合計['累積損益']:+,.0f}", f"{合計['累積損益(%)']:+.2f}%", 漲跌色(合計["累積損益"])),
        卡片("股票市值", f"{合計['股票市值']:,.0f}", f"成本 {合計['總成本']:,.0f}"),
        卡片("含今年股利", f"{含息:+,.0f}", f"已入帳 {已息.sum():,.0f}｜還會領 {待息:,.0f}"
             + (f"｜{含息 / 合計['總成本'] * 100:+.2f}%" if 合計["總成本"] else ""), 漲跌色(含息)),
    ] + 期卡)
    明細 = 庫存注意欄(明細, 已息)
    if len(明細) and 明細["注意"].max() > 0:
        先 = 明細.sort_values("注意", ascending=False)
        先 = 先[先["注意"] > 0].head(3)
        st.markdown('<div class="riskbox"><div class="h"><span>⚠ 最該先看的持股</span><span>依停損紀律、評分、虧損、處置、估值</span></div><ul>'
                    + "".join(f'<li class="{"hi" if x["注意"] >= 3 else ""}">{x["代號"]} {html.escape(str(x["名稱"]).replace("⚠️ ", ""))}：'
                              f'{html.escape(x["注意理由"])}</li>' for _, x in 先.iterrows()) + "</ul></div>", unsafe_allow_html=True)
    瀑 = 損益瀑布圖(明細)
    if 瀑 is not None:
        with st.expander("🌊 今天賺賠是哪幾檔貢獻的？（損益瀑布圖）", expanded=bool(手機)):
            st.plotly_chart(瀑, width="stretch", config={"displayModeBar": False})
            st.caption("由賺最多排到賠最多，紅色是賺、綠色是賠，最後一根是今天的合計。")
    a, b = st.columns([4, 1])
    依據 = a.segmented_control("排序", ["最該注意", "今日損益", "漲跌幅", "總損益", "報酬率(%)", "佔比%", "股價", "總成本"],
                              default="今日損益", key="庫存排序")
    方向 = b.segmented_control("順序", ["大→小", "小→大"], default="大→小", key="庫存順序")
    明細 = 明細.sort_values({"最該注意": "注意"}.get(依據, 依據 or "今日損益"), ascending=(方向 == "小→大"), na_position="last")
    明細 = 標警示(加健檢欄(明細))
    點選表(明細, 上色(明細), "庫存表", height=35 * (len(明細) + 1) + 3, column_config=健檢欄設定)
    if st.session_state.get("要跳轉"):
        st.rerun(scope="app")  # 這裡在自動更新區塊裡，要整頁重跑才會切到個股查詢
    st.caption("點一下股票可看個股查詢，也可以直接點表格標題排序。")
    if 合計["缺報價"]:
        st.caption(f"以下代號暫時沒有報價，未計入合計：{'、'.join(合計['缺報價'])}")


def 套牢自救區(持股, 門檻=-10):
    """虧損超過 10% 的持股：回本要漲多少、上面有幾道壓力、跌破哪裡要檢討，給一個不情緒化的處理順序。"""
    明細, _ = engine.計算庫存(持股, 今日, 讀檔("讀取上櫃最新", _版本), 讀檔("讀取興櫃最新", _版本))
    套 = 明細[明細["報酬率(%)"] <= 門檻].sort_values("報酬率(%)").head(5)
    if not len(套):
        return
    段落("RESCUE // 套牢自救卡（虧損超過 10%）")
    for _, r in 套.iterrows():
        代 = str(r["代號"])
        K = engine.還原K線(個股全史(代, _版本))
        if K is None or len(K) < 60:
            continue
        sr = engine.支撐壓力(K)
        價, 均 = float(r["股價"]), float(r["均價"])
        回本 = (均 / 價 - 1) * 100
        位 = sr["價位"]
        壓 = 位[位["角色"] == "壓力"].sort_values("價位").head(1)
        撐 = 位[位["角色"] == "支撐"].sort_values("價位", ascending=False).head(1)
        道 = int(((位["價位"] > 價) & (位["價位"] < 均)).sum())
        月 = sr["均線"].get("月線")
        行們 = [f"回本要漲 **{回本:.0f}%**（均價 {均:,.2f}、現價 {價:,.2f}），中間有 {道} 道壓力價位。"]
        if len(壓):
            行們.append(f"最近壓力 {壓['價位'].iloc[0]:,.2f}（{壓['名稱'].iloc[0]}，距 {壓['距離%'].iloc[0]:+.1f}%）："
                       "反彈到這裡過不去，可以先減碼一部分，把部位降到睡得著。")
        if len(撐):
            行們.append(f"最近支撐 {撐['價位'].iloc[0]:,.2f}（{撐['名稱'].iloc[0]}，距 {撐['距離%'].iloc[0]:+.1f}%）："
                       "收盤跌破就要檢討，不要用「已經跌很多」當理由硬抱。")
        if 月:
            行們.append(("✅ 已站上月線，" if 價 > 月 else "⚠️ 還在月線下，") + f"月線 {月:,.2f}。"
                       + ("攤平只考慮在站回月線、基本面沒變差的時候。" if 價 <= 月 else "趨勢有轉好的跡象，但先看能不能守住。"))
        if 回本 > 50:
            行們.append("回本很遠：問自己「如果今天手上沒有這檔，還會用現價買嗎？」不會的話，換到更強的股票回本可能比較快。")
        with st.container(border=True):
            st.markdown(f"**{代} {r['名稱']}**　{r['報酬率(%)']:+.1f}%　損益 {r['總損益']:+,.0f}")
            st.markdown("\n".join(f"- {x}" for x in 行們))
    st.caption("價位用 03 個股查詢同一套支撐壓力。這只是處理順序的提醒，不是買賣建議。")


def 自選股區():
    段落("WATCHLIST // 自選股")
    自選 = 自選股清單()
    群組們 = list(自選) or ["自選股"]
    if "自選群組_切換" in st.session_state:
        st.session_state["自選群組"] = st.session_state.pop("自選群組_切換")
    if st.session_state.get("自選群組") not in 群組們:
        st.session_state["自選群組"] = 群組們[0]
    if len(群組們) > 1:
        群組績效(自選)
        群組 = st.segmented_control("群組", 群組們, key="自選群組", label_visibility="collapsed") or 群組們[0]
    else:
        群組 = 群組們[0]
    代號們 = [c for c in 自選.get(群組, []) if c in 市場對照]
    if 代號們:
        滑卡(代號們, "左右滑看自選股，點卡片看個股")
        自選表(tuple(代號們))
    else:
        st.info("這個群組還沒有股票。可以在下面「編輯自選股」加入，或在個股查詢頁按「☆ 加入自選股」。")
    with st.expander("✏️ 編輯自選股"):
        對照 = {v.split()[0]: v for v in 股票選項}
        選 = st.multiselect(f"「{群組}」的股票（可打代號或名稱搜尋）", 股票選項,
                           default=[對照[c] for c in 代號們 if c in 對照], key=f"自選編輯_{群組}")
        if st.button("💾 儲存", key="自選儲存"):
            存自選股({**自選, 群組: [v.split()[0] for v in 選]})
            st.rerun()
        a, b = st.columns([3, 1])
        新名 = a.text_input("新增群組", placeholder="例如：長抱、短線、觀察", key="自選新群組").strip()
        if b.button("＋ 建立", key="自選建立") and 新名 and 新名 not in 自選:
            存自選股({**自選, 新名: []})
            st.session_state["自選群組_切換"] = 新名
            st.rerun()
        if len(群組們) > 1 and 代號們:
            a, b, c = st.columns([2, 2, 1])
            移 = a.selectbox("把股票移到別的群組", [對照.get(x, x) for x in 代號們], key="自選移動股")
            到 = b.selectbox("移到", [g for g in 群組們 if g != 群組], key="自選移動到")
            if c.button("➜ 移動", key="自選移動") and 移 and 到:
                x = 移.split()[0]
                存自選股({g: ([y for y in v if y != x] if g == 群組 else v + [x] if g == 到 and x not in v else v)
                       for g, v in 自選.items()})
                st.rerun()
        if len(群組們) > 1 and st.button(f"🗑 刪除「{群組}」群組", key="自選刪除"):
            存自選股({k: v for k, v in 自選.items() if k != 群組})
            st.rerun()
    論點追蹤區(自選)
    批次公司介紹(自選)


@st.cache_data(ttl=3600, show_spinner=False)
def 論點檢查資料(論點鍵, 版本鍵):
    import json
    return engine.論點檢查(json.loads(論點鍵))


def 論點追蹤區(自選):
    """自選股的投資論點：為什麼買、什麼情況論點就打破，網站每天檢查，LINE 週報也會提醒。"""
    import json
    紀錄 = 自選紀錄()
    代號們 = [c for v in 自選.values() for c in v if c in 市場對照]
    有 = {c: 紀錄[c] for c in 代號們 if str(紀錄.get(c, {}).get("論點", "")).strip()}
    段落("THESIS // 投資論點追蹤：為什麼買、什麼情況要出場")
    if 有:
        t = 論點檢查資料(json.dumps(有, ensure_ascii=False, sort_keys=True, default=str), _版本)
        壞, 標, 複 = ((t["狀態"] == k).sum() for k in ("❌ 論點打破", "🎯 到目標價", "⏰ 該複查"))
        卡片格([卡片("有寫論點", f"{len(t)}", f"自選股共 {len(set(代號們))} 檔"),
               卡片("論點打破", f"{壞}", "跌破失效價、季線或營收轉負", 綠 if 壞 else "#EDEDED"),
               卡片("到目標價", f"{標}", "", 紅 if 標 else "#EDEDED"), 卡片("該複查", f"{複}")])
        表格(t.style.format({"收盤": "{:,.2f}", "失效價": "{:,.2f}", "目標價": "{:,.2f}", "距失效%": "{:+.1f}", "距目標%": "{:+.1f}"},
                            na_rep="—"), hide_index=True, width="stretch",
             column_config={"論點": st.column_config.TextColumn(width="large"), "原因": st.column_config.TextColumn(width="medium")})
    else:
        st.caption("還沒有寫任何論點。在下面選一檔自選股，寫下「為什麼買」和「什麼情況代表我錯了」。")
    with st.expander("✍️ 寫下或修改論點"):
        對照 = {v.split()[0]: v for v in 股票選項}
        選項 = [對照.get(c, c) for c in dict.fromkeys(代號們)]
        if not 選項:
            st.caption("先加入自選股才能寫論點。")
            return
        選 = st.selectbox("股票", 選項, key="論點股票")
        c = 選.split()[0]
        舊 = 紀錄.get(c, {})
        論 = st.text_area("為什麼買（論點）", value=舊.get("論點", ""), key=f"論點文_{c}",
                         placeholder="例如：AI 伺服器出貨放量，月營收連續創高，法人上修預估 EPS")
        a, b, d = st.columns(3)
        失 = a.number_input("失效價（收盤跌破就算論點打破，0＝不設）", min_value=0.0, value=float(舊.get("失效價") or 0), key=f"論點失_{c}")
        標 = b.number_input("目標價（0＝不設）", min_value=0.0, value=float(舊.get("目標價") or 0), key=f"論點標_{c}")
        複 = d.date_input("複查日（到了提醒重看一次）", value=pd.to_datetime(舊.get("複查日")).date() if 舊.get("複查日") else None,
                          key=f"論點複_{c}")
        季 = st.checkbox("收盤跌破季線也算打破", value=bool(舊.get("跌破季線")), key=f"論點季_{c}")
        營 = st.checkbox("最新月營收年增轉負也算打破", value=bool(舊.get("營收轉負")), key=f"論點營_{c}")
        x, y = st.columns(2)
        if x.button("💾 儲存論點", key="論點儲存", type="primary"):
            新 = {**舊, "論點": 論.strip(), "失效價": float(失) or None, "目標價": float(標) or None,
                  "複查日": f"{複:%Y-%m-%d}" if 複 else None, "跌破季線": bool(季), "營收轉負": bool(營),
                  "論點日": 舊.get("論點日") if 舊.get("論點") else f"{dt.date.today():%Y-%m-%d}"}
            存論點({**紀錄, c: 新}, 自選)
        if 舊.get("論點") and y.button("🗑 刪除這檔論點", key="論點刪除"):
            存論點({**紀錄, c: {k: v for k, v in 舊.items() if k not in engine.論點欄 + ("論點日",)}}, 自選)
    st.caption("買之前先寫下理由和「什麼情況代表我錯了」，之後照規則檢查，比較不會被情緒綁住。"
               "網站每天用最新收盤檢查；LINE 週報（週六）會列出打破、到目標價、該複查的股票。只是紀律提醒，不是買賣建議。")


def 存論點(紀錄, 自選):
    st.session_state["自選紀錄"] = 紀錄
    try:
        if engine.儲存自選股({**自選, 自選紀錄鍵: 紀錄}, _設定()):
            st.toast("論點已儲存")
        else:
            st.toast("已暫存（網站重新啟動會消失；在 Secrets 設定 GITHUB_TOKEN 就能永久保存）")
    except Exception as e:
        st.error(f"論點存檔失敗：{e}")
    st.rerun()


def 批次公司介紹(自選, 每次=5):
    """自選股、庫存裡還沒有 AI 公司介紹的，一次幫忙產生（每按一次最多 5 檔，每檔算 1 次 AI 用量）。"""
    設定 = _設定()
    金鑰 = engine.清理金鑰(設定.get("GEMINI_API_KEY")) if str(設定.get("GEMINI_API_KEY", "")).strip() else ""
    if not 金鑰 or not 可編輯():
        return
    代們 = list(dict.fromkeys([c for v in 自選.values() for c in v] + [str(c) for c in (庫存代號() or [])]))
    代們 = [c for c in 代們 if not c.startswith("0") and c in 市場名稱]
    if 代們 and st.button(f"✨ 幫自選／庫存補 AI 公司介紹（每按一次最多 {每次} 檔）", key="批次介紹"):
        缺 = [c for c in 代們 if not 公司資料(c)["AI介紹"]]
        if not 缺:
            st.success("自選和庫存都已經有 AI 公司介紹了。")
            return
        今天 = f"{pd.Timestamp.now(tz='Asia/Taipei'):%Y-%m-%d}"
        用量 = AI用量()
        上限 = int(設定.get("AI_DAILY_LIMIT", 20))
        進度 = st.progress(0.0)
        完成 = []
        for i, c in enumerate(缺[:每次]):
            if 用量.get(今天, 0) >= 上限:
                st.warning("今天的 AI 次數已達上限，明天再繼續。")
                break
            try:
                內容 = engine.AI公司介紹(c, 市場名稱[c], 公司文字(公司資料(c)), "Gemini", 金鑰,
                                    str(設定.get("GEMINI_MODEL", "gemini-flash-latest")),
                                    搜尋=str(設定.get("GEMINI_SEARCH", "")).lower() == "true")
                if 內容:
                    engine.儲存公司介紹(c, {"時間": pd.Timestamp.now(tz="Asia/Taipei").strftime("%Y-%m-%d %H:%M"),
                                         "引擎": "Gemini", "內容": 內容}, 設定)
                    完成.append(f"{c} {市場名稱[c]}")
                用量[今天] = 用量.get(今天, 0) + 1
            except Exception as 錯:
                st.caption(f"{c} 失敗：{錯}")
            進度.progress((i + 1) / min(len(缺), 每次))
        if 完成:
            st.session_state["_公司介紹版本"] = st.session_state.get("_公司介紹版本", 0) + 1
            st.success("已產生：" + "、".join(完成) + "。到 03 個股查詢就看得到。")


def 群組績效(自選):
    """每個群組的平均表現（等權重），比較長抱、短線、觀察哪一組比較好。"""
    表 = 今日.set_index("代號")
    紀錄 = 自選紀錄()
    列們 = []
    for 群, 代號們 in 自選.items():
        有 = [c for c in 代號們 if c in 表.index]
        if not 有:
            continue
        t = 表.loc[有]
        加入 = pd.Series({c: (紀錄.get(c, {}).get("收盤") or np.nan) for c in 有}, dtype=float)
        至今 = (t["收盤"] / 加入 - 1) * 100
        列們.append({"群組": 群, "檔數": len(有), "今日%": t["漲跌幅"].mean(), "5日%": t["5日漲幅"].mean(),
                    "20日%": t["20日漲幅"].mean(), "加入至今%": 至今.mean(),
                    "最強": f"{t['漲跌幅'].idxmax()} {t.loc[t['漲跌幅'].idxmax(), '名稱']}" if t["漲跌幅"].notna().any() else "—"})
    if not 列們:
        return
    績 = pd.DataFrame(列們)
    數欄 = ["今日%", "5日%", "20日%", "加入至今%"]
    樣式 = 績.style.format({k: "{:+.2f}" for k in 數欄}, na_rep="—").map(lambda v: f"color:{漲跌色(v)}", subset=數欄)
    表格(樣式, hide_index=True, width="stretch", height=35 * (len(績) + 1) + 3)
    st.caption("各群組等權重平均；最強 = 今天漲最多的一檔。")


@st.fragment(run_every=刷新秒(30))
def 自選表(代號們):
    """盤中每 30 秒更新即時報價，收盤後用資料庫的收盤價。"""
    輪詢檢查()  # 開盤／收盤時切換自動更新頻率
    表 = 今日.set_index("代號").reindex(list(代號們)).reset_index()
    if engine.盤中時間():
        try:
            即時 = engine.即時報價(list(代號們), 市場對照).dropna(subset=["close"]).set_index("code")
            有 = 表["代號"].isin(即時.index)
            表.loc[有, "收盤"] = 表.loc[有, "代號"].map(即時["close"])
            表.loc[有, "漲跌"] = 表.loc[有, "代號"].map(即時["change"])
            表.loc[有, "漲跌幅"] = (表["漲跌"] / (表["收盤"] - 表["漲跌"]) * 100).round(2)
            st.caption(f"盤中即時 {即時['time'].dropna().max()}（約每 30 秒更新）")
        except Exception:
            st.caption("即時報價暫時抓不到，先顯示最近收盤價。")
    提醒 = 提醒清單()
    表["提醒"] = 表["代號"].map(lambda c: 提醒文字(提醒.get(c, {})))
    for i, 列 in 表.iterrows():
        設 = 提醒.get(列["代號"], {})
        if (設.get("上") and 列["收盤"] >= 設["上"]) or (設.get("下") and 列["收盤"] <= 設["下"]):
            表.at[i, "提醒"] = "🔔 " + 表.at[i, "提醒"]
    紀錄 = 自選紀錄()
    表["加入日期"] = 表["代號"].map(lambda c: 紀錄.get(c, {}).get("日期", "—"))
    表["加入價"] = 表["代號"].map(lambda c: 紀錄.get(c, {}).get("收盤")).astype(float)
    表["加入至今%"] = ((表["收盤"] / 表["加入價"] - 1) * 100).round(2)
    顯示 = 表[["名稱", "收盤", "漲跌幅", "加入日期", "加入價", "加入至今%", "提醒", "成交張數", "5日漲幅", "20日漲幅",
              "法人買超", "本益比", "殖利率", "代號"]]
    顯示 = 顯示.rename(columns={"收盤": "股價", "法人買超": "法人(張)"})
    顯示 = 標警示(加健檢欄(顯示))
    點選表(顯示, 上色(顯示), "自選表", height=35 * (len(顯示) + 1) + 3, column_config=健檢欄設定)
    if st.session_state.get("要跳轉"):
        st.rerun(scope="app")
    st.caption("點一下股票可看個股查詢。加入價 = 加入當時最新的收盤價，加入至今% = 現在股價比加入價漲跌多少。"
               "法人(張) = 三大法人今日買賣超。🔔 = 已到達提醒價格（到價提醒在個股頁設定）。")
    with st.expander("🩺 健檢、徽章、估值怎麼看"):
        健檢圖例()


def 加碼扣打區():
    """股癌 EP712 建議 6：事先決定這一波最多加碼幾次，網站依季線狀態提示現在適不適合用。設定存在交易日記同一個檔（有密碼時加密）。"""
    段落("QUOTA // 加碼扣打：這一波最多加碼幾次、現在適不適合用")
    日記 = 交易日記()
    設 = dict(日記.get("加碼扣打") or {})
    總 = int(設.get("總次數", 0) or 0)
    已用 = list(設.get("已用", []))
    狀 = engine.季線狀態(指數K線("TAIEX", _版本))
    建議 = {"🔴": ("先別用", 綠, "加權還沒彈回季線。主委：不要在什麼都還沒彈的時候盲目去買。"),
            "🟡": ("觀察中", "#FFC24B", "剛站上季線，等觀察期過了、確認守住再用。"),
            "🟢": ("可以用一次", 紅, "站穩季線，主委說的「站穩再加碼」條件成立。"),
            "🟠": ("先別用", "#FF8A3D", "站上季線又跌回去，風險偏高；主委這時會把現金拉高。"),
            "⚪": ("照平常計畫", "#EDEDED", "沒有在季線保衛戰裡。")}
    燈 = 狀["燈"] if 狀 else "⚪"
    話, 色, 說 = 建議.get(燈, 建議["⚪"])
    剩 = max(總 - len(已用), 0)
    卡片格([卡片("剩下的扣打", f"{剩} / {總}" if 總 else "還沒設定", f"每次約 {設.get('每次金額', 0):,.0f} 元" if 總 else "先在下面設定", 青),
           卡片("季線狀態", f"{燈} {狀['狀態'] if 狀 else '—'}", f"乖離 {狀['乖離%']:+.1f}%" if 狀 else "", 色),
           卡片("現在適不適合用", 話 if 剩 or not 總 else "扣打用完了", 說 if 剩 or not 總 else "用完就不能再買，等下一波重新設定", 色)])
    with st.expander("⚙️ 設定扣打、記一次加碼"):
        with st.form("扣打設定"):
            a, b = st.columns(2)
            新總 = a.number_input("這一波最多加碼幾次", min_value=0, max_value=20, value=總, step=1)
            新額 = b.number_input("每次大約多少錢（元）", min_value=0.0, value=float(設.get("每次金額", 0) or 0), step=10000.0)
            if st.form_submit_button("儲存設定"):
                存交易日記({**日記, "加碼扣打": {**設, "總次數": int(新總), "每次金額": float(新額), "已用": 已用}})
                st.rerun()
        a, b = st.columns([3, 1])
        備 = a.text_input("這次加碼買了什麼（可空白）", key="扣打備註", placeholder="例如：2330 一張，站穩季線第 1 天")
        if b.button("✔ 用掉一次", disabled=not 剩, key="扣打用掉"):
            已用.append({"日期": f"{dt.date.today():%Y-%m-%d}", "說明": 備, "季線": f"{燈} {狀['狀態'] if 狀 else ''}"})
            存交易日記({**日記, "加碼扣打": {**設, "總次數": 總, "已用": 已用}})
            st.rerun()
        if 已用:
            表格(pd.DataFrame(已用).iloc[::-1], hide_index=True, width="stretch")
            if st.button("↩️ 重設（開始新的一波）", key="扣打重設"):
                存交易日記({**日記, "加碼扣打": {**設, "已用": []}})
                st.rerun()
    st.caption("網路評論：察覺慣性改變就先限制加碼次數（「最多只剩下禮拜最後一次」），反彈時反而收回現金。"
               "網站只是提醒，季線規則的回測在首頁「護盤」區塊；不是買賣建議。")


# ---------- 02 我的股票：庫存、自選股 ----------
我的庫存()
if 可編輯():
    加碼扣打區()
if 可編輯():
    自選股區()
else:
    st.caption("自選股要先輸入上面的密碼解鎖才會顯示。")
if 可編輯():
    關注 = tuple(sorted(set(庫存代號() or []) | {c for v in 自選股清單().values() for c in v}))
    段落("CALENDAR // 近 30 天重要日程（庫存、自選股）")
    日程 = 日程資料(關注, _版本)
    if 日程.empty:
        st.caption("近 30 天沒有庫存、自選股的法說會、除權息或大事。")
    else:
        表格(日程.assign(日期=日程["日期"].dt.strftime("%m/%d（%a）"))[["日期", "類型", "股票", "說明"]],
                     hide_index=True, width="stretch")
    警 = {c: 警示表(_版本)[c] for c in 關注 if c in 警示表(_版本)}
    if 警:
        段落("WARNING // 處置股、注意股")
        for c, t in 警.items():
            st.warning(f"{c} {市場名稱.get(c, '')}：{t}")
    st.caption("法說會：公開資訊觀測站（本月、下月）；除權息：證交所、櫃買中心預告；大事：網站整理的重要事件（有提到你的股票才列）。"
               "每天收盤摘要的 LINE 也會提醒明後天的法說會；LINE 打「行事曆」可以查未來兩週。")
