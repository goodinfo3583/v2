# -*- coding: utf-8 -*-
r"""
eval_shadow_log.py (v1.0)
第二階段獨立回測腳本：讀取 shadow_log.parquet 與每日主檔／精簡表收盤價，
自動回填 T+1 / T+3 / T+5 報酬率、5日最大回撤 (MDD) 與 0.983 斷路觸發率，
並輸出「SHADOW_PASS vs FIREWALL_BLOCK vs HARD_REJECT」及各因子歸因報表。
"""

import re
import traceback
from pathlib import Path
import pandas as pd

MASTER_DIR = Path(r"C:\Users\User\Documents\GitHub\v2\data")
OUT_DIR    = Path(r"C:\Users\User\Desktop\NBLM_每日上傳")
LOG_FILE   = OUT_DIR / "shadow_log.parquet"
REPORT_CSV = OUT_DIR / "shadow_eval_detail.csv"


def to_float(v, default=None):
    if v is None or pd.isna(v):
        return default
    s = str(v).strip().replace(",", "").replace("%", "").replace("+", "")
    if s in ("", "-", "nan", "None"):
        return default
    try:
        return float(s)
    except ValueError:
        return default


def load_price_matrix(master_dir: Path, out_dir: Path) -> tuple[list[str], dict[str, dict[str, float]]]:
    """掃描全部歷史交易日收盤價，回傳 (排序日期清單, {date: {code: close}})"""
    date_to_file: dict[str, Path] = {}
    if master_dir.exists():
        for p in sorted(master_dir.glob("*master_features_AI*")):
            m = re.search(r"(20\d{6})", p.name)
            if m:
                date_to_file[m.group(1)] = p
    if out_dir.exists():
        for p in sorted(out_dir.glob("*_03_全市場個股精簡檢索表.txt")):
            m = re.search(r"(20\d{6})", p.name)
            if m and m.group(1) not in date_to_file:
                date_to_file[m.group(1)] = p

    dates = sorted(date_to_file.keys())
    price_map: dict[str, dict[str, float]] = {}

    for dt in dates:
        p = date_to_file[dt]
        df_day = pd.DataFrame()
        for enc in ("utf-8-sig", "utf-8", "cp950"):
            try:
                with open(p, "r", encoding=enc) as f:
                    first = f.readline()
                sep = "\t" if first.count("\t") > first.count(",") else ","
                df_day = pd.read_csv(
                    p, sep=sep, dtype=str, encoding=enc,
                    usecols=lambda c: c.strip() in {"stock_code", "代號", "股票代號", "成交"},
                    low_memory=False
                )
                break
            except Exception:
                continue
        if df_day.empty:
            continue
        df_day.columns = [c.strip() for c in df_day.columns]
        for col in ("代號", "股票代號"):
            if col in df_day.columns and "stock_code" not in df_day.columns:
                df_day = df_day.rename(columns={col: "stock_code"})
        if "stock_code" not in df_day.columns or "成交" not in df_day.columns:
            continue

        day_px = {}
        for _, r in df_day.iterrows():
            code = str(r["stock_code"]).strip()
            px = to_float(r["成交"])
            if code and px and px > 0:
                day_px[code] = px
        price_map[dt] = day_px

    return dates, price_map


def summarize_group(df: pd.DataFrame, col: str, title: str):
    print(f"\n{'='*76}\n📊 {title}\n{'='*76}")
    rows = []
    for key, g in df.groupby(col, dropna=False):
        r1 = g["ret_1d"].dropna()
        r3 = g["ret_3d"].dropna()
        r5 = g["ret_5d"].dropna()
        mdd = g["mdd_5d"].dropna()
        cb = g["hit_cb_5d"].dropna()
        rows.append({
            "分組": str(key),
            "樣本數": len(g),
            "T+1均報%": f"{r1.mean():+.2f}" if len(r1) else "-",
            "T+1勝率": f"{(r1 > 0).mean()*100:.1f}%" if len(r1) else "-",
            "T+3均報%": f"{r3.mean():+.2f}" if len(r3) else "-",
            "T+5均報%": f"{r5.mean():+.2f}" if len(r5) else "-",
            "T+5勝率": f"{(r5 > 0).mean()*100:.1f}%" if len(r5) else "-",
            "5D均MDD%": f"{mdd.mean():.2f}" if len(mdd) else "-",
            "觸發斷路率": f"{cb.mean()*100:.1f}%" if len(cb) else "-",
        })
    if rows:
        print(pd.DataFrame(rows).to_string(index=False))


def main():
    if not LOG_FILE.exists():
        raise FileNotFoundError(f"尚未建立快照檔：{LOG_FILE}（請先在 build_nblm_pack.py 掛載快照函式並執行至少一次）")

    df = pd.read_parquet(LOG_FILE)
    df["trade_date"] = df["trade_date"].astype(str)
    df["stock_code"] = df["stock_code"].astype(str)
    print(f"✓ 讀取 {LOG_FILE.name}：共 {len(df)} 筆（涵蓋 {df['trade_date'].nunique()} 個交易日）")

    # ======================== 上文（保留不動） ========================
    dates, price_map = load_price_matrix(MASTER_DIR, OUT_DIR)
# ======================== 替換區塊開始 ========================
    if not dates:
        raise FileNotFoundError(f"在 {MASTER_DIR} 與 {OUT_DIR} 找不到任何歷史價格檔")
    date_idx = {d: i for i, d in enumerate(dates)}
    print(f"✓ 載入歷史價格矩陣：共 {len(dates)} 個交易日（{dates[0]} ~ {dates[-1]}）")
# ======================== 替換區塊結束 ========================

    ret1_list, ret3_list, ret5_list, mdd5_list, hit_cb_list = [], [], [], [], []
    for _, r in df.iterrows():
        dt = r["trade_date"]
        code = r["stock_code"]
        entry = to_float(r["entry_close"])
        cb_px = to_float(r.get("cb_price"))
        idx = date_idx.get(dt)

        r1 = r3 = r5 = mdd5 = hit_cb = None
        if idx is not None and entry and entry > 0:
            def get_px(offset):
                if idx + offset < len(dates):
                    return price_map.get(dates[idx + offset], {}).get(code)
                return None

            p1, p3, p5 = get_px(1), get_px(3), get_px(5)
            if p1:
                r1 = round((p1 - entry) / entry * 100.0, 2)
            if p3:
                r3 = round((p3 - entry) / entry * 100.0, 2)
            if p5:
                r5 = round((p5 - entry) / entry * 100.0, 2)

# ======================== 上文（保留不動） ========================
            future_px = [p for p in (get_px(k) for k in range(1, 6)) if p is not None]
            if future_px:
                min_px = min(future_px)
# ======================== 替換區塊開始 ========================
                mdd5 = round(min(0.0, (min_px - entry) / entry * 100.0), 2)
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
                if cb_px and cb_px > 0:
                    hit_cb = bool(min_px <= cb_px)

        ret1_list.append(r1)
        ret3_list.append(r3)
        ret5_list.append(r5)
        mdd5_list.append(mdd5)
        hit_cb_list.append(hit_cb)

    df["ret_1d"] = ret1_list
    df["ret_3d"] = ret3_list
    df["ret_5d"] = ret5_list
    df["mdd_5d"] = mdd5_list
    df["hit_cb_5d"] = hit_cb_list

    # 僅統計非自選候選股（避免固定追蹤的自選股干擾選股模型統計）
# ======================== 上文（保留不動） ========================
    df_eval = df[~df["is_watchlist"]].copy()
# ======================== 替換區塊開始 ========================
    df_eval["pain_bucket"] = pd.cut(
        df_eval["max_pain_ratio"].fillna(0),
        bins=[-0.01, 0.35, 0.85, 1.5, float("inf")],
        labels=["1_<0.35x(低痛點)", "2_0.35~0.85x(中)", "3_0.85~1.5x(重倉)", "4_>=1.5x(極重倉)"],
        right=False,
    ).astype(str)
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
    summarize_group(df_eval, "group", "1. 核心驗證：影子通過組 vs 防火牆擋掉組 vs 硬排雷組")
    summarize_group(df_eval, "pain_bucket", "2. 痛點倍數因子歸因（驗證主力死守意願）")
    summarize_group(df_eval, "etf_state", "3. ETF 換股階段歸因（延續 vs 收尾 vs 斷崖）")
    summarize_group(df_eval, "has_cost_fit", "4. 短長成本貼合 因子歸因")

    df.to_csv(REPORT_CSV, index=False, encoding="utf-8-sig")
    print(f"\n✅ 已匯出完整逐筆明細：{REPORT_CSV}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
    finally:
        input("\n按 Enter 鍵關閉視窗...")
