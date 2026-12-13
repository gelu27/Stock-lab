"""2026-12-13 言論查核：標普大跌隔日統計、晨報實測句、記憶體時鐘的集邦原始來源。"""
import numpy as np
import pandas as pd

import engine
import macro


def _K(收):
    return pd.DataFrame({"date": pd.bdate_range("2000-01-03", periods=len(收)), "close": 收})


def _長(漲跌, 起="2000-01-03"):
    日 = pd.bdate_range(起, periods=len(漲跌) + 1)
    價 = 100 * np.cumprod([1] + [1 + x / 100 for x in 漲跌])
    return pd.DataFrame({"^GSPC": 價}, index=日)


def test_標普大跌_沒觸發回傳None():
    漲跌 = [0.1] * 400
    assert macro.標普大跌統計(_長(漲跌), _K(np.linspace(100, 200, 401))) is None


def test_標普大跌_隔天跟跌():
    漲跌 = [0.1] * 400
    for i in (50, 120, 200, 300):
        漲跌[i] = -3.0
    漲跌[-1] = -3.0
    長 = _長(漲跌)
    台 = [100.0]
    for x in 漲跌:  # 台股同一天跟著美股前一天的報酬（日期同序，所以台股「隔天」= 下一格）
        台.append(台[-1] * (1 + (0.1 if True else x) / 100))
    for i in (50, 120, 200, 300):
        台[i + 2] = 台[i + 1] * 0.98
    r = macro.標普大跌統計(長, _K(台))
    assert r is not None and r["單日%"] < -2.5
    列 = r["表"].set_index("條件").iloc[1]
    assert int(列["次數"]) == 4 and 列["台股1日平均%"] < -1.5 and 列["台股1日上漲率%"] == 0


def test_晨報實測句():
    美 = pd.DataFrame({"原油": [80.0, 77.0]}, index=pd.to_datetime(["2026-12-10", "2026-12-11"]))
    oi = pd.DataFrame({"foreign_oi": [-90000, -100000, -96000]}, index=pd.to_datetime(["2026-12-09", "2026-12-10", "2026-12-11"]))
    句 = macro.晨報實測句(美, oi)
    assert len(句) == 2 and "77.00" in 句[0] and "-3.7%" in 句[0]
    assert "-96,000" in 句[1] and "-100,000" in 句[1]
    assert macro.晨報實測句(None, None) == []


def test_記憶體時鐘有集邦原始來源():
    t = engine.讀取記憶體時鐘()
    列 = t[t["來源"].str.contains("原始來源")]
    assert len(列) >= 1 and "收斂" in 列.iloc[0]["內容"] and "2028Q1" in str(列.iloc[0]["預估轉折"])
