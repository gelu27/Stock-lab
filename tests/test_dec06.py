"""2026-12-06：資料只在整個月份過期才刪（已結束月份不再重寫）、免費 AI 備援、自動抓預估 EPS。"""
import gzip

import update_data


def test_刪除過期月份_整月才刪(tmp_path, monkeypatch):
    monkeypatch.setattr(update_data, "資料夾", tmp_path)
    for 子 in ("prices", "chips"):
        for 月, 日 in (("2021-11", "20211130"), ("2021-12", "20211201"), ("2021-12", "20211206"), ("2022-01", "20220103")):
            (tmp_path / 子 / 月).mkdir(parents=True, exist_ok=True)
            with gzip.open(tmp_path / 子 / 月 / f"{日}.csv.gz", "wt") as f:
                f.write("code\n2330\n")
    (tmp_path / "monthly").mkdir()
    for 名 in ("prices_2021-10", "prices_2021-11", "prices_2021-12", "chips_2021-11", "chips_2022-01"):
        (tmp_path / "monthly" / f"{名}.parquet").write_bytes(b"x")
    update_data.刪除過期月份("2021-12")
    剩 = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert "prices/2021-12/20211201.csv.gz" in 剩          # 保留起月整月留著，不逐日刪
    assert not any("2021-11" in p or "2021-10" in p for p in 剩)
    assert "monthly/prices_2021-12.parquet" in 剩 and "monthly/chips_2022-01.parquet" in 剩
    assert not (tmp_path / "prices" / "2021-11").exists()
