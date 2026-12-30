# -*- coding: utf-8 -*-
r"""
build_nblm_pack.py (v2.2)
獨立下游封裝層：跨資料夾直讀 M0-M7 + B00大盤期權 (v2\data) + 5 份主力運算檔 (Desktop\爬蟲\data_cache)
自動輸出 3 份高密度 NotebookLM 專用戰情檔至 Desktop\NBLM_每日上傳。
v2.2 新增：老主力倒貨自動「良性換手檢核」，區分新主力接棒與倒貨流向散戶。
"""

import io
import math
import re
import traceback
from pathlib import Path
import pandas as pd

# ==========================================
# 1. 跨資料夾直讀＋日期自動對齊＋核心參數區
# ==========================================
MASTER_DIR = Path(r"C:\Users\User\Documents\GitHub\v2\data")
MICRO_DIR  = Path(r"C:\Users\User\Desktop\爬蟲\data_cache")
OUT_DIR    = Path(r"C:\Users\User\Desktop\NBLM_每日上傳")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 你的持股與必盯觀察名單（無論是否通過預篩，一定會生成完整戰情卡）
WATCHLIST = ["00679B", "1229", "2851", "3596", "6285", "6414", "6526", "8926", "00652"]

# 預篩參數
TOP_N_CANDIDATES = 50        # 戰情卡最多產出幾檔精銳候選股（不含 WATCHLIST）
MIN_TURNOVER_WAN = 1500      # 全市場精簡表最低日成交額門檻（萬元）
B00_HISTORY_DAYS = 15        # 大盤與期權歷史總表保留近幾個交易日

# 老主力倒貨「良性換手」檢核門檻
HANDOFF_MIN_ABSORB_RATIO = 1.5   # 新主力 1D/5D 承接張數須 ≥ 老主力倒貨張數的倍數
HANDOFF_MAX_DAYTRADE_PCT = 40.0  # 排除隔日沖假接盤上限 (%)
HANDOFF_MAX_DUMPERS      = 2     # Top5 倒貨老主力上限（≥3 家視為集體出貨）
# ======================== 上文（保留不動） ========================
HANDOFF_MAX_PLEDGE_PCT   = 50.0  # 董監質押比紅線 (%)，達標禁止豁免

# ======================== 新增區塊開始 ========================
# 同分點「底倉厚利／洗盤空間」檢核門檻（純風險提示，不動評分）
CUSHION_DEEP_RATIO      = 3.0   # 情境1：底倉(20D/60D)張數 ≥ 短線張數倍數
CUSHION_DEEP_GAP_PCT    = 5.0   # 情境1：短線均價高於底倉均價門檻 (%)
CUSHION_WIDE_PROFIT_PCT = 15.0  # 情境2：收盤高於重倉底倉均價門檻 (%)
CUSHION_WIDE_GAP_PCT    = 8.0   # 情境2：短線均價高於重倉底倉均價門檻 (%)
# ======================== 新增區塊結束 ========================
# ======================== [v2.3 第一階段] 新增參數開始 ========================
# 1. 斥資金額真金門檻（過濾縮量假集中）
CAP_MIN_1D_YI          = 0.30   # 1D 主力淨買斥資門檻 (億)
CAP_MIN_5D_YI          = 1.00   # 5D 主力淨買斥資門檻 (億)

# 2. ETF 換股盤與投信收尾警戒門檻
ETF_HIST_LOOKBACK      = 5      # 回溯幾個交易日讀取投信/外資歷史
ETF_TRUST_MIN_LOTS     = 1000   # 單日投信大量買超門檻 (張)
ETF_TAIL_DROP_RATIO    = 0.75   # 投信單日買超 < 前3日均 75% 觸發收尾警戒
ETF_EXEC_HQ_BROKERS    = {      # 常見被動型 ETF 執行總公司分點（排除區域隔日沖分點）
    "元大", "凱基", "群益", "統一", "國泰綜合", "富邦",
    "永豐金", "華南永昌", "中國信託", "兆豐", "大和國泰", "第一金證", "第一金證券"
}
# ================================================
# 3. Python 預算動態防守與斷路參數
DYNAMIC_BIAS20_TRIGGER = 12.0   # 20MA 正乖離 ≥ 12% 強制升檔守 5MA
CIRCUIT_BREAKER_MULT   = 0.983  # 盤中 50% 緊急斷路乘數
# ======================== [v2.3 第一階段] 新增參數結束 ========================

# ======================== [v2.4 第二階段] 影子快照參數開始 ========================
SHADOW_LOG_FILE       = OUT_DIR / "shadow_log.parquet"
SHADOW_MIN_PAIN_RATIO = 0.85   # 影子名單最低分點痛點倍數門檻
SHADOW_MAX_DAYTRADE   = 25.0   # 影子名單隔日沖上限 (%)
SHADOW_MAX_BIAS20     = 20.0   # 影子名單 20MA 正乖離上限 (%)
# ======================== [v2.4 第二階段] 影子快照參數結束 ========================

# ================================================
# 指標基準 ETF（固定列進資金風向儀表板細部清單）
# ======================== 上文（保留不動） ========================
BENCHMARK_ETFS = [
    "0050", "006208", "00631L", "00675L", "00632R", "00676R",
    "00679B", "00687B", "00680L", "00937B", "00720B", "00751B",
    "0056", "00878", "00919", "00929",
    "0052", "00881", "00891", "00830", "00757", "00708L", "00652"
]
# ======================== 替換區塊結束 ========================


# ======================== 替換區塊開始 ========================
def _extract_date_key(path: Path) -> str:
    m_iso = re.search(r"(20\d{2})-(\d{2})-(\d{2})", path.name)
    if m_iso:
        return "".join(m_iso.groups())
    m_8 = re.search(r"(20\d{6})", path.name)
    return m_8.group(1) if m_8 else "00000000"


def find_latest_file(folders: list[Path], pattern: str) -> Path:
    for folder in folders:
        if folder.exists():
            matches = sorted(folder.glob(pattern), key=lambda p: (_extract_date_key(p), p.name))
            if matches:
                return matches[-1]
    return folders[0] / f"__NOT_FOUND__{pattern}"


def find_micro_by_date(folder: Path, iso_date: str, keyword: str) -> Path:
    exact = sorted(folder.glob(f"*{iso_date}*{keyword}*"), key=lambda p: (_extract_date_key(p), p.name))
    if exact:
        return exact[-1]
    fallback = sorted(folder.glob(f"*{keyword}*"), key=lambda p: (_extract_date_key(p), p.name))
    if fallback:
        print(f"⚠️ [日期落差警告] 找不到 {iso_date} 的「{keyword}」，暫以舊檔代替：{fallback[-1].name}")
        return fallback[-1]
    print(f"⚠️ [缺檔警告] {folder} 中找不到任何「{keyword}」檔案")
    return folder / f"__NOT_FOUND__{keyword}"


MASTER_FILE = find_latest_file([MASTER_DIR], "*master_features_AI*")

_m = re.search(r"(\d{8})", MASTER_FILE.name)
TRADE_DATE = _m.group(1) if _m else "LATEST"
ISO_DATE   = f"{TRADE_DATE[:4]}-{TRADE_DATE[4:6]}-{TRADE_DATE[6:8]}" if len(TRADE_DATE) == 8 else ""

# 優先對齊同交易日的 B00 檔案，找不到再退回最新檔
B00_FILE = find_latest_file([MASTER_DIR, MICRO_DIR], f"*{TRADE_DATE}*B00*大盤與期權*")
if not B00_FILE.exists():
    B00_FILE = find_latest_file([MASTER_DIR, MICRO_DIR], "*B00*大盤與期權*")
# ======================== 替換區塊結束 ========================

# ======================== 下文（保留不動） ========================
MOMENTUM_FILE   = find_micro_by_date(MICRO_DIR, ISO_DATE, "momentum_latest_NBLM")
TOFU_FILE       = find_micro_by_date(MICRO_DIR, ISO_DATE, "scan_依股價乖離率吃豆腐排行_NBLM")
MULTI_SCAN_FILE = find_micro_by_date(MICRO_DIR, ISO_DATE, "scan_多期程主力買超統計_NBLM")
TOP15_FILE      = find_micro_by_date(MICRO_DIR, ISO_DATE, "NBLM_Top15分點矩陣")
TRENDS_FILE     = find_micro_by_date(MICRO_DIR, ISO_DATE, "stock_trends_master_NBLM")


# ==========================================
# 2. 基礎工具函式
# ==========================================
def safe_read_table(path: Path, label: str = "") -> pd.DataFrame:
    if not path.exists():
        print(f"[跳過] 找不到檔案：{path.name}")
        return pd.DataFrame()

    for enc in ("utf-8-sig", "utf-8", "cp950"):
        try:
            with open(path, "r", encoding=enc) as f:
                first_line = f.readline()
            sep = "\t" if first_line.count("\t") > first_line.count(",") else ","
            df = pd.read_csv(path, sep=sep, dtype=str, encoding=enc, low_memory=False)
            df.columns = [c.strip() for c in df.columns]

            code_matched = False
            for col in ["stock_code", "代號", "股票代號", "證券代號", "code", "Code"]:
                if col in df.columns:
                    df = df.rename(columns={col: "stock_code"})
                    df["stock_code"] = df["stock_code"].fillna("").astype(str).str.strip()
                    code_matched = True
                    break

            tag = f"【{label}】" if label else ""
            if code_matched:
                print(f"  ✓ 讀取{tag} {path.name}：{len(df):,} 列 × {len(df.columns)} 欄")
            else:
                print(f"  ⚠️ 讀取{tag} {path.name}：未偵測到代號欄（前5欄：{list(df.columns[:5])}）")
            return df
        except UnicodeDecodeError:
            continue
        except Exception as e:
            print(f"  ⚠️ 讀取 {path.name} 失敗：{e}")
            return pd.DataFrame()
    return pd.DataFrame()


def read_text_auto(path: Path) -> str:
    if not path.exists():
        return ""
    for enc in ("utf-8-sig", "utf-8", "cp950"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return ""


def to_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(
        series.fillna("").astype(str).str.replace(",", "", regex=False).str.replace("%", "", regex=False),
        errors="coerce"
    )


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


def get_clean(row, col: str, default: str = "-") -> str:
    if col not in row.index:
        return default
    v = row[col]
    if pd.isna(v):
        return default
    s = str(v).strip()
    return default if s in ("", "nan", "None") else s


def esc_md(text: str) -> str:
    return str(text).replace("|", "／").strip()


def fmt_val(v, suffix: str = "", decimals: int = 2, default: str = "-") -> str:
    if pd.isna(v) or str(v).strip() in ("", "-", "nan", "None"):
        return default
    try:
        num = float(str(v).replace(",", ""))
        if decimals == 0:
            return f"{num:,.0f}{suffix}"
        return f"{num:,.{decimals}f}{suffix}"
    except ValueError:
        return str(v).strip()


# ======================== 上文（保留不動） ========================
def valid_str(v) -> bool:
    if pd.isna(v):
        return False
    s = str(v).strip()
    return s not in (
        "", "-", "nan", "None",
        "⚪ 榜外/無資料", "⚪ 榜外無動靜", "⚪ 無明顯軌跡", "⚪ 無連續動作", "⚪ 無鉅額交易"
    )

# ======================== 新增區塊開始 ========================
def fmt_signed_pct(v, decimals: int = 2, default: str = "-") -> str:
    if pd.isna(v) or str(v).strip() in ("", "-", "nan", "None"):
        return default
    try:
        num = float(str(v).replace(",", "").replace("%", "").strip())
        if num == 0:
            return f"0.{'0' * decimals}%" if decimals > 0 else "0%"
        return f"{num:+,.{decimals}f}%"
    except ValueError:
        return str(v).strip()


def get_daytrade_pct(df_mom: pd.DataFrame, code: str):
    if df_mom.empty or "stock_code" not in df_mom.columns or "隔日沖污染度(%)" not in df_mom.columns:
        return None
    sub = df_mom[df_mom["stock_code"] == code]
    if sub.empty:
        return None
    raw = str(sub.iloc[0].get("隔日沖污染度(%)", "")).replace(",", "").replace("%", "").strip()
    try:
        return float(raw)
    except ValueError:
        return None


# ======================== 替換區塊開始 ========================
def eval_vol_warmup_chip_flag(row, daytrade_pct=None) -> str:
    """純觀察防偽註記：僅對 B0_量能升溫狀態 != '-' 的標的檢核籌碼疑慮"""
    st = get_clean(row, "B0_量能升溫狀態", "-")
    if not valid_str(st):
        return "-"

    risks = []
    b1_neg = get_clean(row, "B1_負向上榜區塊", "")
    if all(k in b1_neg for k in ("5日衰退", "20日衰退", "60日衰退", "120日衰退")):
        risks.append("B1全期衰退")
    if get_clean(row, "B4_套牢_融資大增", "") == "✔️":
        risks.append("套牢:融資大增")

    has_dt = daytrade_pct is not None and pd.notna(daytrade_pct)
    if has_dt and daytrade_pct > HANDOFF_MAX_DAYTRADE_PCT:
        risks.append(f"隔日沖{daytrade_pct:.1f}%")

    if risks:
        return f"⚠️疑假升溫({'、'.join(risks)})"
    if ("轉弱" in st) or ("縮量整理" in st):
        return "⚠️整理/轉弱待觀察"
    return "✅未見全衰/融資套牢/隔日沖" if has_dt else "✅未見全衰/融資套牢"
# ======================== 替換區塊結束 ========================
# ======================== 新增區塊結束 ========================


# ==========================================
# 3. 模組 A：B00 大盤期權解析 ＋ ETF/債券資金風向儀表板
# ==========================================
def parse_b00_to_markdown(b00_path: Path, hist_days: int = B00_HISTORY_DAYS) -> list[str]:
    """解析 B00_大盤與期權宏觀趨勢_NBLM.txt 的三個 TSV 區塊並轉為乾淨 Markdown 表格"""
    raw = read_text_auto(b00_path)
    if not raw:
        print(f"  ⚠️ 找不到或無法讀取 B00 期權檔：{b00_path.name}（將只輸出 ETF 資金風向）")
        return []

    print(f"  ✓ 讀取【B00大盤期權】 {b00_path.name}（自動併入 01 號儀表板）")
    sections = []
    cur_title = None
    cur_lines = []
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("## "):
            if cur_title:
                sections.append((cur_title, cur_lines))
            cur_title = s
            cur_lines = []
        elif cur_title and "\t" in line:
            cur_lines.append(line.rstrip("\r\n"))
    if cur_title:
        sections.append((cur_title, cur_lines))

    md_lines = []
    for title, tsv_lines in sections:
        if not tsv_lines:
            continue
        df = pd.read_csv(io.StringIO("\n".join(tsv_lines)), sep="\t", dtype=str).fillna("")
        df.columns = [c.strip() for c in df.columns]
        for c in df.columns:
            df[c] = df[c].str.strip()

        if "一、" in title:
            df = df.head(hist_days)
            df = df.loc[:, (df != "").any(axis=0)]
            md_lines.append(f"## 一、大盤指數、資券、期貨與選擇權 PC 比近 {len(df)} 日歷史總表")
            md_lines.append("")
        elif "二、" in title:
            num_cols = df.columns[2:]
            mask_nonzero = df[num_cols].apply(
                lambda r: any(v not in ("", "0", "0.0", "-0.0") for v in r), axis=1
            )
            df = df[mask_nonzero]
            md_lines.append("## 二、最新交易日三大法人期貨各商品部位明細")
            md_lines.append("")
        elif "三、" in title:
            md_lines.append("## 三、最新交易日臺指選擇權近端莊家支撐與壓力 Top 5 明細")
            md_lines.append("")
            md_lines.append(
                "> ⚠️ **莊家牆判讀護欄**：若近端合約（如週五 `F` 或週三 `W`）最後成交價接近歸零（跌幅達 `-90%` 以上），"
                "代表該合約已於盤中結算，研判下一個交易日攻防位階時，應優先以**尚未結算之次近端週選（如 `W2`）與月選**之 Call/Put 莊家牆為準。"
            )
            md_lines.append("")
        else:
            md_lines.append(title)
            md_lines.append("")

        md_lines.append("| " + " | ".join(df.columns) + " |")
        md_lines.append("| " + " | ".join([":---"] * len(df.columns)) + " |")
        for _, r in df.iterrows():
            vals = [esc_md(r[c]) or "-" for c in df.columns]
            md_lines.append("| " + " | ".join(vals) + " |")
        md_lines.append("")

    return md_lines


def classify_etf(code: str, name: str) -> str:
    code = str(code or "")
    name = str(name or "")
    if code.startswith("02"):
        return "8. 其他台股/主動型ETF與ETN"
    if code in {"0050", "006208", "00631L", "00675L", "00685L", "00663L", "00632R", "00676R", "006204", "006203", "00922", "00923"}:
        return "1. 大盤市值與槓反"
    if code.endswith("B") or "債" in name:
        if any(k in name for k in ["美債", "公債", "主權債"]):
            return "2. 美債與主權公債"
        return "3. 投等債與公司/金融債"
    if code.endswith(("U", "L", "R")) and any(k in name for k in ["黃金", "白銀", "石油", "原油", "布蘭特", "銅", "黃豆", "美元", "日圓"]):
        return "6. 原物料與匯率避險"
    if any(k in name for k in ["高股息", "高息", "優息", "息收", "股利"]):
        return "4. 高股息內資池"
    if any(k in name for k in ["半導體", "晶圓", "科技", "AI", "5G", "電動車", "綠能", "資安", "太空", "通訊", "生技", "機器人"]):
        return "5. 科技與主題板塊"
    if any(k in name for k in ["美國", "美股", "北美", "S&P", "NASDAQ", "道瓊", "FANG", "日本", "日經", "中國", "陸股", "A50", "滬深", "上証", "深証", "深100", "恒生", "香港", "印度", "歐洲", "越南", "全球", "新興", "日韓", "亞洲"]):
        return "7. 海外市場與區域"
    return "8. 其他台股/主動型ETF與ETN"


def build_etf_macro_dashboard(df_etf: pd.DataFrame, b00_path: Path, out_path: Path):
    df = df_etf.copy()
    df["stock_name"] = df["stock_name"].fillna("")
    df["pool"] = [classify_etf(c, n) for c, n in zip(df["stock_code"], df["stock_name"])]
    df["_chg"] = to_num(df["漲跌幅"])
    df["_amt_yi"] = to_num(df["今日成交額(萬)"]).fillna(0) / 10000.0
    df["_inst_yi"] = to_num(df["B1_1日法人金額(萬)"]).fillna(0) / 10000.0
    df["_burst5"] = to_num(df["5日爆發倍數"]).fillna(0)

    lines = [
        f"# 🌐 {ISO_DATE or TRADE_DATE} 台股大盤期權攻防位階與 ETF／債券資金風向儀表板",
        "",
        "> 本檔已整合「B00 大盤指數、資券、三大法人期貨、選擇權莊家牆」與「全市場 `00`/`02` ETF、債券資金流向」，供 NBLM 單檔一站完成宏觀位階與風險水位判讀。",
        ""
    ]

    # 前半段：併入 B00 大盤與期權三張表
    b00_md = parse_b00_to_markdown(b00_path, hist_days=B00_HISTORY_DAYS)
    has_b00 = bool(b00_md)
    if has_b00:
        lines.extend(b00_md)
        lines.append("---")
        lines.append("")

    sec_offset = ["四", "五", "六"] if has_b00 else ["一", "二", "三"]

    # 後半段：ETF 與債券資金風向池
    lines += [
        f"## {sec_offset[0]}、ETF 與債券資金風向池總覽",
        "",
        "| 資金風向池 | 檔數 | 上漲家數比 | 平均漲跌幅(%) | 總成交額(億) | 法人單日合計(億) | 代表成交領頭標的 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :--- |"
    ]

    for pool, grp in df.groupby("pool"):
        cnt = len(grp)
        up_cnt = int((grp["_chg"] > 0).sum())
        avg_chg = grp["_chg"].mean()
        avg_chg_str = f"{avg_chg:+.2f}%" if pd.notna(avg_chg) else "-"
        sum_amt = grp["_amt_yi"].sum()
        sum_inst = grp["_inst_yi"].sum()
        top_reps = grp.sort_values("_amt_yi", ascending=False).head(2)
        rep_str = "、".join([f"{r['stock_code']}{r['stock_name']}({get_clean(r, '漲跌幅')}%)" for _, r in top_reps.iterrows()])
        lines.append(
            f"| {pool} | {cnt} | {up_cnt}/{cnt} | {avg_chg_str} | {sum_amt:,.1f} | {sum_inst:+.2f} | {esc_md(rep_str)} |"
        )

    lines += [
        "",
        f"## {sec_offset[1]}、核心基準 ETF 與債券籌碼細表",
        "",
        "| 代號 | 名稱 | 收盤 | 漲跌% | 成交額(億) | 量價與相對強弱 | 法人合計(張) | 法人/信用關鍵訊號 |",
        "| :--- | :--- | :---: | :---: | :---: | :--- | :---: | :--- |"
    ]
    df_bench = df[df["stock_code"].isin(BENCHMARK_ETFS)].copy()
    df_bench["_order"] = df_bench["stock_code"].apply(lambda x: BENCHMARK_ETFS.index(x))
    for _, r in df_bench.sort_values("_order").iterrows():
        signals = [
            get_clean(r, "B1_法人軌跡動態", ""),
            get_clean(r, "B2_三大法人成交動態", ""),
            get_clean(r, "B4_融資動態", ""),
            get_clean(r, "B4_借券賣出動態", "")
        ]
        sig_str = "；".join([esc_md(s) for s in signals if valid_str(s)]) or "-"
        vp_str = f"{esc_md(get_clean(r, 'B0_量價狀態'))} / {esc_md(get_clean(r, 'B0_相對大盤強弱'))}"
        lines.append(
            f"| {r['stock_code']} | {esc_md(r['stock_name'])} | {get_clean(r, '成交')} | {get_clean(r, '漲跌幅')}% | "
            f"{r['_amt_yi']:.2f} | {vp_str} | {get_clean(r, 'B1_合計買賣超張數', '0')} | {sig_str} |"
        )

    df_alert = df[
        (df["_amt_yi"] >= 0.5) &
        ((df["_burst5"] >= 2.0) | (df["_chg"] >= 2.0))
    ].sort_values(["_chg", "_burst5"], ascending=False).head(12)

    if not df_alert.empty:
        lines += [
            "",
            f"## {sec_offset[2]}、主題與異動 ETF 爆量雷達（成交額 ≥ 5,000萬 且 5D爆量 ≥ 2倍 或 漲幅 ≥ 2%）",
            ""
        ]
        for _, r in df_alert.iterrows():
            lines.append(
                f"- **{r['stock_code']} {r['stock_name']}**：收 `{get_clean(r, '成交')}` (`{get_clean(r, '漲跌幅')}%`)｜"
                f"成交額 `{fmt_val(r['今日成交額(萬)'], '萬', 0)}`（5D爆發 `{get_clean(r, '5日爆發倍數')}x`）｜"
                f"{get_clean(r, 'B0_量價狀態')}｜法人 `{get_clean(r, 'B1_合計買賣超張數', '0')}張`｜"
                f"大戶1千張週增減 `{get_clean(r, 'B5_1千_當週增減(%)')}%`"
            )

    out_path.write_text("\n".join(lines), encoding="utf-8")
    b00_tag = "含 B00 大盤期權＋" if has_b00 else ""
    print(f"[完成] {out_path.name}（{b00_tag}{len(df)} 檔 ETF/債券/ETN）")


# ==========================================
# 4. 模組 B：個股預篩漏鬥＋高密度全維度戰情卡 (.md)
# ==========================================
def score_and_select_stocks(df_stk: pd.DataFrame, df_mom: pd.DataFrame, df_tofu: pd.DataFrame) -> pd.DataFrame:
    df = df_stk.copy()
    df["_amt"] = to_num(df["今日成交額(萬)"]).fillna(0)
    df["_chg"] = to_num(df["漲跌幅"]).fillna(0)
    df["_score"] = 0.0
    tags_list = []

    mom_codes = set(df_mom["stock_code"]) if not df_mom.empty and "stock_code" in df_mom.columns else set()
    tofu_codes = set(df_tofu["stock_code"]) if not df_tofu.empty and "stock_code" in df_tofu.columns else set()

    for idx, r in df.iterrows():
        s = 0.0
        tags = []
        code = r["stock_code"]

        if code in WATCHLIST:
            tags.append("⭐自選持股")

        b0_sp = get_clean(r, "B0_特殊型態", "")
        if "昨強今急縮" in b0_sp:
            s += 25; tags.append("🕵️昨強今急縮")
        if "極致窒息量" in b0_sp:
            s += 20; tags.append("💤極致窒息量")
        if "逆勢收紅" in get_clean(r, "B0_相對大盤強弱", "") and r["_amt"] >= 5000:
            s += 15; tags.append("👑逆勢抗跌")
        if "資金湧入" in get_clean(r, "資金延續趨勢", ""):
            s += 10

        b1_up = get_clean(r, "B1_正向上榜區塊", "")
        if b1_up:
            periods = [p for p in b1_up.split(",") if p.strip()]
            s += len(periods) * 8
            if len(periods) >= 3:
                tags.append(f"🏛️法人{len(periods)}期程鎖碼")

        if get_clean(r, "B5_大戶共振_雙增", "") == "✔️":
            s += 25; tags.append("🐳大戶雙增")
        if "市場現貨吸籌" in get_clean(r, "B5_1千_異動性質", ""):
            s += 10
        b5_wk = get_clean(r, "B5_1千週動態", "")
        if "劇增" in b5_wk or "大增" in b5_wk:
            s += 15; tags.append("🚀千張大戶急吸")

        squeeze_cnt = sum(
            1 for col in ["B4_軋空_融資大減", "B4_軋空_借券回補", "B4_軋空_融券大增"]
            if get_clean(r, col, "") == "✔️"
        )
        if squeeze_cnt >= 2:
            s += 20; tags.append("🔥軋空雙訊號")

        if "強勢站上" in get_clean(r, "B6_防守價位狀態", ""):
            s += 15; tags.append("🧱鉅額強勢站上")

        if code in tofu_codes:
            s += 12; tags.append("🎯吃豆腐上榜")
        if code in mom_codes:
            s += 5

        if r["_amt"] < MIN_TURNOVER_WAN and code not in WATCHLIST:
            s -= 50

        df.at[idx, "_score"] = s
        tags_list.append(" / ".join(tags) if tags else "一般候選")

    df["_tags"] = tags_list

    df_watch = df[df["stock_code"].isin(WATCHLIST)]
    df_rest = df[~df["stock_code"].isin(WATCHLIST)].sort_values(["_score", "_amt"], ascending=False).head(TOP_N_CANDIDATES)
    return pd.concat([df_watch, df_rest], ignore_index=True)


def fmt_momentum(df_mom: pd.DataFrame, code: str) -> str:
    if df_mom.empty or "stock_code" not in df_mom.columns:
        return ""
    sub = df_mom[df_mom["stock_code"] == code]
    if sub.empty:
        return ""
    r = sub.iloc[0]
    parts = [
        f"集中度(1/5/10/20/60D) `{get_clean(r, '1d_conc')}% / {get_clean(r, '5d_conc')}% / {get_clean(r, '10d_conc')}% / {get_clean(r, '20d_conc')}% / {get_clean(r, '60d_conc')}%`",
        f"斜率Δ(1/5/20D) `{get_clean(r, '單日Δ')} / {get_clean(r, '5日Δ')} / {get_clean(r, '20日Δ')}`",
        f"主力淨買(1/5/20D) `{fmt_val(r.get('net_buy'), '張', 0)} / {fmt_val(r.get('5d_net'), '張', 0)} / {fmt_val(r.get('20d_net'), '張', 0)}`",
        f"家數差 `{get_clean(r, '買賣家數差')}`",
        f"隔日沖污染 `{get_clean(r, '隔日沖污染度(%)')}%`"
    ]
    if valid_str(r.get("今日上榜期程")):
        parts.append(f"上榜 `{get_clean(r, '今日上榜期程')}`")
    if valid_str(r.get("最新動態")):
        parts.append(f"診斷 `{get_clean(r, '最新動態')}`")
    return "｜".join(parts)


def fmt_tofu(df_tofu: pd.DataFrame, code: str) -> str:
    if df_tofu.empty or "stock_code" not in df_tofu.columns:
        return ""
    sub = df_tofu[df_tofu["stock_code"] == code]
    if sub.empty:
        return ""
    items = []
    base_diag = ""
    for _, r in sub.iterrows():
        p = get_clean(r, "統計期程")
        b = get_clean(r, "最大主力分點")
        cost = get_clean(r, "主力成本")
        bias = get_clean(r, "乖離率(%)")
        lots = fmt_val(r.get("主力囤貨(張)"), "張", 0)
        ratio = get_clean(r, "成交比重(%)")
        st = get_clean(r, "吃豆腐動態")
        items.append(f"**{p}**({b} 均`{cost}`/乖離`{bias}%`/{lots}/佔`{ratio}%`/{st})")
        if not base_diag and valid_str(r.get("雙層底倉診斷")):
            base_diag = get_clean(r, "雙層底倉診斷")
    res = " ； ".join(items)
    if base_diag:
        res += f" ｜ **雙層底倉**：`{base_diag}`"
    return res


def fmt_multi_scan(df_scan: pd.DataFrame, code: str) -> str:
    if df_scan.empty or "stock_code" not in df_scan.columns:
        return ""
    sub = df_scan[df_scan["stock_code"] == code]
    if sub.empty:
        return ""
    items = []
    for _, r in sub.iterrows():
        p = get_clean(r, "統計期程")
        rk = get_clean(r, "市場排名")
        drk = get_clean(r, "△市場排名")
        streak = get_clean(r, "主力連買動態")
        avgp = get_clean(r, "期程均價")
        amt = get_clean(r, "斥資(億)")
        items.append(f"**{p}**(#{rk} {drk}｜{streak}｜均`{avgp}`/斥資`{amt}億`)")
    return " ； ".join(items)


def fmt_top15(df_top15: pd.DataFrame, code: str, max_brokers: int = 5) -> str:
    if df_top15.empty or "stock_code" not in df_top15.columns:
        return ""
    sub = df_top15[df_top15["stock_code"] == code].head(max_brokers)
    if sub.empty:
        return ""
    items = []
    for _, r in sub.iterrows():
        bn = get_clean(r, "broker_name")
        dyn = get_clean(r, "分點動態", "")
        slope = get_clean(r, "5D鎖碼斜率(%)")
        tag = f"{dyn}/斜率{slope}%" if valid_str(dyn) else f"斜率{slope}%"
        d1 = f"1D:{get_clean(r, '1日(張)')}張(均{get_clean(r, '1日均價')})"
        d5 = f"5D:{get_clean(r, '5日(張)')}張(均{get_clean(r, '5日均價')})"
        d20 = f"20D:{get_clean(r, '20日(張)')}張(均{get_clean(r, '20日均價')})"
        d60 = f"60D:{get_clean(r, '60日(張)')}張(均{get_clean(r, '60日均價')})"
        items.append(f"**{bn}**[{tag}] {d1} / {d5} / {d20} / {d60}")
    return " ； ".join(items)


def evaluate_old_broker_handoff(
    stk_row: pd.Series,
    df_mom: pd.DataFrame,
    df_top15: pd.DataFrame,
    code: str,
    max_brokers: int = 5
) -> str:
    """
    當 Top5 分點出現「老主力倒貨」時，自動交叉檢核是否由新主力良性換手承接，
    或籌碼實質流向散戶／多老主力集體撤退。未出現老主力倒貨時回傳空字串。
    """
    if df_top15.empty or "stock_code" not in df_top15.columns:
        return ""
    sub_top5 = df_top15[df_top15["stock_code"] == code].head(max_brokers)
    if sub_top5.empty:
        return ""

    dumpers = []
    non_dumpers = []
    for _, br in sub_top5.iterrows():
        dyn = get_clean(br, "分點動態", "")
        if "老主力倒貨" in dyn:
            dumpers.append(br)
        else:
            non_dumpers.append(br)

    if not dumpers:
        return ""

    dumper_names = [get_clean(b, "broker_name") for b in dumpers]
    dump_1d = sum(abs(min(0.0, to_float(b.get("1日(張)"), 0.0))) for b in dumpers)
    dump_5d = sum(abs(min(0.0, to_float(b.get("5日(張)"), 0.0))) for b in dumpers)

    absorb_1d = sum(max(0.0, to_float(b.get("1日(張)"), 0.0)) for b in non_dumpers)
    absorb_5d = sum(max(0.0, to_float(b.get("5日(張)"), 0.0)) for b in non_dumpers)

    # 挑出主要承接分點名稱（優先列出急吞鎖碼與買超張數最大者）
    buyers = []
    for b in non_dumpers:
        n1 = max(0.0, to_float(b.get("1日(張)"), 0.0))
        n5 = max(0.0, to_float(b.get("5日(張)"), 0.0))
        if n1 > 0 or n5 > 0:
            is_rush = 1 if "急吞鎖碼" in get_clean(b, "分點動態", "") else 0
            buyers.append((is_rush, n5 + n1, get_clean(b, "broker_name")))
    buyers.sort(key=lambda x: (x[0], x[1]), reverse=True)
    buyer_names = [x[2] for x in buyers[:3]]

    # 讀取動能集中度與隔日沖欄位
    conc_1d = conc_5d = broker_diff = daytrade = None
    if not df_mom.empty and "stock_code" in df_mom.columns:
        sub_mom = df_mom[df_mom["stock_code"] == code]
        if not sub_mom.empty:
            mr = sub_mom.iloc[0]
            conc_1d = to_float(mr.get("1d_conc"))
            conc_5d = to_float(mr.get("5d_conc"))
            broker_diff = to_float(mr.get("買賣家數差"))
            daytrade = to_float(mr.get("隔日沖污染度(%)"))

    # ======================== 上文（保留不動） ========================
    close_px = to_float(stk_row.get("成交"))
    chg_pct = to_float(stk_row.get("漲跌幅"))
    ma5_px = to_float(stk_row.get("5日均價"))
    margin_dyn = get_clean(stk_row, "B4_融資動態", "")
    # ======================== 新增讀取 B7 欄位 ========================
    pledge_pct = to_float(stk_row.get("B7_最新質押比(%)"))
    pledge_dyn = get_clean(stk_row, "B7_質押動態", "")
    dir_dyn = get_clean(stk_row, "B7_董監持股動態", "")

    reasons = []

    # 條件 1：避免 3 家以上老主力集體撤退
    if len(dumpers) > HANDOFF_MAX_DUMPERS:
        reasons.append(f"多老主力集體撤退({len(dumpers)}家)")

    # 條件 2：確認籌碼集中、未流向散戶
    if conc_1d is None:
        reasons.append("1D集中度無資料")
    elif conc_1d <= 0:
        reasons.append(f"1D集中度({conc_1d:.2f}%)≤0")

    if conc_5d is None:
        reasons.append("5D集中度無資料")
    elif conc_5d <= 0:
        reasons.append(f"5D集中度({conc_5d:.2f}%)≤0")

    if broker_diff is None:
        reasons.append("家數差無資料")
    elif broker_diff >= 0:
        reasons.append(f"家數差({broker_diff:+.0f})≥0流向散戶")

    # 條件 3：新主力 1D 與 5D 承接張數須 ≥ 老主力倒貨 1.5 倍
    ratio_1d = (absorb_1d / dump_1d) if dump_1d > 0 else (float("inf") if absorb_1d > 0 else 0.0)
    ratio_5d = (absorb_5d / dump_5d) if dump_5d > 0 else (float("inf") if absorb_5d > 0 else 0.0)

    if absorb_1d <= 0 and absorb_5d <= 0:
        reasons.append("無新主力正買超承接")
    else:
        if dump_1d > 0 and absorb_1d < dump_1d * HANDOFF_MIN_ABSORB_RATIO:
            reasons.append(f"1D承接比({ratio_1d:.2f}x)<{HANDOFF_MIN_ABSORB_RATIO}x")
        if dump_5d > 0 and absorb_5d < dump_5d * HANDOFF_MIN_ABSORB_RATIO:
            reasons.append(f"5D承接比({ratio_5d:.2f}x)<{HANDOFF_MIN_ABSORB_RATIO}x")

    # 條件 4：排除隔日沖假接盤與散戶融資暴衝
    if daytrade is None:
        reasons.append("隔日沖無資料")
    elif daytrade > HANDOFF_MAX_DAYTRADE_PCT:
        reasons.append(f"隔日沖({daytrade:.1f}%)>{HANDOFF_MAX_DAYTRADE_PCT:.0f}%")

    if "散戶大舉進場" in margin_dyn:
        reasons.append("融資散戶大舉進場")

    # ======================== 上文（保留不動） ========================
    # 條件 5：當日收紅或守穩 5MA
    price_ok = (
        (chg_pct is not None and chg_pct >= 0) or
        (close_px is not None and ma5_px is not None and close_px >= ma5_px)
    )
    if not price_ok:
        reasons.append("收黑且破5MA")

    # ======================== 新增條件 6 開始 ========================
    # 條件 6：B7 質押與董監紅線護欄（高質押、質押暴增、董監大減一律禁止豁免）
    if pledge_pct is not None and pledge_pct >= HANDOFF_MAX_PLEDGE_PCT:
        reasons.append(f"質押比過高({pledge_pct:.1f}%)≥{HANDOFF_MAX_PLEDGE_PCT:.0f}%")
    if "暴增" in pledge_dyn:
        reasons.append("質押暴增")
    if "大減" in dir_dyn:
        reasons.append("董監持股大減")
    # ======================== 新增條件 6 結束 ========================

    r1_str = f"{ratio_1d:.1f}x" if ratio_1d != float("inf") else "∞"
    r5_str = f"{ratio_5d:.1f}x" if ratio_5d != float("inf") else "∞"
    dump_str = f"倒貨[{'/'.join(dumper_names)} 1D:-{dump_1d:,.0f}/5D:-{dump_5d:,.0f}張]"
    buyer_lbl = f"{'/'.join(buyer_names)} " if buyer_names else ""
    absorb_str = f"承接[{buyer_lbl}1D:+{absorb_1d:,.0f}/5D:+{absorb_5d:,.0f}張｜比值 {r1_str}/{r5_str}]"

    if not reasons:
        return f"`🔄 主力良性換手 (豁免觀察)`｜{dump_str} vs {absorb_str}｜籌碼集中未流向散戶＋隔日沖≤{HANDOFF_MAX_DAYTRADE_PCT:.0f}%"

    fail_tag = (
        "🚨 多老主力集體出貨 (維持排雷)"
        if len(dumpers) > HANDOFF_MAX_DUMPERS
        else "🚨 倒貨未過換手檢核 (維持排雷)"
    )
    return f"`{fail_tag}`｜{dump_str} vs {absorb_str}｜未達標：{'、'.join(reasons)}"


# ======================== 新增函式開始 ========================
def evaluate_broker_cost_cushion(
    stk_row: pd.Series,
    df_top15: pd.DataFrame,
    code: str,
    max_brokers: int = 5
) -> str:
    """
    檢核 Top5 同一家券商是否存在「短線小額加碼、20D/60D 低成本重倉」或「重倉已大幅拉開獲利」，
    提醒切勿將 1D/5D 均價誤判為跌不破的吃豆腐鐵板。
    """
    if df_top15.empty or "stock_code" not in df_top15.columns:
        return ""
    sub_top5 = df_top15[df_top15["stock_code"] == code].head(max_brokers)
    if sub_top5.empty:
        return ""

    close_px = to_float(stk_row.get("成交"))
    if close_px is None or close_px <= 0:
        return ""

    deep_hits = []   # 情境1：厚利底倉(短線微加碼)
    wide_hits = []   # 情境2：重倉已拉開獲利(防洗盤)
    tight_hits = []  # 對照：短長成本緊貼(真防守)

    for _, br in sub_top5.iterrows():
        bn = get_clean(br, "broker_name")
        dyn = get_clean(br, "分點動態", "")
        if "老主力倒貨" in dyn:
            continue  # 倒貨由 evaluate_old_broker_handoff 處理

        n1, p1 = to_float(br.get("1日(張)"), 0.0), to_float(br.get("1日均價"))
        n5, p5 = to_float(br.get("5日(張)"), 0.0), to_float(br.get("5日均價"))
        n20, p20 = to_float(br.get("20日(張)"), 0.0), to_float(br.get("20日均價"))
        n60, p60 = to_float(br.get("60日(張)"), 0.0), to_float(br.get("60日均價"))

        # 優先取 5D 作為短線成本基準；若 5D 無正買超但 1D 有正買超，退回比對 1D
        if n5 > 0 and p5 is not None and p5 > 0:
            s_lbl, s_lots, s_px = "5D", n5, p5
        elif n1 > 0 and p1 is not None and p1 > 0:
            s_lbl, s_lots, s_px = "1D", n1, p1
        else:
            continue

        # 過濾短線買超金額不足 300 萬的零頭雜訊（避免 1~20 張算出數百倍誤報）
        if s_lots * s_px < 3000:
            continue

        # 從 20D / 60D 找出有效且有獲利空間的底倉（收盤 > 底倉均價）
        candidates = []
        for b_lbl, b_lots, b_px in (("20D", n20, p20), ("60D", n60, p60)):
            if b_lots > 0 and b_px is not None and b_px > 0 and close_px > b_px:
                ratio = b_lots / s_lots
                gap_pct = (s_px - b_px) / b_px * 100.0
                profit_pct = (close_px - b_px) / b_px * 100.0
                candidates.append((b_lbl, b_lots, b_px, ratio, gap_pct, profit_pct))

        if not candidates:
            continue

        # 情境1：底倉 ≥ 3 倍短線 且 短線均價高出底倉 ≥ 5%（優先取底倉倍數最大者）
        c1 = [c for c in candidates if c[3] >= CUSHION_DEEP_RATIO and c[4] >= CUSHION_DEEP_GAP_PCT]
        if c1:
            best = max(c1, key=lambda x: (x[3], x[4]))
            deep_hits.append((
                best[1],
                f"**{bn}**({s_lbl}均`{s_px:.2f}`→{best[0]}底倉`{best[2]:.2f}`｜{best[3]:.1f}x｜現價獲利`+{best[5]:.1f}%`)"
            ))
            continue

        # 情境2：重倉(底倉 ≥ 短線) 且 底倉獲利 ≥ 15% 且 短線高出底倉 ≥ 8%
        c2 = [c for c in candidates if c[3] >= 1.0 and c[5] >= CUSHION_WIDE_PROFIT_PCT and c[4] >= CUSHION_WIDE_GAP_PCT]
        if c2:
            best = max(c2, key=lambda x: (x[5], x[1]))
            wide_hits.append((
                best[1],
                f"**{bn}**({s_lbl}均`{s_px:.2f}`→{best[0]}底倉`{best[2]:.2f}`｜{best[3]:.1f}x｜現價獲利`+{best[5]:.1f}%`)"
            ))
            continue

        # 對照：短線即是重倉（5D ≥ 50% 之 20D）且 5D/20D 均價差距 ≤ 3%
        if s_lbl == "5D" and n20 > 0 and p20 is not None and p20 > 0:
            if (n5 >= n20 * 0.5) and (abs(p5 - p20) / p20 * 100.0 <= 3.0):
                tight_hits.append((n5, f"**{bn}**(5D`{p5:.2f}`/20D`{p20:.2f}`)"))

    if deep_hits or wide_hits:
        parts = []
        if deep_hits:
            deep_hits.sort(key=lambda x: x[0], reverse=True)
            parts.append("`⚠️ 厚利底倉(短線微加碼，勿當鐵板)`：" + " ； ".join(x[1] for x in deep_hits[:3]))
        if wide_hits:
            wide_hits.sort(key=lambda x: x[0], reverse=True)
            parts.append("`⚡ 重倉獲利拉開(防高檔洗盤)`：" + " ； ".join(x[1] for x in wide_hits[:2]))
        parts.append("👉 吃豆腐防線應下修至 20D/60D 底倉或 5MA/20MA")
        return "｜".join(parts)

    if tight_hits:
        tight_hits.sort(key=lambda x: x[0], reverse=True)
        return "`🧱 短長成本貼合(防守意願較高)`：" + " ； ".join(x[1] for x in tight_hits[:2])

    return ""
# ======================== 新增函式結束 ========================
# ======================== [v2.3 第一階段] 核心模組開始 ========================
def floor_tw_tick(price: float) -> float:
    """依台股升降單位向下取整至最近合法檔位"""
    if price is None or pd.isna(price) or price <= 0:
        return 0.0
    if price < 10:
        tick, dec = 0.01, 2
    elif price < 50:
        tick, dec = 0.05, 2
    elif price < 100:
        tick, dec = 0.1, 1
    elif price < 500:
        tick, dec = 0.5, 1
    elif price < 1000:
        tick, dec = 1.0, 0
    else:
        tick, dec = 5.0, 0
    return round(math.floor(price / tick + 1e-9) * tick, dec)


def fmt_px(p: float) -> str:
    """依台股價格區間輸出對應小數位"""
    if p is None or p <= 0:
        return "-"
    if p >= 500:
        return f"{p:,.0f}"
    if p >= 50:
        return f"{p:,.1f}"
    return f"{p:,.2f}"


def fmt_yi(yi: float) -> str:
    """金額自動切換億/萬"""
    if yi is None or pd.isna(yi):
        return "-"
    if abs(yi) >= 0.1:
        return f"{yi:+.2f}億"
    return f"{yi * 10000:+.0f}萬"


def _calc_avg20_turnover_yi(stk_row: pd.Series) -> float:
    """取得或反推 20 日均成交額 (億)，作為分點痛點倍數分母"""
    avg20_wan = to_float(stk_row.get("20日均成交額(萬)"))
    if avg20_wan is not None and avg20_wan > 0:
        return avg20_wan / 10000.0
    amt_wan = to_float(stk_row.get("今日成交額(萬)"), 0.0)
    burst20 = to_float(stk_row.get("20日爆發倍數"))
    if amt_wan > 0 and burst20 is not None and burst20 > 0:
        return (amt_wan / burst20) / 10000.0
    return (amt_wan / 10000.0) if amt_wan > 0 else 0.0


def load_recent_inst_history(
    master_dir: Path,
    out_dir: Path,
    trade_date: str,
    df_today_stk: pd.DataFrame | None = None,
    lookback: int = ETF_HIST_LOOKBACK,
) -> dict[str, dict[str, list[int]]]:
    """
    自動從 MASTER_DIR 歷史主檔與 OUT_DIR 的 03 精簡表載入近 N 日投信/外資買賣超，
    供 ETF 換股收尾偵測使用（不影響既有讀檔速度，僅讀 3 欄）。
    """
    date_to_file: dict[str, Path] = {}

    if master_dir.exists():
        for p in sorted(master_dir.glob("*master_features_AI*")):
            m = re.search(r"(\d{8})", p.name)
            if m and (not trade_date.isdigit() or m.group(1) < trade_date):
                date_to_file[m.group(1)] = p

    if out_dir.exists():
        for p in sorted(out_dir.glob("*_03_全市場個股精簡檢索表.txt")):
            m = re.search(r"(\d{8})", p.name)
            if m and m.group(1) not in date_to_file and (not trade_date.isdigit() or m.group(1) < trade_date):
                date_to_file[m.group(1)] = p

    hist_dates = sorted(date_to_file.keys())[-(lookback - 1):] if lookback > 1 else []
    daily_maps: list[dict[str, tuple[int, int]]] = []
    all_codes: set[str] = set()

    for dt in hist_dates:
        p = date_to_file[dt]
        df_day = pd.DataFrame()
        for enc in ("utf-8-sig", "utf-8", "cp950"):
            try:
                with open(p, "r", encoding=enc) as f:
                    first = f.readline()
                sep = "\t" if first.count("\t") > first.count(",") else ","
                df_day = pd.read_csv(
                    p, sep=sep, dtype=str, encoding=enc,
                    usecols=lambda c: c.strip() in {"stock_code", "代號", "股票代號", "B1_投信買賣超張數", "B1_外資買賣超張數"},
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
        if "stock_code" not in df_day.columns:
            continue

        day_dict: dict[str, tuple[int, int]] = {}
        for _, r in df_day.iterrows():
            code = str(r.get("stock_code", "")).strip()
            if not code:
                continue
            t_v = int(round(to_float(r.get("B1_投信買賣超張數"), 0.0)))
            f_v = int(round(to_float(r.get("B1_外資買賣超張數"), 0.0)))
            day_dict[code] = (t_v, f_v)
            all_codes.add(code)
        daily_maps.append(day_dict)

    # 併入今日已載入的 df_today_stk，確保最後一筆必為今日最新值
    if df_today_stk is not None and not df_today_stk.empty:
        today_dict: dict[str, tuple[int, int]] = {}
        for _, r in df_today_stk.iterrows():
            code = str(r.get("stock_code", "")).strip()
            if not code:
                continue
            t_v = int(round(to_float(r.get("B1_投信買賣超張數"), 0.0)))
            f_v = int(round(to_float(r.get("B1_外資買賣超張數"), 0.0)))
            today_dict[code] = (t_v, f_v)
            all_codes.add(code)
        daily_maps.append(today_dict)

    if daily_maps:
        date_span = f"{hist_dates[0]}~{trade_date}" if hist_dates else trade_date
        print(f"  ✓ 載入近 {len(daily_maps)} 日投信/外資歷史（{date_span}）供 ETF 換股收尾偵測")

    history: dict[str, dict[str, list[int]]] = {}
    for code in all_codes:
        history[code] = {
            "trust": [dm.get(code, (0, 0))[0] for dm in daily_maps],
            "foreign": [dm.get(code, (0, 0))[1] for dm in daily_maps],
        }
    return history


def evaluate_capital_commitment(
    stk_row: pd.Series,
    df_mom: pd.DataFrame,
    df_top15: pd.DataFrame,
    code: str,
    max_brokers: int = 5,
) -> str:
    """
    計算單點斥資金額、痛點倍數 (20D斥資 ÷ 20日均成交額)、新舊資金比 (5D÷60D) 與 Top5 資金加權防線。
    """
    close_px = to_float(stk_row.get("成交"), 0.0)
    avg20_yi = _calc_avg20_turnover_yi(stk_row)
    parts = []

    # 1. 整體主力 1D / 5D 淨買斥資與真金門檻檢核
    if not df_mom.empty and "stock_code" in df_mom.columns and close_px > 0:
        sub_m = df_mom[df_mom["stock_code"] == code]
        if not sub_m.empty:
            mr = sub_m.iloc[0]
            n1 = to_float(mr.get("net_buy"), 0.0)
            n5 = to_float(mr.get("5d_net"), 0.0)
            c1_conc = to_float(mr.get("1d_conc"), 0.0)
            c5_conc = to_float(mr.get("5d_conc"), 0.0)
            amt1_yi = n1 * close_px / 100_000.0
            amt5_yi = n5 * close_px / 100_000.0
            cap_flag = ""
            if (c1_conc >= 10.0 or c5_conc >= 10.0) and (amt1_yi < CAP_MIN_1D_YI and amt5_yi < CAP_MIN_5D_YI):
                cap_flag = " ⚠️低金量假集中"
            elif amt1_yi >= CAP_MIN_1D_YI or amt5_yi >= CAP_MIN_5D_YI:
                cap_flag = " ✅真金達標"
            parts.append(f"主力淨斥資(1D/5D) `{fmt_yi(amt1_yi)} / {fmt_yi(amt5_yi)}`{cap_flag}")

    # 2. Top5 單點斥資、痛點倍數、新舊資金比與資金加權共識防線
    if not df_top15.empty and "stock_code" in df_top15.columns:
        sub_top5 = df_top15[df_top15["stock_code"] == code].head(max_brokers)
        if not sub_top5.empty:
            w5_num = w5_den = 0.0
            w20_num = w20_den = 0.0
            broker_tags = []

            for _, br in sub_top5.iterrows():
                bn = get_clean(br, "broker_name")
                n5, p5 = to_float(br.get("5日(張)"), 0.0), to_float(br.get("5日均價"), 0.0)
                n20, p20 = to_float(br.get("20日(張)"), 0.0), to_float(br.get("20日均價"), 0.0)
                n60, p60 = to_float(br.get("60日(張)"), 0.0), to_float(br.get("60日均價"), 0.0)

                amt5_yi = (n5 * p5 / 100_000.0) if (n5 > 0 and p5 > 0) else 0.0
                amt20_yi = (n20 * p20 / 100_000.0) if (n20 > 0 and p20 > 0) else 0.0
                amt60_yi = (n60 * p60 / 100_000.0) if (n60 > 0 and p60 > 0) else 0.0

                if amt5_yi > 0:
                    w5_num += amt5_yi * p5
                    w5_den += amt5_yi
                if amt20_yi > 0:
                    w20_num += amt20_yi * p20
                    w20_den += amt20_yi

                # ======================== 上文（保留不動） ========================
                if amt20_yi > 0 or amt5_yi > 0:
                    pain20 = (amt20_yi / avg20_yi) if avg20_yi > 0 else 0.0
                    # ======================== 替換區塊開始 ========================
                    if amt60_yi > 0 and amt5_yi > 0:
                        ratio_no = amt5_yi / amt60_yi * 100.0
                        no_str = "/翻多新倉" if ratio_no > 120.0 else f"/新舊{ratio_no:.0f}%"
                    else:
                        no_str = ""
                    # ======================== 替換區塊結束 ========================
                    # ======================== 下文（保留不動） ========================
                    broker_tags.append((
                        max(amt20_yi, amt5_yi),
                        f"{bn}(5D`{amt5_yi:.2f}億`/20D`{amt20_yi:.2f}億`/痛點`{pain20:.2f}x`{no_str})"
                    ))

            w5_px = (w5_num / w5_den) if w5_den > 0 else None
            w20_px = (w20_num / w20_den) if w20_den > 0 else None
            if w5_px or w20_px:
                w5_s = f"{w5_px:.2f}" if w5_px else "-"
                w20_s = f"{w20_px:.2f}" if w20_px else "-"
                parts.append(f"Top5資金加權防線(5D/20D) `{w5_s} / {w20_s}`")
            if broker_tags:
                broker_tags.sort(key=lambda x: x[0], reverse=True)
                parts.append("重倉痛點：" + " ； ".join(x[1] for x in broker_tags[:3]))

    return "｜".join(parts)


def evaluate_etf_rebalance_signal(
    stk_row: pd.Series,
    df_tofu: pd.DataFrame,
    inst_history: dict[str, dict[str, list[int]]] | None,
    code: str,
) -> str:
    """
    偵測「被動型 ETF 換股機械買盤」與「投信縮量收尾 / 轉賣斷崖（防神達翻版）」。
    """
    # 讀取 1D 最大單一分點與佔比
    top1_broker, top1_share = "", 0.0
    if not df_tofu.empty and "stock_code" in df_tofu.columns:
        sub_t = df_tofu[(df_tofu["stock_code"] == code) & (df_tofu["統計期程"].astype(str).str.strip() == "1日")]
        if not sub_t.empty:
            top1_broker = get_clean(sub_t.iloc[0], "最大主力分點", "")
            top1_share = to_float(sub_t.iloc[0].get("成交比重(%)"), 0.0)

    is_hq_dom = (top1_broker in ETF_EXEC_HQ_BROKERS) and (top1_share >= 25.0)

    rec = inst_history.get(code) if inst_history else None
    t_hist = rec["trust"] if rec else [int(round(to_float(stk_row.get("B1_投信買賣超張數"), 0.0)))]
    f_hist = rec["foreign"] if rec else [int(round(to_float(stk_row.get("B1_外資買賣超張數"), 0.0)))]

    today_t = t_hist[-1]
    prev3 = t_hist[-4:-1] if len(t_hist) >= 4 else t_hist[:-1]
    prev3_avg = (sum(prev3) / len(prev3)) if prev3 else 0.0

    # 若歷史不足 2 天，退化為單日 ETF 特徵偵測
    if len(t_hist) < 2:
        if today_t >= ETF_TRUST_MIN_LOTS and (f_hist[-1] < 0 or is_hq_dom):
            extra = f"｜單點 `{top1_broker} {top1_share:.1f}%`" if is_hq_dom else ""
            return f"`🏦 疑ETF換股單日特徵(歷史不足)`｜今投信 `{today_t:+,d}張`{extra}"
        return ""

    heavy_days = sum(1 for x in t_hist if x >= ETF_TRUST_MIN_LOTS)
    foreign_sell_days = sum(1 for x in f_hist if x < 0)
    is_etf_pattern = (
        (heavy_days >= 3 and (foreign_sell_days >= 3 or is_hq_dom))
        or (prev3_avg >= ETF_TRUST_MIN_LOTS and (foreign_sell_days >= 3 or is_hq_dom))
    )

    hist_str = "➔".join(f"{x:+d}" for x in t_hist)
    warn_line = int(round(prev3_avg * ETF_TAIL_DROP_RATIO)) if prev3_avg > 0 else 0

    if not is_etf_pattern:
        if prev3_avg >= ETF_TRUST_MIN_LOTS and today_t <= -500:
            return f"`⚠️ 投信由連買急轉賣`｜近{len(t_hist)}日投信 `[{hist_str}]`（前3日均 `+{prev3_avg:,.0f}張` ➔ 今 `{today_t:+,d}張`）"
        return ""

    # ======================== 上文（保留不動） ========================
    if prev3_avg >= 500 and today_t <= 0:
        status = "🚨 ETF換股收尾斷崖(投信轉賣，防神達翻版)"
    elif prev3_avg >= 500 and today_t < prev3_avg * ETF_TAIL_DROP_RATIO:
        status = f"⚠️ ETF換股縮量收尾(今+{today_t:,d} < 前3日均75%線 {warn_line:,d}張，防買盤真空)"
    else:
        # ======================== 替換區塊開始 ========================
        pos_recent = [x for x in t_hist[-3:] if x > 0]
        next_warn = int(round((sum(pos_recent) / len(pos_recent)) * ETF_TAIL_DROP_RATIO)) if pos_recent else 0
        # ======================== 替換區塊結束 ========================
        # ======================== 下文（保留不動） ========================
        status = f"🏦 ETF換股盤(買盤延續｜下日收尾警戒線 < {next_warn:,d}張)"

    extra = f"｜單點 `{top1_broker} {top1_share:.1f}%`" if is_hq_dom else ""
    return f"`{status}`｜近{len(t_hist)}日投信 `[{hist_str}]`{extra}"


def compute_python_risk_plan(
    stk_row: pd.Series,
    df_tofu: pd.DataFrame,
    df_mom: pd.DataFrame,
    code: str,
    s_cushion: str = "",
) -> str:
    """
    Python 預先計算：動態防守線、0.983 合法檔位斷路價、+3% 拒追紅線、防倒掛 TP1/TP2，
    消除 LLM 心算與取整誤差，並精準區分 60MA 季線與 60D 主力均價。
    """
    close_px = to_float(stk_row.get("成交"))
    ma5 = to_float(stk_row.get("5日均價"))
    ma20 = to_float(stk_row.get("20日均價"))
    ma60 = to_float(stk_row.get("60日均價"))
    warmup = get_clean(stk_row, "B0_量能升溫狀態", "")

    if not close_px or close_px <= 0 or not ma5 or not ma20:
        return ""

    # 面額變更 / 分割未還原均線防呆
    if (close_px / ma5 < 0.60) or (close_px / ma5 > 1.60):
        return "`⚠️ 疑除權/面額分割均線未還原`（收盤與5MA落差過大，停用自動價位計算）"

    # 從吃豆腐檔取得 20D / 60D 主力均價
    cost_20d = cost_60d = None
    if not df_tofu.empty and "stock_code" in df_tofu.columns:
        sub_t = df_tofu[df_tofu["stock_code"] == code]
        for _, tr in sub_t.iterrows():
            p_lbl = get_clean(tr, "統計期程", "")
            if p_lbl == "20日":
                cost_20d = to_float(tr.get("主力成本"))
            elif p_lbl == "60日":
                cost_60d = to_float(tr.get("主力成本"))

    daytrade_pct = get_daytrade_pct(df_mom, code)
    has_fit = "短長成本貼合" in s_cushion
    has_thick = ("厚利底倉" in s_cushion) or ("重倉獲利拉開" in s_cushion)

    bias20 = (close_px - ma20) / ma20 * 100.0
    no_chase = floor_tw_tick(close_px * 1.03)

    # 1. 動態核心防守線（正乖離 ≥ +12% 升檔 5MA；已破線改退守低於現價之底倉）
    if bias20 < DYNAMIC_BIAS20_TRIGGER:
        orig_name, orig_base = "20MA", ma20
    else:
        orig_name, orig_base = "5MA", ma5

    broken_orig = close_px < orig_base
    if not broken_orig:
        def_name, def_base = orig_name, orig_base
        def_note = f"{orig_name} `{orig_base:.2f}`"
    else:
        fallbacks = []
        if cost_20d and 0 < cost_20d < close_px:
            fallbacks.append(("20D成本", cost_20d))
        if ma20 and 0 < ma20 < close_px:
            fallbacks.append(("20MA", ma20))
        if cost_60d and 0 < cost_60d < close_px:
            fallbacks.append(("60D成本", cost_60d))
        if ma60 and 0 < ma60 < close_px:
            fallbacks.append(("60MA季線", ma60))

        if fallbacks:
            def_name, def_base = max(fallbacks, key=lambda x: x[1])
            def_note = f"原{orig_name} `{orig_base:.2f}` 已破 ➔ 退守{def_name} `{def_base:.2f}`"
        else:
            def_name, def_base = "現價-5%緊急底線", close_px * 0.95
            def_note = f"原{orig_name} `{orig_base:.2f}` 與底倉全破 ➔ 緊急底線 `{def_base:.2f}`"

    cb_raw = def_base * CIRCUIT_BREAKER_MULT
    cb_px = floor_tw_tick(cb_raw)

    wide_str = ""
    if (not broken_orig) and (bias20 >= DYNAMIC_BIAS20_TRIGGER) and has_fit and (daytrade_pct is not None and daytrade_pct < 25.0):
        cb_20 = floor_tw_tick(ma20 * CIRCUIT_BREAKER_MULT)
        wide_str = f" (可併列20MA `{ma20:.2f}`/斷路`{fmt_px(cb_20)}`)"

    # 2. 雙段停利 TP1 / TP2（精準區分 60MA季線 vs 60D主力均價 ＋ 硬性防倒掛 收盤 ≤ TP1 < TP2）
    p_5m_10 = floor_tw_tick(ma5 * 1.10)
    p_5m_12 = floor_tw_tick(ma5 * 1.12)
    p_60d_25 = floor_tw_tick(cost_60d * 1.25) if (cost_60d and cost_60d > 0) else None
    p_60d_35 = floor_tw_tick(cost_60d * 1.35) if (cost_60d and cost_60d > 0) else None
    p_60d_40 = floor_tw_tick(cost_60d * 1.40) if (cost_60d and cost_60d > 0) else None
    p_20m_35 = floor_tw_tick(ma20 * 1.35)

    overheated = (
        (close_px > ma5 * 1.12 or (cost_60d and cost_60d > 0 and close_px > cost_60d * 1.35))
        and (has_thick or "放量過熱" in warmup)
    )

    overhead_res = []
    if ma60 and ma60 > close_px * 1.015:
        r_px = floor_tw_tick(ma60)
        overhead_res.append((r_px, f"60MA季線反壓下緣 `{fmt_px(r_px)}`"))
    # ======================== 上文（保留不動） ========================
    if cost_60d and cost_60d > close_px * 1.015:
        r_px = floor_tw_tick(cost_60d)
        overhead_res.append((r_px, f"60D主力套牢下緣 `{fmt_px(r_px)}`"))

    # ======================== 替換區塊開始 ========================
    min_tp1_px = close_px * 1.015  # 至少保留 1.5% 以上獲利空間，避免 TP1 貼齊收盤價
    tp1_cands = []
    if overhead_res:
        res_px, res_lbl = min(overhead_res, key=lambda x: x[0])
        tp1_cands.append((res_px, res_px, res_lbl, False))
    if p_5m_10 >= min_tp1_px:
        tp1_cands.append((p_5m_10, p_5m_12, f"`{fmt_px(p_5m_10)}～{fmt_px(p_5m_12)}`(5MA×1.10~1.12)", False))
    elif p_5m_12 >= min_tp1_px:
        tp1_cands.append((p_5m_12, p_5m_12, f"`{fmt_px(p_5m_12)}`(5MA×1.12)", False))
    if p_60d_25 and p_60d_25 >= min_tp1_px:
        tp1_cands.append((p_60d_25, p_60d_25, f"`{fmt_px(p_60d_25)}`(60D×1.25)", False))
    # 防倒掛特例：60D×1.35~1.40 介於現價與 5MA×1.10 之間時，較低者當 TP1、較高者當 TP2
    if p_60d_35 and p_60d_40 and p_60d_35 >= min_tp1_px and p_60d_40 < p_5m_10:
        tp1_cands.append((p_60d_35, p_60d_40, f"`{fmt_px(p_60d_35)}～{fmt_px(p_60d_40)}`(60D×1.35~1.40防倒掛)", True))

    if tp1_cands:
        tp1_lo, tp1_hi, tp1_lbl, swapped_anti_inv = min(tp1_cands, key=lambda x: x[0])
    else:
        fb = [x for x in (p_60d_35, p_20m_35, floor_tw_tick(close_px * 1.08)) if x and x >= min_tp1_px]
        tp1_lo = tp1_hi = min(fb) if fb else floor_tw_tick(close_px * 1.08)
        tp1_lbl, swapped_anti_inv = f"`{fmt_px(tp1_lo)}`", False
    # ======================== 替換區塊結束 ========================

    # ======================== 下文（保留不動） ========================
    if overheated:
        tp1_lbl = f"⚡已達TP1先鎖50%(次壓{tp1_lbl})"

    # TP2 嚴格大於 TP1 上緣（保證 收盤 ≤ TP1 < TP2）
    tp2_pool = [p_20m_35, p_60d_35, p_60d_40]
    if swapped_anti_inv:
        tp2_pool.extend([p_5m_10, p_5m_12])
    tp2_pts = [p for p in tp2_pool if p and p > tp1_hi]
    if not tp2_pts:
        tp2_pts = [p for p in (p_5m_10, p_5m_12, floor_tw_tick(tp1_hi * 1.10)) if p and p > tp1_hi]
    tp2_lo, tp2_hi = min(tp2_pts), max(tp2_pts)
    tp2_up_str = f"`{fmt_px(tp2_lo)}～{fmt_px(tp2_hi)}`" if tp2_hi > tp2_lo else f"`{fmt_px(tp2_lo)}`"

    return (
        f"20MA乖離 `{bias20:+.2f}%`｜+3%拒追 `{fmt_px(no_chase)}`｜"
        f"防守 {def_note}{wide_str}｜"
        f"0.983斷路 `{def_base:.2f}×0.983={cb_raw:.2f}➔{fmt_px(cb_px)}`｜"
        f"TP1 {tp1_lbl}｜TP2 ①往上{tp2_up_str} ②破{def_name}全出(出半後保本)"
    )
# ======================== [v2.3 第一階段] 核心模組結束 ========================
def fmt_trends_latest5(df_trends: pd.DataFrame, code: str) -> str:
    if df_trends.empty or "stock_code" not in df_trends.columns:
        return ""
    sub = df_trends[df_trends["stock_code"] == code].copy()
    if sub.empty:
        return ""

    date_col = next((c for c in ["trade_date", "date", "日期", "資料日期", "Date"] if c in sub.columns), None)
    if date_col:
        sub = sub.sort_values(date_col)
    sub = sub.tail(5)

    steps = []
    for _, r in sub.iterrows():
        dt = get_clean(r, date_col, "") if date_col else ""
        dt_short = dt[-5:] if len(dt) >= 5 else dt
        px = get_clean(r, "stock_price")
        c1 = get_clean(r, "concentration_%")
        c5 = get_clean(r, "5日集中度(%)")
        prefix = f"{dt_short} " if dt_short else ""
        steps.append(f"{prefix}價{px}(1D:{c1}%/5D:{c5}%)")
    return " ➔ ".join(steps)


def build_stock_battle_cards(
    df_selected: pd.DataFrame,
    micro_dfs: dict[str, pd.DataFrame],
    out_path: Path,
    inst_history: dict[str, dict[str, list[int]]] | None = None,
):
    lines = [
        f"# 🎯 {ISO_DATE or TRADE_DATE} 精銳候選與自選持股：全維度籌碼戰情卡",
        "",
        f"> 本檔已完成 M0-M7 與 5 份主力分點檔之精準 Join，收錄自選持股與高分精銳候選共 **{len(df_selected)} 檔**。",
        "> 每檔獨立成卡並內建近 5 日集中度軌跡、1D/5D/20D/60D 全期程成本與 `老主力換手檢核`（自動區分 `🔄 主力良性換手` 與 `🚨 倒貨流向散戶`），供 NBLM 直接執行 SSR 分級、吃豆腐點位與風控停損推演。",
        ""
    ]

    for _, r in df_selected.iterrows():
        code = r["stock_code"]
        name = get_clean(r, "stock_name", "")
        lines.append("---")
        lines.append(f"### {code} {name}｜收盤 `{get_clean(r, '成交')}` (`{get_clean(r, '漲跌幅')}%`)｜預篩分數 `{r['_score']:.0f}`")
        lines.append(f"- **共振標籤**：{r['_tags']}")

        # ======================== 替換區塊開始 ========================
        b0_parts = [
            f"成交額 `{fmt_val(r['今日成交額(萬)'], '萬', 0)}` (日變動 `{get_clean(r, '成交金額日變化率(%)')}%`)",
            f"量價 `{get_clean(r, 'B0_量價狀態')}`",
            f"相對大盤 `{get_clean(r, 'B0_相對大盤強弱')}` ({get_clean(r, 'B0_強於大盤(%)')}%)",
            f"資金 `{get_clean(r, '資金延續趨勢')}`",
            f"均價(5/20/60D) `{get_clean(r, '5日均價')}/{get_clean(r, '20日均價')}/{get_clean(r, '60日均價')}`",
            f"爆發倍數(5/20D) `{get_clean(r, '5日爆發倍數')}x/{get_clean(r, '20日爆發倍數')}x`"
        ]

        # 新增：10日均額_5日斜率(%) ＋ 量能升溫與籌碼防偽標籤（不動 _score）
        slope10_str = fmt_signed_pct(get_clean(r, "10日均額_5日斜率(%)", "-"))
        if slope10_str != "-":
            b0_parts.append(f"10D均額5日斜率 `{slope10_str}`")
        warmup_st = get_clean(r, "B0_量能升溫狀態", "-")
        if valid_str(warmup_st):
            dt_pct = get_daytrade_pct(micro_dfs["動能集中度"], code)
            chip_flag = eval_vol_warmup_chip_flag(r, daytrade_pct=dt_pct)
            b0_parts.append(f"量能升溫 `{warmup_st}｜{chip_flag}`")

        if valid_str(r.get("B0_特殊型態")):
            b0_parts.insert(0, f"特殊型態 `{get_clean(r, 'B0_特殊型態')}`")
        lines.append(f"- **B0 價量結構**：{'｜'.join(b0_parts)}")
        # ======================== 替換區塊結束 ========================

        b1_parts = [
            f"當日買賣超(外/投/自/合) `{get_clean(r, 'B1_外資買賣超張數', '0')}/{get_clean(r, 'B1_投信買賣超張數', '0')}/{get_clean(r, 'B1_自營買賣超張數', '0')}/{get_clean(r, 'B1_合計買賣超張數', '0')}張`",
            f"總法人持股 `{get_clean(r, 'B1_總法人持股(%)')}%` (外資 `{get_clean(r, 'B1_外資持股(%)')}%`)"
        ]
        if valid_str(r.get("B1_正向上榜區塊")):
            b1_parts.append(f"正向進榜 `[{get_clean(r, 'B1_正向上榜區塊')}]`")
        if valid_str(r.get("B1_負向上榜區塊")):
            b1_parts.append(f"衰退進榜 `[{get_clean(r, 'B1_負向上榜區塊')}]`")
        if valid_str(r.get("B1_法人軌跡動態")):
            b1_parts.append(f"軌跡 `{get_clean(r, 'B1_法人軌跡動態')}`")
        if valid_str(r.get("B3_三大法人日連買動態")):
            b1_parts.append(
                f"連買動態(外/投/合) `{get_clean(r, 'B3_外資日連買動態')}/{get_clean(r, 'B3_投信日連買動態')}/{get_clean(r, 'B3_三大法人日連買動態')}`"
            )
        lines.append(f"- **B1~B3 法人動向**：{'｜'.join(b1_parts)}")

        b4_parts = [
            f"融資 `{get_clean(r, 'B4_融資動態')}` (5D `{get_clean(r, 'B4_融資_5日增減(張)')}張`)",
            f"借券賣 `{get_clean(r, 'B4_借券賣出動態')}` (5D `{get_clean(r, 'B4_借券賣出_5日增減(萬)')}萬`)",
            f"融券 `{get_clean(r, 'B4_融券動態')}` (5D `{get_clean(r, 'B4_融券_5日增減(張)')}張`)"
        ]
        flags = [lbl for col, lbl in [
            ("B4_軋空_融資大減", "軋空:融資大減"), ("B4_軋空_借券回補", "軋空:借券回補"),
            ("B4_軋空_融券大增", "軋空:融券大增"), ("B4_套牢_融資大增", "套牢:融資大增"),
            ("B4_套牢_借券大增", "套牢:借券大增")
        ] if get_clean(r, col, "") == "✔️"]
        if flags:
            b4_parts.append(f"標籤 `[{', '.join(flags)}]`")
        lines.append(f"- **B4 信用與軋空**：{'｜'.join(b4_parts)}")

        b5_parts = []
        if valid_str(r.get("B5_1千_最新持有(%)")):
            b5_parts.append(
                f"1千張持有 `{get_clean(r, 'B5_1千_最新持有(%)')}%` (當週 `{get_clean(r, 'B5_1千_當週增減(%)')}%` / 6週 `{get_clean(r, 'B5_1千_6週增減(%)')}%`)"
            )
        if valid_str(r.get("B5_1千_異動性質")):
            b5_parts.append(f"性質 `{get_clean(r, 'B5_1千_異動性質')}`")
        if valid_str(r.get("B5_1千_連買動態")):
            b5_parts.append(f"連買 `{get_clean(r, 'B5_1千_連買動態')}`")
        if valid_str(r.get("B5_1千_上榜區塊")):
            b5_parts.append(f"上榜 `[{get_clean(r, 'B5_1千_上榜區塊')}]`")
        if get_clean(r, "B5_大戶共振_雙增", "") == "✔️":
            b5_parts.append("**✔️ 1千張+400張雙增共振**")
        if b5_parts:
            lines.append(f"- **B5 大戶鎖碼**：{'｜'.join(b5_parts)}")

        b67_parts = []
        if valid_str(r.get("B6_防守價位狀態")):
            b67_parts.append(
                f"鉅額 `{get_clean(r, 'B6_防守價位狀態')}` (價 `{get_clean(r, 'B6_鉅額成交價區間')}` / 額 `{get_clean(r, 'B6_鉅額總額(萬)')}萬`)"
            )
        if valid_str(r.get("B7_董監最新持股(%)")):
            b67_parts.append(
                f"董監持股 `{get_clean(r, 'B7_董監最新持股(%)')}%` ({get_clean(r, 'B7_董監持股動態')}) / 質押 `{get_clean(r, 'B7_最新質押比(%)')}%` ({get_clean(r, 'B7_質押動態')})"
            )
        if b67_parts:
            lines.append(f"- **B6/B7 鉅額與董監**：{'｜'.join(b67_parts)}")

        s_mom = fmt_momentum(micro_dfs["動能集中度"], code)
        if s_mom:
            lines.append(f"- **主力動能與污染度**：{s_mom}")

        s_tofu = fmt_tofu(micro_dfs["吃豆腐乖離"], code)
        if s_tofu:
            lines.append(f"- **主力成本吃豆腐(全期程)**：{s_tofu}")

        s_scan = fmt_multi_scan(micro_dfs["多期程買超"], code)
        if s_scan:
            lines.append(f"- **多期程買超排行**：{s_scan}")

        s_top15 = fmt_top15(micro_dfs["Top15分點"], code, max_brokers=5)
        if s_top15:
            lines.append(f"- **關鍵分點 Top5**：{s_top15}")

        # ======================== 上文（保留不動） ========================
        s_handoff = evaluate_old_broker_handoff(
            r, micro_dfs["動能集中度"], micro_dfs["Top15分點"], code, max_brokers=5
        )
        if s_handoff:
            lines.append(f"- **老主力換手檢核**：{s_handoff}")

        # ======================== 新增區塊開始 ========================
        s_cushion = evaluate_broker_cost_cushion(
            r, micro_dfs["Top15分點"], code, max_brokers=5
        )
        if s_cushion:
            lines.append(f"- **底倉厚利與洗盤檢核**：{s_cushion}")
        # ======================== 新增區塊結束 ========================
        # ======================== [v2.3 第一階段] 戰情卡掛載開始 ========================
        s_cap = evaluate_capital_commitment(
            r, micro_dfs["動能集中度"], micro_dfs["Top15分點"], code, max_brokers=5
        )
        if s_cap:
            lines.append(f"- **斥資金額與痛點檢核**：{s_cap}")

        s_etf = evaluate_etf_rebalance_signal(
            r, micro_dfs["吃豆腐乖離"], inst_history, code
        )
        if s_etf:
            lines.append(f"- **ETF換股與收尾偵測**：{s_etf}")

        s_risk = compute_python_risk_plan(
            r, micro_dfs["吃豆腐乖離"], micro_dfs["動能集中度"], code, s_cushion=s_cushion
        )
        if s_risk:
            lines.append(f"- **Python預算風控(免心算)**：{s_risk}")
        # ======================== [v2.3 第一階段] 戰情卡掛載結束 ========================
        s_trend = fmt_trends_latest5(micro_dfs["趨勢斜率"], code)
        if s_trend:
            lines.append(f"- **近5日籌碼軌跡**：{s_trend}")

        lines.append("")

# ======================== 上文（保留不動） ========================
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[完成] {out_path.name}（共輸出 {len(df_selected)} 張高密度戰情卡）")


# ======================== [v2.4 第二階段] 每日快照函式開始 ========================
def append_shadow_snapshot(
    df_selected: pd.DataFrame,
    micro_dfs: dict[str, pd.DataFrame],
    inst_history: dict[str, dict[str, list[int]]] | None,
    trade_date: str,
    log_path: Path = SHADOW_LOG_FILE,
) -> pd.DataFrame:
    """
    每日盤後自動寫入影子名單與對照組快照至 shadow_log.parquet。
    直接復用第一階段檢核函式確保口徑 100% 一致；同日重跑自動覆蓋舊紀錄。
    """
    if not trade_date or not trade_date.isdigit():
        print("⚠️ [影子快照] 無法辨識交易日，跳過寫入")
        return pd.DataFrame()

    df_mom = micro_dfs.get("動能集中度", pd.DataFrame())
    df_tofu = micro_dfs.get("吃豆腐乖離", pd.DataFrame())
    df_top15 = micro_dfs.get("Top15分點", pd.DataFrame())
    df_trends = micro_dfs.get("趨勢斜率", pd.DataFrame())

    records = []
    for _, r in df_selected.iterrows():
        code = str(r["stock_code"]).strip()
        name = get_clean(r, "stock_name", "")
        close_px = to_float(r.get("成交"), 0.0)
        chg_pct = to_float(r.get("漲跌幅"), 0.0)
        ma5 = to_float(r.get("5日均價"))
        ma20 = to_float(r.get("20日均價"))
        bias20 = ((close_px - ma20) / ma20 * 100.0) if (close_px and ma20 and ma20 > 0) else None
        above_5ma = bool(close_px and ma5 and close_px >= ma5)

        c1 = c5 = diff = dt_pct = None
        net1_yi = net5_yi = 0.0
        has_jump = False
        if not df_mom.empty and "stock_code" in df_mom.columns:
            sm = df_mom[df_mom["stock_code"] == code]
            if not sm.empty:
                mr = sm.iloc[0]
                c1 = to_float(mr.get("1d_conc"))
                c5 = to_float(mr.get("5d_conc"))
                diff = to_float(mr.get("買賣家數差"))
                dt_pct = to_float(mr.get("隔日沖污染度(%)"))
                has_jump = "大戶跳車" in get_clean(mr, "最新動態", "")
                n1 = to_float(mr.get("net_buy"), 0.0)
                n5 = to_float(mr.get("5d_net"), 0.0)
                if close_px > 0:
                    net1_yi = round(n1 * close_px / 100_000.0, 4)
                    net5_yi = round(n5 * close_px / 100_000.0, 4)

        # 直接復用第一階段五大檢核函式
        s_handoff = evaluate_old_broker_handoff(r, df_mom, df_top15, code, max_brokers=5)
        s_cushion = evaluate_broker_cost_cushion(r, df_top15, code, max_brokers=5)
        s_cap = evaluate_capital_commitment(r, df_mom, df_top15, code, max_brokers=5)
        s_etf = evaluate_etf_rebalance_signal(r, df_tofu, inst_history, code)
        s_risk = compute_python_risk_plan(r, df_tofu, df_mom, code, s_cushion=s_cushion)

        has_old_dump = bool(s_handoff)
        has_good_swap = "主力良性換手" in s_handoff
        pledge_pct = to_float(r.get("B7_最新質押比(%)"), 0.0)
        has_dir_drop = "大減" in get_clean(r, "B7_董監持股動態", "")
        has_fin_trap = get_clean(r, "B4_套牢_融資大增", "") == "✔️"

        has_double_break = False
        if not df_tofu.empty and "stock_code" in df_tofu.columns:
            st_sub = df_tofu[df_tofu["stock_code"] == code]
            if not st_sub.empty and "雙層底倉診斷" in st_sub.columns:
                has_double_break = any("雙層破線" in str(x) for x in st_sub["雙層底倉診斷"].fillna(""))

        has_neg_1d_3d = False
        if not df_trends.empty and "stock_code" in df_trends.columns:
            tr_sub = df_trends[df_trends["stock_code"] == code].copy()
            date_col = next((c for c in ["trade_date", "date", "日期", "資料日期", "Date"] if c in tr_sub.columns), None)
            if date_col:
                tr_sub = tr_sub.sort_values(date_col)
            last3 = [to_float(x) for x in tr_sub.tail(3).get("concentration_%", [])]
            has_neg_1d_3d = any(v is not None and v < 0 for v in last3)

        pains = [float(x) for x in re.findall(r"痛點`([\d.]+)x`", s_cap)]
        max_pain = max(pains) if pains else 0.0
        m_cb = re.search(r"0\.983斷路 `[^➔]+➔([\d,.]+)`", s_risk)
        cb_px = float(m_cb.group(1).replace(",", "")) if m_cb else None

        if "收尾斷崖" in s_etf:
            etf_state = "ETF斷崖"
        elif "縮量收尾" in s_etf:
            etf_state = "ETF收尾"
        elif "由連買急轉賣" in s_etf:
            etf_state = "投信轉賣"
        elif "買盤延續" in s_etf:
            etf_state = "ETF延續"
        else:
            etf_state = "非ETF盤"

        # 三層分組：HARD_REJECT（硬排雷）/ FIREWALL_BLOCK（防火牆擋掉）/ SHADOW_PASS（影子通過）
        hard_reasons = []
        if dt_pct is not None and dt_pct > 50.0:
            hard_reasons.append("隔日沖>50%")
        if has_jump:
            hard_reasons.append("大戶跳車")
        if has_old_dump and not has_good_swap:
            hard_reasons.append("老主力倒貨")
        if pledge_pct >= 50.0:
            hard_reasons.append("高質押")
        if has_dir_drop:
            hard_reasons.append("董監大減")
        if has_double_break:
            hard_reasons.append("雙層破線")

        fw_reasons = []
        if not above_5ma:
            fw_reasons.append("破5MA")
        if has_neg_1d_3d:
            fw_reasons.append("近3日1D轉負")
        if diff is not None and diff >= 0:
            fw_reasons.append("家數差>=0")
        if dt_pct is not None and dt_pct > SHADOW_MAX_DAYTRADE:
            fw_reasons.append(f"隔日沖>{SHADOW_MAX_DAYTRADE:.0f}%")
        if has_fin_trap:
            fw_reasons.append("融資套牢")
        if bias20 is not None and bias20 > SHADOW_MAX_BIAS20:
            fw_reasons.append(f"高乖離>{SHADOW_MAX_BIAS20:.0f}%")
        if "低金量假集中" in s_cap or "真金達標" not in s_cap:
            fw_reasons.append("未達真金門檻")
        if max_pain < SHADOW_MIN_PAIN_RATIO:
            fw_reasons.append(f"痛點<{SHADOW_MIN_PAIN_RATIO}x")
        if etf_state in ("ETF收尾", "ETF斷崖", "投信轉賣"):
            fw_reasons.append(etf_state)

        if hard_reasons:
            group = "HARD_REJECT"
        elif fw_reasons:
            group = "FIREWALL_BLOCK"
        else:
            group = "SHADOW_PASS"

        records.append({
            "trade_date": trade_date,
            "stock_code": code,
            "stock_name": name,
            "is_watchlist": code in WATCHLIST,
            "group": group,
            "score": round(float(r.get("_score", 0.0)), 1),
            "entry_close": close_px,
            "entry_chg_pct": chg_pct,
            "bias20_pct": round(bias20, 2) if bias20 is not None else None,
            "above_5ma": above_5ma,
            "daytrade_pct": dt_pct,
            "conc_1d": c1,
            "conc_5d": c5,
            "broker_diff": diff,
            "net_cap_1d_yi": net1_yi,
            "net_cap_5d_yi": net5_yi,
            "max_pain_ratio": max_pain,
            "has_cost_fit": "短長成本貼合" in s_cushion,
            "has_thick_base": ("厚利底倉" in s_cushion) or ("重倉獲利拉開" in s_cushion),
            "has_good_swap": has_good_swap,
            "etf_state": etf_state,
            "cb_price": cb_px,
            "hard_reasons": "、".join(hard_reasons),
            "fw_reasons": "、".join(fw_reasons),
        })

    df_today = pd.DataFrame(records)
    if log_path.exists():
        df_old = pd.read_parquet(log_path)
        df_old = df_old[df_old["trade_date"].astype(str) != str(trade_date)]
        df_all = pd.concat([df_old, df_today], ignore_index=True)
    else:
        df_all = df_today

    df_all = df_all.sort_values(["trade_date", "group", "score"], ascending=[True, True, False]).reset_index(drop=True)
    df_all.to_parquet(log_path, index=False)

    pass_cnt = int((df_today["group"] == "SHADOW_PASS").sum())
    block_cnt = int((df_today["group"] == "FIREWALL_BLOCK").sum())
    rej_cnt = int((df_today["group"] == "HARD_REJECT").sum())
    print(f"[完成] {log_path.name}（本日寫入 {len(df_today)} 檔｜SHADOW_PASS:{pass_cnt} / FIREWALL_BLOCK:{block_cnt} / HARD_REJECT:{rej_cnt}｜累計 {len(df_all)} 筆）")
    return df_today
# ======================== [v2.4 第二階段] 每日快照函式結束 ========================

# ======================== 下文（保留不動） ========================
# ==========================================
# 5. 模組 C：全市場個股精簡檢索表 (.txt)
# ======================== 替換區塊開始 ========================
CORE_SLIM_COLS = [
    "stock_code", "stock_name", "成交", "漲跌幅", "今日成交額(萬)",
    "B0_量價狀態", "B0_特殊型態", "B0_相對大盤強弱", "資金延續趨勢",
    "10日均額_5日斜率(%)", "B0_量能升溫狀態", "B0_升溫籌碼檢核",
    "5日均價", "20日均價", "60日均價", "5日爆發倍數",
    "B1_正向上榜區塊", "B1_負向上榜區塊", "B1_外資買賣超張數", "B1_投信買賣超張數",
    "B1_合計買賣超張數", "B1_總法人持股(%)", "B1_法人軌跡動態",
    "B4_融資動態", "B4_借券賣出動態",
    "B5_1千_最新持有(%)", "B5_1千_當週增減(%)", "B5_大戶共振_雙增",
    "B6_防守價位狀態", "B7_最新質押比(%)"
]


def build_slim_market_table(df_stk: pd.DataFrame, out_path: Path):
    df = df_stk.copy()
    df["_amt"] = to_num(df["今日成交額(萬)"]).fillna(0)
    df = df[(df["_amt"] >= MIN_TURNOVER_WAN) | (df["stock_code"].isin(WATCHLIST))]
    if "B0_量能升溫狀態" in df.columns:
        df["B0_升溫籌碼檢核"] = [eval_vol_warmup_chip_flag(r) for _, r in df.iterrows()]
    keep_cols = [c for c in CORE_SLIM_COLS if c in df.columns]
    df_out = df.sort_values("_amt", ascending=False)[keep_cols]
    df_out.to_csv(out_path, sep="\t", index=False, encoding="utf-8-sig")
    print(f"[完成] {out_path.name}（保留 {len(df_out)} 檔活躍個股 × {len(keep_cols)} 欄）")
# ======================== 替換區塊結束 ========================

# ==========================================
# 6. 主執行流程
# ==========================================
def main():
    df_master = safe_read_table(MASTER_FILE, "M0-M7主檔")
    if df_master.empty:
        raise FileNotFoundError(f"無法讀取主檔：{MASTER_FILE}")

    is_etf = df_master["stock_code"].fillna("").str.startswith(("00", "02"))
    df_etf = df_master[is_etf].copy()
    df_stk = df_master[~is_etf].copy()
    print(f"📊 分流完成：總標的 {len(df_master)} 檔（ETF/債券/ETN {len(df_etf)} 檔、個股 {len(df_stk)} 檔）")

    print("\n🔍 讀取 5 份微觀主力檔：")
    micro_dfs = {
        "動能集中度": safe_read_table(MOMENTUM_FILE, "動能集中度"),
        "吃豆腐乖離": safe_read_table(TOFU_FILE, "吃豆腐乖離"),
        "多期程買超": safe_read_table(MULTI_SCAN_FILE, "多期程買超"),
        "Top15分點": safe_read_table(TOP15_FILE, "Top15分點"),
        "趨勢斜率": safe_read_table(TRENDS_FILE, "趨勢斜率"),
    }

    print("\n⚙️ 開始封裝輸出：")
    build_etf_macro_dashboard(df_etf, B00_FILE, OUT_DIR / f"{TRADE_DATE}_01_大盤期權與ETF資金風向.md")

    # ======================== 上文（保留不動） ========================
    inst_history = load_recent_inst_history(MASTER_DIR, OUT_DIR, TRADE_DATE, df_today_stk=df_stk, lookback=ETF_HIST_LOOKBACK)
    df_selected = score_and_select_stocks(df_stk, micro_dfs["動能集中度"], micro_dfs["吃豆腐乖離"])
    build_stock_battle_cards(df_selected, micro_dfs, OUT_DIR / f"{TRADE_DATE}_02_精銳候選與持股_全維度戰情卡.md", inst_history=inst_history)
    build_slim_market_table(df_stk, OUT_DIR / f"{TRADE_DATE}_03_全市場個股精簡檢索表.txt")
    # ======================== [v2.4 第二階段] 新增呼叫開始 ========================
    append_shadow_snapshot(df_selected, micro_dfs, inst_history, TRADE_DATE, log_path=SHADOW_LOG_FILE)
    # ======================== [v2.4 第二階段] 新增呼叫結束 ========================

if __name__ == "__main__":
    try:
        print(f"📌 鎖定交易日：{ISO_DATE or TRADE_DATE}")
        print(f"📂 M0-M7 主檔：{MASTER_FILE}")
        print(f"📂 B00 期權檔：{B00_FILE}")
        print(f"📂 主力快取區：{MICRO_DIR}\n")
        if not MASTER_FILE.exists():
            raise FileNotFoundError(f"在 {MASTER_DIR} 找不到 *master_features_AI* 檔案")
        main()
        print(f"\n✅ 全部產出完成！輸出路徑：{OUT_DIR}")
    except Exception:
        print("\n❌ 執行發生錯誤，完整訊息如下：")
        traceback.print_exc()
    finally:
        input("\n按 Enter 鍵關閉視窗...")
