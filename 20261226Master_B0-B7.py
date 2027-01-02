# master_etl_pipeline.py (B0-B7 完全體版 - 排名動態追蹤 + B1新鮮度三重防呆)
import pandas as pd
import numpy as np
import os
import glob
import re
import json
import requests
import datetime
from collections import defaultdict

# ======================== 上文（保留不動） ========================
def extract_date_from_name(filename):
    match = re.search(r'(20\d{6})', str(filename))
    return match.group(1) if match else "00000000"

# ======================== 新增區塊開始 ========================
def normalize_trade_date_8(d_str, file_date_8="00000000"):
    """將 115/12/31、2026/12/31、20261231、12/31、01/04 統一轉為 8 碼 YYYYMMDD"""
    s = str(d_str).strip()
    if not s or s.lower() in ('nan', 'nat', 'none', '', 'null'):
        return None
    m_roc = re.match(r'^(\d{2,3})[/\-](\d{1,2})[/\-](\d{1,2})$', s)
    if m_roc:
        return f"{int(m_roc.group(1)) + 1911:04d}{int(m_roc.group(2)):02d}{int(m_roc.group(3)):02d}"
    m_west = re.match(r'^(20\d{2})[/\-](\d{1,2})[/\-](\d{1,2})$', s)
    if m_west:
        return f"{int(m_west.group(1)):04d}{int(m_west.group(2)):02d}{int(m_west.group(3)):02d}"
    m_8 = re.match(r'^(20\d{6})$', s)
    if m_8:
        return m_8.group(1)
    # 僅月日 MM/DD、MM-DD 或 4 碼 MMDD：用檔名日期補齊年份，並處理元旦前後跨年邊界
    m_md = re.match(r'^(\d{1,2})[/\-](\d{1,2})$', s) or re.match(r'^(\d{2})(\d{2})$', s)
    if m_md and len(file_date_8) == 8 and file_date_8.startswith("20"):
        mm, dd = int(m_md.group(1)), int(m_md.group(2))
        f_yr, f_mo = int(file_date_8[:4]), int(file_date_8[4:6])
        if f_mo <= 2 and mm >= 11:
            yr = f_yr - 1      # 例：20270102 抓到 12/31 資料 → 20261231
        elif f_mo >= 11 and mm <= 2:
            yr = f_yr + 1
        else:
            yr = f_yr
        return f"{yr:04d}{mm:02d}{dd:02d}"
    return None

def normalize_year_month_6(m_str):
    """將 2026/12、2027/1、115/12、116/1、26M12、27M01、202612 統一轉為 6 碼 YYYYMM"""
    s = str(m_str).strip()
    if not s or s.lower() in ('nan', 'none', ''):
        return None
    m1 = re.match(r'^(20\d{2})[/\-M]?(\d{1,2})$', s, re.IGNORECASE)
    if m1:
        return f"{int(m1.group(1)):04d}{int(m1.group(2)):02d}"
    m2 = re.match(r'^(\d{2})M(\d{1,2})$', s, re.IGNORECASE)
    if m2:
        return f"{2000 + int(m2.group(1)):04d}{int(m2.group(2)):02d}"
    m3 = re.match(r'^(\d{2,3})[/\-](\d{1,2})$', s)
    if m3:
        return f"{int(m3.group(1)) + 1911:04d}{int(m3.group(2)):02d}"
    return s
# ======================== 新增區塊結束 ========================

# ======================== 下文（保留不動） ========================
def fetch_github_json_all():
    days_list = [5, 20, 60, 120]
    json_dfs = {}
    account, repo, branch = "goodinfo3583", "DDong_tw-institutional-stocker", "main"
    for d in days_list:
        url = f"https://raw.githubusercontent.com/{account}/{repo}/{branch}/docs/data/top_three_inst_change_{d}_up.json"
        try:
            res = requests.get(url, timeout=10)
            if res.status_code == 200:
                df = pd.DataFrame(res.json())
                if not df.empty:
                    df['stock_code'] = df['code'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip().str.zfill(4)
                    df = df.rename(columns={'change': f'B1_{d}日△Change'})
                    df[f'B1_{d}日排名'] = (df.index + 1).astype(int)
                    df[f'B1_{d}日△Change'] = pd.to_numeric(df[f'B1_{d}日△Change'], errors='coerce')
                    json_dfs[d] = df[['stock_code', f'B1_{d}日△Change', f'B1_{d}日排名']]
        except Exception: pass
    return json_dfs

# 🛡️ 新增：檢查 GitHub B1 遠端最後更新時間
def check_github_b1_commit_date(target_date):
    """查詢 GitHub docs/data 最後一次 Commit 的台灣時間，檢驗是否早於 target_date"""
    url = "https://api.github.com/repos/goodinfo3583/DDong_tw-institutional-stocker/commits?path=docs/data&per_page=1"
    try:
        res = requests.get(url, timeout=8, headers={"Accept": "application/vnd.github.v3+json"})
        if res.status_code == 200:
            data = res.json()
            if data and isinstance(data, list):
                utc_str = data[0]['commit']['committer']['date']  # 例如 "2026-11-27T11:30:00Z"
                utc_dt = datetime.datetime.strptime(utc_str, "%Y-%m-%dT%H:%M:%SZ")
                tw_dt = utc_dt + datetime.timedelta(hours=8)
                tw_date_str = tw_dt.strftime("%Y%m%d")
                tw_full_str = tw_dt.strftime("%Y-%m-%d %H:%M")
                if tw_date_str < target_date:
                    return f"⚠️ [GitHub 遠端尚未更新] 最後更新為 {tw_full_str} (台灣時間)，早於基準日 {target_date}！"
                return f"✅ GitHub 遠端最後更新時間：{tw_full_str} (已對齊 {target_date})"
    except Exception:
        pass
    return "ℹ️ 無法取得 GitHub Commit 時間（改由下方重複率檢核把關）"

# ==========================================
# 模組零：B00 大盤指數、資券與期權宏觀趨勢 (每日往前累積時間序列版)
# ==========================================
def normalize_roc_or_west_date(d_str):
    """將 115/11/16 或 2026/11/16 統一轉為 20261116 字串"""
    s = str(d_str).strip()
    if not s or s.lower() in ['nan', 'none', '']:
        return None
    m_roc = re.match(r'^(\d{2,3})[/\-](\d{1,2})[/\-](\d{1,2})$', s)
    if m_roc:
        return f"{int(m_roc.group(1)) + 1911:04d}{int(m_roc.group(2)):02d}{int(m_roc.group(3)):02d}"
    m_west = re.match(r'^(20\d{2})[/\-](\d{1,2})[/\-](\d{1,2})$', s)
    if m_west:
        return f"{int(m_west.group(1)):04d}{int(m_west.group(2)):02d}{int(m_west.group(3)):02d}"
    m_8 = re.match(r'^(20\d{6})$', s)
    return m_8.group(1) if m_8 else None

def process_b00_macro_features(DATA_DIR, OUTPUT_DIR, target_date):
    print(f"▶️ [0/5] 開始處理 B00 大盤指數、資券與期權宏觀累積趨勢 (基準日: {target_date})...")
    
    def clean_num(s):
        return pd.to_numeric(s.astype(str).str.replace(',', '', regex=False).str.replace('%', '', regex=False).str.strip(), errors='coerce')

    # 讀取既有累積歷史表 (確保就算舊爬蟲原料檔被清理，歷史紀錄依然永久保留)
    hist_csv_path = os.path.join(OUTPUT_DIR, "B00_macro_history.csv")
    df_existing = pd.DataFrame()
    if os.path.exists(hist_csv_path):
        try:
            df_existing = pd.read_csv(hist_csv_path, encoding='utf-8-sig', dtype={'日期': str})
        except Exception:
            pass

    # ---------------------------------------------------------
    # 1. 累積所有【上市加權指數】檔案並計算 5/10/20/60/120/240 MA
    # ---------------------------------------------------------
    twse_files = sorted(glob.glob(os.path.join(DATA_DIR, "*大盤上市成交量*.csv")))
    twse_dfs = []
    if not df_existing.empty and '上市加權指數' in df_existing.columns:
        twse_dfs.append(df_existing[['日期', '上市加權指數', '上市漲跌幅(%)', '上市成交金額(億)']].dropna(subset=['日期', '上市加權指數']))
    for f in twse_files:
        if extract_date_from_name(os.path.basename(f)) > target_date: continue
        try:
            df = pd.read_csv(f, encoding='utf-8-sig')
            df['日期'] = df['日期'].apply(normalize_roc_or_west_date)
            df['上市加權指數'] = clean_num(df['發行量加權股價指數'])
            df['上市漲跌點數'] = clean_num(df['漲跌點數'])
            df['上市漲跌幅(%)'] = (df['上市漲跌點數'] / (df['上市加權指數'] - df['上市漲跌點數']) * 100).round(2)
            df['上市成交金額(億)'] = (clean_num(df['成交金額']) / 1e8).round(2)
            twse_dfs.append(df[['日期', '上市加權指數', '上市漲跌幅(%)', '上市成交金額(億)']].dropna(subset=['日期']))
        except Exception: continue

    if twse_dfs:
        df_twse_all = pd.concat(twse_dfs, ignore_index=True).drop_duplicates(subset=['日期'], keep='last')
        df_twse_all = df_twse_all[df_twse_all['日期'] <= target_date].sort_values('日期', ascending=True).reset_index(drop=True)
        for ma in [5, 10, 20, 60, 120, 240]:
            df_twse_all[f'上市{ma}MA'] = df_twse_all['上市加權指數'].rolling(ma, min_periods=ma).mean().round(2)
    else:
        df_twse_all = pd.DataFrame(columns=['日期'])

    # ---------------------------------------------------------
    # 2. 累積所有【上櫃櫃買指數】檔案並計算 5/10/20/60/120/240 MA
    # ---------------------------------------------------------
    tpex_files = sorted(glob.glob(os.path.join(DATA_DIR, "*大盤上櫃成交量*.csv")))
    tpex_dfs = []
    if not df_existing.empty and '上櫃櫃買指數' in df_existing.columns:
        tpex_dfs.append(df_existing[['日期', '上櫃櫃買指數', '上櫃漲跌幅(%)', '上櫃成交金額(億)']].dropna(subset=['日期', '上櫃櫃買指數']))
    for f in tpex_files:
        if extract_date_from_name(os.path.basename(f)) > target_date: continue
        try:
            df = pd.read_csv(f, encoding='utf-8-sig')
            df['日期'] = df['日期'].apply(normalize_roc_or_west_date)
            df['上櫃櫃買指數'] = clean_num(df['櫃買指數'])
            df['上櫃漲跌點數'] = clean_num(df['漲跌點數'])
            df['上櫃漲跌幅(%)'] = (df['上櫃漲跌點數'] / (df['上櫃櫃買指數'] - df['上櫃漲跌點數']) * 100).round(2)
            df['上櫃成交金額(億)'] = (clean_num(df['成交金額(千元)']) / 1e5).round(2)
            tpex_dfs.append(df[['日期', '上櫃櫃買指數', '上櫃漲跌幅(%)', '上櫃成交金額(億)']].dropna(subset=['日期']))
        except Exception: continue

    if tpex_dfs:
        df_tpex_all = pd.concat(tpex_dfs, ignore_index=True).drop_duplicates(subset=['日期'], keep='last')
        df_tpex_all = df_tpex_all[df_tpex_all['日期'] <= target_date].sort_values('日期', ascending=True).reset_index(drop=True)
        for ma in [5, 10, 20, 60, 120, 240]:
            df_tpex_all[f'上櫃{ma}MA'] = df_tpex_all['上櫃櫃買指數'].rolling(ma, min_periods=ma).mean().round(2)
    else:
        df_tpex_all = pd.DataFrame(columns=['日期'])

    idx_map = dict(zip(df_twse_all['日期'], df_twse_all['上市加權指數'])) if not df_twse_all.empty else {}

    # ---------------------------------------------------------
    # 3. 累積所有【大盤融資融券餘額】檔案
    # ---------------------------------------------------------
    margin_files = sorted(glob.glob(os.path.join(DATA_DIR, "*融資融券餘額*.csv")))
    margin_rows = []
    for f in margin_files:
        f_date = extract_date_from_name(os.path.basename(f))
        if f_date == "00000000" or f_date > target_date: continue
        try:
            df_m = pd.read_csv(f, encoding='utf-8-sig')
            df_m['前日餘額_num'] = clean_num(df_m['前日餘額'])
            df_m['今日餘額_num'] = clean_num(df_m['今日餘額'])
            df_m['單日增減'] = df_m['今日餘額_num'] - df_m['前日餘額_num']
            amt_row = df_m[df_m['項目'].astype(str).str.contains('金額')].iloc[0]
            sh_row = df_m[df_m['項目'].astype(str).str.contains('融券')].iloc[0]
            margin_rows.append({
                '日期': f_date,
                '融資金額增減(億)': round(amt_row['單日增減'] / 1e5, 2),
                '融資餘額(億)': round(amt_row['今日餘額_num'] / 1e5, 2),
                '融券增減(張)': int(sh_row['單日增減']),
                '融券餘額(張)': int(sh_row['今日餘額_num'])
            })
        except Exception: continue
    df_margin_all = pd.DataFrame(margin_rows)
    if not df_existing.empty and '融資餘額(億)' in df_existing.columns:
        old_m = df_existing[['日期', '融資金額增減(億)', '融資餘額(億)', '融券增減(張)', '融券餘額(張)']].dropna(subset=['融資餘額(億)'])
        df_margin_all = pd.concat([old_m, df_margin_all], ignore_index=True).drop_duplicates(subset=['日期'], keep='last')

    # ---------------------------------------------------------
    # 4. 累積所有【三大法人期貨多空】檔案 (大台/小台/微台)
    # ---------------------------------------------------------
# ======================== 上文（保留不動） ========================
    fut_files = sorted(glob.glob(os.path.join(DATA_DIR, "*三大法人期貨多空*.csv")))
    fut_rows = []
    latest_fut_detail_df = pd.DataFrame()
# ======================== 新增區塊開始 ========================
    latest_fut_date = ""
# ======================== 新增區塊結束 ========================
# ======================== 下文（保留不動） ========================
    for f in fut_files:
        f_date = extract_date_from_name(os.path.basename(f))
        if f_date == "00000000" or f_date > target_date: continue
        try:
            df_f = pd.read_csv(f, encoding='utf-8-sig')
            c_prod, c_inst = df_f.columns[1], df_f.columns[2]
            df_f['net_tdy'] = clean_num(df_f['交易口數與契約金額_多空淨額']).fillna(0).astype(int)
            df_f['net_oi'] = clean_num(df_f['未平倉餘額_多空淨額']).fillna(0).astype(int)
            
            def get_val(prod, inst, col):
                m = df_f[(df_f[c_prod] == prod) & (df_f[c_inst] == inst)]
                return int(m[col].iloc[0]) if not m.empty else 0

            fut_rows.append({
                '日期': f_date,
                '外資大台當日淨口數': get_val('臺股期貨', '外資', 'net_tdy'),
                '外資大台未平倉(口)': get_val('臺股期貨', '外資', 'net_oi'),
                '投信大台未平倉(口)': get_val('臺股期貨', '投信', 'net_oi'),
                '自營大台未平倉(口)': get_val('臺股期貨', '自營商', 'net_oi'),
                '外資小台未平倉(口)': get_val('小型臺指期貨', '外資', 'net_oi'),
# ======================== 上文（保留不動） ========================
                '外資微台未平倉(口)': get_val('微型臺指期貨', '外資', 'net_oi'),
                '外資小微台當日淨口數': get_val('小型臺指期貨', '外資', 'net_tdy') + get_val('微型臺指期貨', '外資', 'net_tdy')
            })
# ======================== 替換區塊開始 ========================
            if f_date >= latest_fut_date:
                latest_fut_date = f_date
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
                target_prods = ['臺股期貨', '電子期貨', '金融期貨', '小型臺指期貨', '微型臺指期貨', '櫃買指數期貨', '半導體30期貨']
                df_f_sub = df_f[df_f[c_prod].isin(target_prods)].copy()
                latest_fut_detail_df = pd.DataFrame({
                    '商品名稱': df_f_sub[c_prod],
                    '身份別': df_f_sub[c_inst],
                    '當日多空淨口數': df_f_sub['net_tdy'],
                    '未平倉多方口數': clean_num(df_f_sub['未平倉餘額_多方']).fillna(0).astype(int),
                    '未平倉空方口數': clean_num(df_f_sub['未平倉餘額_空方']).fillna(0).astype(int),
                    '未平倉淨口數': df_f_sub['net_oi'],
                    '未平倉淨額(億)': (clean_num(df_f_sub['未平倉餘額_多空淨額.1']).fillna(0) / 1e5).round(2)
                })
        except Exception: continue
    df_fut_all = pd.DataFrame(fut_rows)
    if not df_existing.empty and '外資大台未平倉(口)' in df_existing.columns:
        old_f = df_existing[['日期', '外資大台當日淨口數', '外資大台未平倉(口)', '投信大台未平倉(口)', '自營大台未平倉(口)', '外資小台未平倉(口)', '外資微台未平倉(口)', '外資小微台當日淨口數']].dropna(subset=['外資大台未平倉(口)'])
        df_fut_all = pd.concat([old_f, df_fut_all], ignore_index=True).drop_duplicates(subset=['日期'], keep='last')

    # ---------------------------------------------------------
    # 5. 累積所有【選擇權 PC 比】與【選擇權最大支撐壓力區】檔案
    # ---------------------------------------------------------
    pc_files = sorted(glob.glob(os.path.join(DATA_DIR, "*選擇權PC比*.csv")))
    pc_rows = []
    for f in pc_files:
        f_date = extract_date_from_name(os.path.basename(f))
        if f_date > target_date: continue
        try:
            df_pcr = pd.read_csv(f, encoding='utf-8-sig')
            for _, r in df_pcr.iterrows():
                r_date = normalize_roc_or_west_date(r['日期']) or f_date
                if r_date <= target_date:
                    pc_rows.append({
                        '日期': r_date,
                        'PC_Ratio未平倉(%)': round(float(clean_num(pd.Series([r['買賣權未平倉量比率%']])).iloc[0]), 2),
                        'PC_Ratio成交量(%)': round(float(clean_num(pd.Series([r['買賣權成交量比率%']])).iloc[0]), 2)
                    })
        except Exception: continue
    df_pc_all = pd.DataFrame(pc_rows)
    if not df_existing.empty and 'PC_Ratio未平倉(%)' in df_existing.columns:
        old_pc = df_existing[['日期', 'PC_Ratio未平倉(%)', 'PC_Ratio成交量(%)']].dropna(subset=['PC_Ratio未平倉(%)'])
        df_pc_all = pd.concat([old_pc, df_pc_all], ignore_index=True).drop_duplicates(subset=['日期'], keep='last')

# ======================== 上文（保留不動） ========================
    opt_files = sorted(glob.glob(os.path.join(DATA_DIR, "*選擇權行情簡表*.csv")))
    opt_rows, latest_opt_detail_df = [], pd.DataFrame()
# ======================== 新增區塊開始 ========================
    latest_opt_date = ""
# ======================== 新增區塊結束 ========================
# ======================== 下文（保留不動） ========================
    for f in opt_files:
        f_date = extract_date_from_name(os.path.basename(f))
        if f_date == "00000000" or f_date > target_date: continue
        try:
            df_o = pd.read_csv(f, encoding='utf-8-sig')
            df_o.columns = [c.strip() for c in df_o.columns]
            df_o['到期月份 (週別)'] = df_o['到期月份 (週別)'].astype(str).str.strip()
            df_o['買賣權'] = df_o['買賣權'].astype(str).str.strip()
            df_o['履約價'] = pd.to_numeric(df_o['履約價'], errors='coerce')
            df_o['合計成交量'] = pd.to_numeric(df_o['*合計成交量'], errors='coerce').fillna(0).astype(int)
            df_o['未沖銷契約量'] = pd.to_numeric(df_o['*未沖銷 契約量'], errors='coerce').fillna(0).astype(int)
            df_o['最後成交價'] = df_o['最後 成交價'].astype(str).str.strip()
            df_o['漲跌%'] = df_o['漲跌%'].astype(str).str.strip()
            
            c_idx = idx_map.get(f_date, 40000.0)
            top_exps = df_o.groupby('到期月份 (週別)')['未沖銷契約量'].sum().sort_values(ascending=False).head(3).index.tolist()
            if top_exps:
                main_exp = top_exps[0]
                sub = df_o[df_o['到期月份 (週別)'] == main_exp]
                c_oi = sub[(sub['買賣權'] == 'Call') & (sub['履約價'] >= c_idx * 0.98) & (sub['履約價'] <= c_idx * 1.18)].sort_values('未沖銷契約量', ascending=False)
                p_oi = sub[(sub['買賣權'] == 'Put') & (sub['履約價'] >= c_idx * 0.88) & (sub['履約價'] <= c_idx * 1.03)].sort_values('未沖銷契約量', ascending=False)
                opt_rows.append({
                    '日期': f_date,
                    '選擇權主力合約': main_exp,
# ======================== 上文（保留不動） ========================
                    '選擇權最大Call壓力': f"{int(c_oi.iloc[0]['履約價'])}({c_oi.iloc[0]['未沖銷契約量']}口)" if not c_oi.empty else "-",
                    '選擇權最大Put支撐': f"{int(p_oi.iloc[0]['履約價'])}({p_oi.iloc[0]['未沖銷契約量']}口)" if not p_oi.empty else "-"
                })
# ======================== 替換區塊開始 ========================
                if f_date >= latest_opt_date:
                    latest_opt_date = f_date
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
                    detail_list = []
                    for exp in top_exps:
                        s_exp = df_o[df_o['到期月份 (週別)'] == exp]
                        calls_top = s_exp[(s_exp['買賣權'] == 'Call') & (s_exp['履約價'] >= c_idx * 0.98) & (s_exp['履約價'] <= c_idx * 1.18)].sort_values('未沖銷契約量', ascending=False).head(5)
                        puts_top = s_exp[(s_exp['買賣權'] == 'Put') & (s_exp['履約價'] >= c_idx * 0.88) & (s_exp['履約價'] <= c_idx * 1.03)].sort_values('未沖銷契約量', ascending=False).head(5)
                        for rk, (_, r) in enumerate(calls_top.iterrows(), 1):
                            detail_list.append({'合約期別': exp, '類型': f'Call壓力Top{rk}', '履約價': int(r['履約價']), '未沖銷契約量(口)': r['未沖銷契約量'], '合計成交量(口)': r['合計成交量'], '最後成交價': r['最後成交價'], '漲跌%': r['漲跌%']})
                        for rk, (_, r) in enumerate(puts_top.iterrows(), 1):
                            detail_list.append({'合約期別': exp, '類型': f'Put支撐Top{rk}', '履約價': int(r['履約價']), '未沖銷契約量(口)': r['未沖銷契約量'], '合計成交量(口)': r['合計成交量'], '最後成交價': r['最後成交價'], '漲跌%': r['漲跌%']})
                    latest_opt_detail_df = pd.DataFrame(detail_list)
        except Exception: continue
    df_opt_all = pd.DataFrame(opt_rows)
    if not df_existing.empty and '選擇權最大Call壓力' in df_existing.columns:
        old_opt = df_existing[['日期', '選擇權主力合約', '選擇權最大Call壓力', '選擇權最大Put支撐']].dropna(subset=['選擇權最大Call壓力'])
        df_opt_all = pd.concat([old_opt, df_opt_all], ignore_index=True).drop_duplicates(subset=['日期'], keep='last')

    # ---------------------------------------------------------
    # 💾 6. 合併為「每日往前累積歷史總表」(由近到遠排序: 20261117, 20261116...)
    # ---------------------------------------------------------
    df_macro_hist = pd.merge(df_twse_all, df_tpex_all, on='日期', how='outer')
    for sub_df in [df_margin_all, df_fut_all, df_pc_all, df_opt_all]:
        if not sub_df.empty:
            df_macro_hist = pd.merge(df_macro_hist, sub_df, on='日期', how='left')

    df_macro_hist = df_macro_hist.sort_values('日期', ascending=False).reset_index(drop=True)
    
    # 儲存累積 CSV 與 Parquet (下次執行時會自動讀取並繼續往上疊加新日期)
    df_macro_hist.to_csv(hist_csv_path, index=False, encoding='utf-8-sig')
    df_macro_hist.to_parquet(os.path.join(OUTPUT_DIR, "B00_macro_history.parquet"), index=False)

    # 提取最新一日漲跌幅回傳給 B0 個股計算「強於大盤(%)」
    macro_info = {'twse_pct': np.nan, 'tpex_pct': np.nan, 'twse_idx': 40000.0}
    if not df_macro_hist.empty:
        latest_row = df_macro_hist.iloc[0]
        macro_info['twse_pct'] = latest_row.get('上市漲跌幅(%)', np.nan)
        macro_info['tpex_pct'] = latest_row.get('上櫃漲跌幅(%)', np.nan)
        macro_info['twse_idx'] = latest_row.get('上市加權指數', 40000.0)

    # 產出 NBLM 專用 TXT (結合【每日累積歷史寬表】+【當日期權支撐壓力明細】)
    df_macro_txt = df_macro_hist.copy()
    for col in df_macro_txt.select_dtypes(include=['float32', 'float64']).columns:
        df_macro_txt[col] = df_macro_txt[col].map(lambda x: "" if pd.isna(x) else ("0" if x == 0 else f"{x:.2f}".rstrip('0').rstrip('.')))

    report_lines = [
        f"# 📊 台股大盤、資券與期權宏觀趨勢累積總表 (最新基準日: {target_date})",
        "本檔案採「每日往前累積（由近到遠排序）」設計，第一部分為跨日連續累積的【大盤、資券、期貨、PC比與最大支撐壓力歷史總表】，第二、三部分為最新交易日的【三大法人期貨明細】與【選擇權各履約價莊家防線明細】。",
        "",
        "## 一、 大盤指數、均線、資券與期權每日累積歷史總表 (由最新日期往下排列)",
        df_macro_txt.to_csv(index=False, sep='\t').strip(),
        ""
    ]
    if not latest_fut_detail_df.empty:
        report_lines.append(f"## 二、 最新交易日 ({target_date}) 三大法人期貨各商品部位明細")
        report_lines.append(latest_fut_detail_df.to_csv(index=False, sep='\t').strip())
        report_lines.append("")
    if not latest_opt_detail_df.empty:
        report_lines.append(f"## 三、 最新交易日 ({target_date}) 臺指選擇權近端莊家支撐與壓力 Top 5 明細")
        report_lines.append(latest_opt_detail_df.to_csv(index=False, sep='\t').strip())

    # 同時存一份固定檔名與一份帶日期檔名的 NBLM 宏觀檔
    out_macro_fixed = os.path.join(OUTPUT_DIR, "B00_大盤與期權宏觀趨勢_NBLM.txt")
    out_macro_dated = os.path.join(OUTPUT_DIR, f"{target_date}_B00_大盤與期權宏觀趨勢_NBLM.txt")
    report_str = "\n".join(report_lines)
    with open(out_macro_fixed, "w", encoding="utf-8") as f: f.write(report_str)
    with open(out_macro_dated, "w", encoding="utf-8") as f: f.write(report_str)
    
    print(f" └─ 🏆 已更新累積宏觀歷史表 ({len(df_macro_hist)} 日): {hist_csv_path} 與 {out_macro_dated}")
    return macro_info

# ==========================================
# 模組一：B0 價格與量能運算 (負責定錨日期)
# ==========================================
def process_b0_features(DATA_DIR, OUTPUT_DIR):
    print("▶️ [1/5] 開始處理 B0 基礎量價與多期程均線...")
    files = glob.glob(os.path.join(DATA_DIR, "*成交價*.parquet")) + glob.glob(os.path.join(DATA_DIR, "*成交價*.csv"))
    if not files: return None, None
    
    all_dfs = []
    for f in files:
        try:
            df = pd.read_parquet(f) if f.endswith('.parquet') else pd.read_csv(f, encoding='utf-8-sig', dtype=str)
            df.columns = [re.sub(r'\s+', '', str(c)) for c in df.columns]
            df = df.loc[:, ~df.columns.duplicated()]
            
# ======================== 上文（保留不動） ========================
            c_code, date_col = next((c for c in df.columns if '代號' in c), None), next((c for c in df.columns if '日期' in c), None)
            name_col = next((c for c in df.columns if c in ['名稱', '股票名稱', '證券名稱']), None)
            
# ======================== 替換區塊開始 ========================
            if c_code and date_col:
                f_date = extract_date_from_name(os.path.basename(f))
                if f_date == "00000000":
                    f_date = datetime.datetime.fromtimestamp(os.path.getmtime(f)).strftime("%Y%m%d")
                df['stock_code'] = df[c_code].astype(str).str.replace(r'\.0$', '', regex=True).str.strip()
                df['trade_date'] = df[date_col].apply(lambda x: normalize_trade_date_8(x, f_date))
                df = df.dropna(subset=['trade_date'])
                df['stock_name'] = df[name_col].astype(str).str.strip() if name_col else ""
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
                
                vol_col = next((c for c in df.columns if c in ['成交張數', '總量', '成交量', '累積成交張數', '張數']), None)
                df['成交張數_num'] = pd.to_numeric(df[vol_col].astype(str).str.replace(',', ''), errors='coerce').fillna(0) if vol_col else 0
                
                amt_col = next((c for c in df.columns if c in ['成交額(百萬)', '成交金額', '成交額', '總金額']), None)
                df['成交額_num'] = pd.to_numeric(df[amt_col].astype(str).str.replace(',', ''), errors='coerce').fillna(0) if amt_col else 0
                
                for c in ['PER', 'PBR', '成交', '漲跌幅']:
                    if c in df.columns: df[c] = pd.to_numeric(df[c].astype(str).str.replace(r'[,%]', '', regex=True), errors='coerce')
                all_dfs.append(df)
        except Exception: continue

    if not all_dfs: return None, None
    
    combined_df = pd.concat(all_dfs, ignore_index=True)
    combined_df = combined_df[~combined_df['trade_date'].fillna("").astype(str).str.lower().isin(['nan', 'nat', 'none', '', 'null'])]
    combined_df = combined_df.sort_values(by=['stock_code', 'trade_date', '成交張數_num'], ascending=[True, False, False]).drop_duplicates(subset=['stock_code', 'trade_date'], keep='first')
    
# ======================== 上文（保留不動） ========================
    unique_dates = sorted([str(d) for d in combined_df['trade_date'].unique()], reverse=True)
    if not unique_dates: return None, None
    
    latest_date = unique_dates[0]
    
# ======================== 替換區塊開始 ========================
    # 🎯 已由 normalize_trade_date_8 統一為 8 碼 YYYYMMDD，直接定錨不再硬拼系統年份
    target_date = latest_date
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
    
    df_today = combined_df[combined_df['trade_date'] == latest_date].copy()
    df_today['今日成交額(萬)'] = df_today['成交額_num'] * 100  

    periods = [5, 10, 20, 30, 45, 60, 120, 180, 240]
    for p in periods:
        p_avg = combined_df.groupby('stock_code').head(p).groupby('stock_code').agg(
            **{f'{p}日均量(張)': ('成交張數_num', 'mean'), f'{p}日均額(萬)': ('成交額_num', 'mean'), f'{p}日均價': ('成交', 'mean'), f'實際天數_{p}': ('trade_date', 'count')}
        ).reset_index()
        mask_enough = p_avg[f'實際天數_{p}'] == p
        p_avg.loc[~mask_enough, [f'{p}日均量(張)', f'{p}日均額(萬)', f'{p}日均價']] = np.nan
        p_avg.drop(columns=[f'實際天數_{p}'], inplace=True)
        p_avg[f'{p}日均額(萬)'] = p_avg[f'{p}日均額(萬)'] * 100
        
        df_today = df_today.merge(p_avg, on='stock_code', how='left')
        df_today[f'較{p}日均額增加(萬)'] = df_today['今日成交額(萬)'] - df_today[f'{p}日均額(萬)']
        df_today[f'{p}日爆發倍數'] = (df_today['今日成交額(萬)'] / df_today[f'{p}日均額(萬)'].replace(0, 0.01)).round(2)

    prev_day = combined_df.groupby('stock_code').nth(1).reset_index()[['stock_code', '成交額_num', '成交張數_num', '漲跌幅']]
    df_today = df_today.merge(prev_day.rename(columns={'成交額_num': '昨日成交額', '成交張數_num': '昨日成交量', '漲跌幅': '昨日漲跌幅'}), on='stock_code', how='left')
    df_today['成交金額日變化率(%)'] = ((df_today['成交額_num'] / df_today['昨日成交額'].replace(0, 0.01).fillna(0.01)) - 1) * 100

    tdy_pct, yst_pct = df_today['漲跌幅'].fillna(0), df_today['昨日漲跌幅'].fillna(0)
    tdy_vol, yst_vol, avg_v = df_today['成交張數_num'].fillna(0), df_today['昨日成交量'].fillna(0), df_today['5日均量(張)'].fillna(0)
    
    df_today['B0_特殊型態'] = np.select([(yst_pct >= 4.0) & (yst_vol >= 1000) & (tdy_vol <= yst_vol * 0.5) & (tdy_pct >= -2.0), (avg_v >= 500) & (tdy_vol > 0) & (tdy_vol <= avg_v * 0.3) & (tdy_pct.abs() <= 1.5)], ["🕵️ 昨強今急縮 (洗盤防守)", "💤 極致窒息量 (醞釀表態)"], default="-")
    
    ratio = tdy_vol / avg_v.replace(0, np.nan)
    v_s = np.select([ratio >= 1.5, ratio <= 0.7], ["放量", "縮量"], default="平量")
    p_s = np.select([tdy_pct >= 4.0, tdy_pct > 1.5, tdy_pct >= -1.5, tdy_pct > -4.0], ["大漲", "價升", "滯漲", "小跌"], default="大跌")
    status_map = {"放量大漲":"🚀 放量大漲", "縮量大漲":"🔒 縮量大漲", "平量大漲":"✈️ 平量大漲", "縮量價升":"📈 價升量縮", "放量滯漲":"⚠️ 放量滯漲", "平量滯漲":"⏸ 平量滯漲", "縮量小跌":"📉 縮量小跌", "放量小跌":"🛡️ 放量小跌", "平量小跌":"🥀 平量價縮", "縮量大跌":"☠ 縮量大跌", "放量大跌":"🩸 放量大跌", "平量大跌":"🕳 平量大跌"}
    df_today['B0_量價狀態'] = pd.Series(v_s + p_s).map(status_map).fillna("⚖ 溫和震盪整理").values

    # ======================== 上文（保留不動） ========================
    t_amt, m5, m10, m20 = df_today['今日成交額(萬)'].fillna(0), df_today['5日均額(萬)'].fillna(0), df_today['10日均額(萬)'].fillna(0), df_today['20日均額(萬)'].fillna(0)
    v = (m5 > 0) & (m10 > 0) & (m20 > 0)
    df_today['資金延續趨勢'] = np.select([v & (m5 > m10) & (m10 > m20), v & (t_amt > m5) & (m5 <= m10), v & (m5 < m10) & (m10 < m20), v], ["🔥 資金湧入", "⚡ 單日點火", "💧 資金退潮", "⚖️ 震盪換手"], default="⚪ 資料不足")

    # ======================== 替換區塊開始 ========================
    # 🎯 新增：5日前10日均額(萬)、10日均額_5日斜率(%) 與 B0_量能升溫狀態（純觀察標籤，不動評分）
    # combined_df 已依 stock_code 升冪、trade_date 降冪排序且去重；
    # 對有參與 latest_date 交易的個股，cumcount() 5~14 即為「5 個交易日前的 10 日視窗」
    _row_idx = combined_df.groupby('stock_code', sort=False).cumcount()
    _win_prev5 = combined_df[(_row_idx >= 5) & (_row_idx < 15)]
    m10_prev5 = (
        _win_prev5.groupby('stock_code', sort=False)
        .agg(
            **{
                '5日前10日均額(萬)': ('成交額_num', 'mean'),
                '_cnt_prev5': ('trade_date', 'count'),
            }
        )
        .reset_index()
    )
    m10_prev5.loc[m10_prev5['_cnt_prev5'] != 10, '5日前10日均額(萬)'] = np.nan
    m10_prev5['5日前10日均額(萬)'] = m10_prev5['5日前10日均額(萬)'] * 100
    df_today = df_today.merge(m10_prev5[['stock_code', '5日前10日均額(萬)']], on='stock_code', how='left')

    # ======================== 替換區塊開始 ========================
    _prev5_safe = df_today['5日前10日均額(萬)'].where(df_today['5日前10日均額(萬)'] > 0)
    df_today['10日均額_5日斜率(%)'] = (
        ((df_today['10日均額(萬)'] / _prev5_safe) - 1) * 100
    ).round(2)

    # 純量價版升溫標籤（加 t_amt >= 1500 萬排除冷門雜訊；
    # 拆開 _mult5 >= 1.0 與 < 1.0，避免縮量回測/窒息量被誤判成「放量轉弱」）
    _v5 = df_today['5日均量(張)'].fillna(0)
    _v10 = df_today['10日均量(張)'].fillna(0)
    _close = df_today['成交']
    _p10 = df_today['10日均價']
    _pct = df_today['漲跌幅'].fillna(0)
    _mult5 = df_today['5日爆發倍數'].fillna(0)
    _slope10 = df_today['10日均額_5日斜率(%)']

    _base_ok = (
        (t_amt >= 1500)
        & v & (m5 > m10) & (m10 > m20)
        & (_slope10.fillna(0) > 0)
        & (_v5 > _v10)
    )
    _price_ok = _close.notna() & _p10.notna() & (_close.fillna(0) >= _p10.fillna(0)) & (_pct >= 0)

    df_today['B0_量能升溫狀態'] = np.select(
        [
            _base_ok & _price_ok & (_mult5 >= 1.2) & (_mult5 <= 2.0),
            _base_ok & _price_ok & (_mult5 > 2.0),
            _base_ok & _price_ok & (_mult5 < 1.2),
            _base_ok & (~_price_ok) & (_mult5 >= 1.0),
            _base_ok & (~_price_ok) & (_mult5 < 1.0),
        ],
        [
            "🌡️ 溫和放量升溫",
            "🔥 放量過熱 (防隔日沖)",
            "🟡 均量墊高 (待補量)",
            "⚠️ 放量轉弱 (防出貨)",
            "🧊 縮量整理 (未站10MA/收黑)",
        ],
        default="-"
    )
    # ======================== 替換區塊結束 ========================
    # ======================== 替換區塊開始（覆蓋原本 lite_history 那 5 行） ========================
    # 🌟 同步產出前端專用 B0 全家桶（B0_lite_history / B0_歷史盤面變化 / B0_latest_calculated）
    lite_history = combined_df[['stock_code', 'trade_date', '漲跌幅']].copy()
    lite_history = lite_history.rename(columns={'stock_code': '統一代號', 'trade_date': '標準日期'})
    lite_history['標準日期'] = lite_history['標準日期'].astype(str).str.strip()
    lite_history = lite_history[lite_history['標準日期'].str.fullmatch(r'20\d{6}')]
    lite_history = lite_history.drop_duplicates(subset=['統一代號', '標準日期'], keep='last')
    lite_history.to_parquet(os.path.join(OUTPUT_DIR, "B0_lite_history.parquet"), index=False)
    lite_history.to_csv(os.path.join(OUTPUT_DIR, "B0_lite_history.csv"), index=False, encoding='utf-8-sig')

    # 1. 產出 B0_歷史盤面變化 (由完整歷史重算，保留近 60 個交易日)
    breadth_df = lite_history.assign(
        漲家數=lite_history['漲跌幅'] > 0,
        跌家數=lite_history['漲跌幅'] < 0,
        平盤數=lite_history['漲跌幅'] == 0,
        漲停數=lite_history['漲跌幅'] >= 9.5,
        跌停數=lite_history['漲跌幅'] <= -9.5
    ).groupby('標準日期')[['漲家數', '跌家數', '平盤數', '漲停數', '跌停數']].sum().reset_index()
    breadth_df = breadth_df.sort_values('標準日期', ascending=False).head(60).reset_index(drop=True)
    breadth_df.to_parquet(os.path.join(OUTPUT_DIR, "B0_歷史盤面變化.parquet"), index=False)
    breadth_df.to_csv(os.path.join(OUTPUT_DIR, "B0_歷史盤面變化.csv"), index=False, encoding='utf-8-sig')

    # 2. 產出前端相容版 B0_latest_calculated.parquet（完全保留原欄位名稱與百萬單位）
    b0_front = df_today.copy()
    b0_front['統一代號'] = b0_front['stock_code']
    b0_front['標準日期'] = latest_date
    b0_front['股價日期'] = latest_date
    b0_front['B0_原始名稱'] = b0_front['stock_name']
    b0_front['成交張數'] = b0_front['成交張數_num']
    b0_front['成交額(百萬)'] = b0_front['成交額_num']
    b0_front['成交金額日變化率'] = b0_front['成交金額日變化率(%)']

    for p in [5, 10, 20, 30, 45]:
        p_front = combined_df.groupby('stock_code').head(p).groupby('stock_code').agg(
            **{f'{p}日均量': ('成交張數_num', 'mean'), f'{p}日均額': ('成交額_num', 'mean')}
        ).reset_index()
        p_front[f'{p}日均量'] = p_front[f'{p}日均量'].round(0)
        p_front[f'{p}日均額'] = p_front[f'{p}日均額'].round(2)
        b0_front = b0_front.drop(columns=[f'{p}日均量', f'{p}日均額'], errors='ignore').merge(p_front, on='stock_code', how='left')

    front_vp_map = {
        "放量大漲": "🚀 放量大漲 (量價齊升，持續看漲)", "縮量大漲": "🔒 縮量大漲 (鎖倉高控盤，延續上漲)", "平量大漲": "✈️ 平量大漲 (一致看漲無拋壓，加速上漲)",
        "縮量價升": "📈 價升量縮 (量價背離，下方承接看拉高)", "放量滯漲": "⚠️ 放量滯漲 (拋壓增大，即將見頂反轉)", "平量滯漲": "⏸️ 平量滯漲 (拋壓增大，高位見頂)",
        "縮量小跌": "📉 縮量小跌 (主力洗盤止跌，擇機進場)", "放量小跌": "🛡️ 放量小跌 (見底信號，越跌越買反轉)", "平量小跌": "🥀 平量價縮 (下跌中繼，弱反彈信號)",
        "縮量大跌": "☠️ 縮量大跌 (一致看空無承接，加速下跌)", "放量大跌": "🩸 放量大跌 (跟風砸盤，高位出貨持續跌)", "平量大跌": "🕳️ 平量大跌 (一致看空無承接，加速下跌)"
    }
    _f_avg5 = b0_front['5日均量'].fillna(0)
    _f_vol = b0_front['成交張數_num'].fillna(0)
    _f_pct = b0_front['漲跌幅'].fillna(0)
    _f_ratio = _f_vol / _f_avg5.replace(0, np.nan)
    _f_vs = np.select([_f_ratio >= 1.5, _f_ratio <= 0.7], ["放量", "縮量"], default="平量")
    _f_ps = np.select([_f_pct >= 4.0, _f_pct > 1.5, _f_pct >= -1.5, _f_pct > -4.0], ["大漲", "價升", "滯漲", "小跌"], default="大跌")
    _f_comb = pd.Series(_f_vs) + pd.Series(_f_ps)
    b0_front['B0_量價狀態'] = np.where((_f_avg5 == 0) | (_f_vol == 0), "⚪ 無明顯動能", _f_comb.map(front_vp_map).fillna("⚖️ 溫和震盪整理"))

    for _nc in ['排名', '漲跌價', '昨收', '開盤', '最高', '最低', '振幅(%)', '合計買賣超張數', '外資持有(千張)', '外資持股(%)', '外資買賣超張數', '投信買賣超張數', '自營買賣超張數']:
        if _nc in b0_front.columns:
            b0_front[_nc] = pd.to_numeric(b0_front[_nc].astype(str).str.replace(r'[,%]', '', regex=True), errors='coerce')

    b0_front_path = os.path.join(OUTPUT_DIR, "B0_latest_calculated.parquet")
    try:
        b0_front.to_parquet(b0_front_path, index=False)
    except Exception:
        for _oc in b0_front.select_dtypes(include=['object']).columns:
            b0_front[_oc] = b0_front[_oc].fillna("").astype(str)
        b0_front.to_parquet(b0_front_path, index=False)
    print(f" └─ 🏆 已同步產出前端 B0 全家桶（B0_latest_calculated / B0_lite_history / B0_歷史盤面變化 共 {len(breadth_df)} 日）")

    base_cols = [
        'stock_code', 'stock_name', 'trade_date', '成交', '漲跌幅', 'PER', 'PBR',
        '成交張數_num', '今日成交額(萬)', '成交金額日變化率(%)',
        'B0_量價狀態', 'B0_特殊型態', '資金延續趨勢',
        '5日前10日均額(萬)', '10日均額_5日斜率(%)', 'B0_量能升溫狀態',
    ]
    # ======================== 替換區塊結束 ========================

    dynamic_cols = []
    for p in periods: dynamic_cols.extend([f'{p}日均價', f'{p}日均額(萬)', f'{p}日均量(張)', f'較{p}日均額增加(萬)', f'{p}日爆發倍數'])
        
    return df_today[[c for c in (base_cols + dynamic_cols) if c in df_today.columns]].copy(), target_date
# ==========================================
# 模組二：B1 法人軌跡與籌碼結構運算 (嚴格對齊時間與防呆相減)
# ==========================================
def process_b1_features(DATA_DIR, target_date):
    print(f"▶️ [2/5] 開始處理 B1 法人軌跡與籌碼結構 (對齊基準日: {target_date})...")
    b1_alerts = []

    # 🛡️ 防線 1：直接檢查 GitHub 遠端 Commit 時間
    gh_status = check_github_b1_commit_date(target_date)
    print(f" └─ {gh_status}")
    if gh_status.startswith("⚠️"):
        b1_alerts.append(gh_status)

    def get_aligned_history(files, allow_fallback=False):
        valid = sorted([f for f in files if extract_date_from_name(f) <= target_date], key=extract_date_from_name, reverse=True)
        if not valid:
            return [], False, ""
        latest_d = extract_date_from_name(valid[0])
        if latest_d != target_date:
            if allow_fallback:
                return valid, True, latest_d
            return [], False, ""
        return valid, False, latest_d

    f_up_history, _, _ = get_aligned_history(glob.glob(os.path.join(DATA_DIR, "*JSON_History.csv")), allow_fallback=False)
    f_down_history, down_is_stale, down_actual_date = get_aligned_history(glob.glob(os.path.join(DATA_DIR, "*Down_History.csv")), allow_fallback=True)
    f_foreign_ratio, _, _ = get_aligned_history(glob.glob(os.path.join(DATA_DIR, "*外資持股比例*.parquet")) + glob.glob(os.path.join(DATA_DIR, "*外資持股比例*.csv")), allow_fallback=False)

    # 🛡️ 防線 2A：檢查本地 JSON_History / Down_History 是否缺檔或降級墊檔
    if not f_up_history:
        b1_alerts.append(f"❌ [本地缺檔] 找不到 {target_date} 的 *JSON_History.csv，正向持股與軌跡動態將缺失！")
    if not f_down_history:
        b1_alerts.append(f"❌ [本地缺檔] 完全找不到任何 *Down_History.csv，衰退持股與負向區塊將缺失！")
    elif down_is_stale:
        b1_alerts.append(f"⚠️ [衰退降級墊檔] 找不到 {target_date} 的 *Down_History.csv，暫以 {down_actual_date} 舊檔墊檔並標註日期！")    

    df_up, df_down, df_fi, d_cols = pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), []
    
    def agg_sections_func(x):
        valid_x = set()
        for val in x:
            if pd.notna(val) and str(val).strip() != "":
                for p in str(val).split(','): valid_x.add(p.strip())
        return ",".join([s for s in ['5日', '20日', '60日', '120日'] if s in valid_x])

    for i, file in enumerate(f_up_history[:30]):
        try:
            df = pd.read_csv(file, encoding='utf-8-sig')
            df.columns = [str(c).replace(" ", "").strip() for c in df.columns]
            if '股票代號' not in df.columns: continue
            df['stock_code'] = df['股票代號'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip().str.zfill(4)
            df['法人持股'] = pd.to_numeric(df['法人持股'], errors='coerce')
            if '上榜區塊' not in df.columns: df['上榜區塊'] = ""
            
            # 對齊 b1_page.py：防止單日重複代號並固定區塊排序
            df = df.groupby('stock_code', as_index=False).agg({'法人持股': 'max', '上榜區塊': agg_sections_func})
            
            if i == 0:
                df.rename(columns={'法人持股': 'B1_正向_法人持股(%)', '上榜區塊': 'B1_正向上榜區塊'}, inplace=True)
                df_up, d_cols = df, ['B1_正向_法人持股(%)']
            else:
                col_name, sec_name = f'持股%_{i}', f'區塊_{i}'
                df = df[['stock_code', '法人持股', '上榜區塊']].rename(columns={'法人持股': col_name, '上榜區塊': sec_name})
                if df_up.empty:
                    df_up = df
                else:
                    df_up = pd.merge(df_up, df, on='stock_code', how='outer')
                d_cols.append(col_name)
        except Exception: pass
    for c in d_cols: 
        if c in df_up.columns: df_up[c] = pd.to_numeric(df_up[c], errors='coerce')
    for i, file in enumerate(f_down_history[:2]):
        try:
            df = pd.read_csv(file, encoding='utf-8-sig')
            df.columns = [str(c).replace(" ", "").strip() for c in df.columns]
            df['stock_code'] = df['股票代號'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip().str.zfill(4)
            df = df.drop_duplicates(subset=['stock_code'], keep='first')
            if i == 0:
                df.rename(columns={'法人持股': 'B1_衰退_法人持股(%)', '上榜區塊': 'B1_負向上榜區塊', '累積衰退': 'B1_累積衰退(%)'}, inplace=True)
                if down_is_stale and 'B1_負向上榜區塊' in df.columns:
                    mmdd = f"{down_actual_date[4:6]}/{down_actual_date[6:8]}"
                    df['B1_負向上榜區塊'] = df['B1_負向上榜區塊'].fillna("").astype(str).apply(
                        lambda x: f"{x.strip()}(舊{mmdd})" if x.strip() else ""
                    )
                df_down = df
            elif not down_is_stale:
                # 只有當衰退檔是今日最新檔時，才併入 T-1 算 1日△Change 與重複率
                df_t1 = df[['stock_code', '法人持股']].rename(columns={'法人持股': 'B1_衰退_法人持股(%)_T1'})
                df_down = pd.merge(df_down, df_t1, on='stock_code', how='left')
        except Exception: pass

    for i, file in enumerate(f_foreign_ratio[:2]):
        try:
            df = pd.read_parquet(file) if file.endswith('.parquet') else pd.read_csv(file, encoding='utf-8-sig')
            df.columns = [str(c).replace(" ", "").replace("\n", "").strip() for c in df.columns]
            if i == 0:
                keep = {c: 'stock_code' if '代號' in c else ('B1_外資持股(%)' if '外資持股(%)' in c else ('B1_外資買賣超張數' if '外資買賣超張數' in c else ('B1_投信買賣超張數' if '投信買賣超張數' in c else ('B1_自營買賣超張數' if '自營買賣超張數' in c else ('B1_合計買賣超張數' if '合計買賣超張數' in c else ('B1_外資持有(千張)' if '外資持有(千張)' in c else None)))))) for c in df.columns}
                keep = {k: v for k, v in keep.items() if v}
                df_fi = df.rename(columns=keep)
                df_fi['stock_code'] = df_fi['stock_code'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip().str.zfill(4)
                for col in keep.values():
                    if col != 'stock_code': df_fi[col] = pd.to_numeric(df_fi[col].astype(str).str.replace(r'[%,\s]', '', regex=True), errors='coerce')
                df_fi = df_fi[list(keep.values())]
            else:
                id_col, val_col = next((c for c in df.columns if '代號' in c), None), next((c for c in df.columns if '外資持股' in c), None)
                if id_col and val_col:
                    df_t1 = df[[id_col, val_col]].rename(columns={id_col: 'stock_code', val_col: 'B1_外資持股(%)_T1'})
                    df_t1['stock_code'] = df_t1['stock_code'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip().str.zfill(4)
                    df_t1['B1_外資持股(%)_T1'] = pd.to_numeric(df_t1['B1_外資持股(%)_T1'].astype(str).str.replace(r'[%,\s]', '', regex=True), errors='coerce')
                    df_fi = pd.merge(df_fi, df_t1, on='stock_code', how='left')
        except Exception: pass

    dfs = [df for df in [df_up, df_down, df_fi] if not df.empty]
    if not dfs: return None, b1_alerts  # 🛡️ 同步回傳 b1_alerts
    master_b1 = dfs[0]
    for df in dfs[1:]: master_b1 = pd.merge(master_b1, df, on='stock_code', how='outer')

    master_b1['B1_正向上榜區塊'] = master_b1['B1_正向上榜區塊'].fillna("") if 'B1_正向上榜區塊' in master_b1.columns else ""
    master_b1['B1_負向上榜區塊'] = master_b1['B1_負向上榜區塊'].fillna("") if 'B1_負向上榜區塊' in master_b1.columns else ""
    pos_hold = master_b1['B1_正向_法人持股(%)'] if 'B1_正向_法人持股(%)' in master_b1.columns else pd.Series(np.nan, index=master_b1.index)
    neg_hold = master_b1['B1_衰退_法人持股(%)'] if 'B1_衰退_法人持股(%)' in master_b1.columns else pd.Series(np.nan, index=master_b1.index)
    master_b1['B1_總法人持股(%)'] = pos_hold.combine_first(neg_hold)
    
    yesterday_holding = master_b1.get('持股%_1', pd.Series(np.nan, index=master_b1.index)).combine_first(
        master_b1.get('B1_衰退_法人持股(%)_T1', pd.Series(np.nan, index=master_b1.index))
    )
    master_b1['B1_1日△Change'] = np.where(
        master_b1['B1_總法人持股(%)'].notna() & yesterday_holding.notna() & (yesterday_holding > 0),
        master_b1['B1_總法人持股(%)'] - yesterday_holding,
        np.nan
    )

    if 'B1_外資持股(%)' in master_b1.columns:
        master_b1['B1_估內資持股(%)'] = (master_b1['B1_總法人持股(%)'] - master_b1['B1_外資持股(%)']).clip(lower=0)
        if 'B1_外資持股(%)_T1' in master_b1.columns: 
            master_b1['B1_外資1日△Change'] = np.where(
                master_b1['B1_外資持股(%)'].notna() & master_b1['B1_外資持股(%)_T1'].notna() & (master_b1['B1_外資持股(%)_T1'] > 0),
                master_b1['B1_外資持股(%)'] - master_b1['B1_外資持股(%)_T1'],
                np.nan
            )

    json_dfs = fetch_github_json_all()
    if not json_dfs:  # 🛡️ 額外防護：若網路中斷抓不到 GitHub JSON
        b1_alerts.append("❌ [GitHub 抓取失敗] 無法連線取得 5/20/60/120 日法人變動榜單 JSON！")

    for d in [5, 20, 60, 120]:
        if d in json_dfs and not json_dfs[d].empty: master_b1 = pd.merge(master_b1, json_dfs[d], on='stock_code', how='left')
        else: master_b1[f'B1_{d}日△Change'] = master_b1[f'B1_{d}日排名'] = np.nan

    # 🚀 尋找「前一個交易日」的 master_features 來抓取前一日排名
    prev_files = sorted([f for f in glob.glob(os.path.join(DATA_DIR, "*master_features*.parquet")) + glob.glob(os.path.join(DATA_DIR, "*master_features*.csv")) 
                         if extract_date_from_name(os.path.basename(f)) < target_date], key=lambda x: extract_date_from_name(os.path.basename(x)), reverse=True)
    
    df_prev_ranks = pd.DataFrame(columns=['stock_code'])
    if prev_files:
        try:
            f_prev = prev_files[0]
            df_prev = pd.read_parquet(f_prev) if f_prev.endswith('.parquet') else pd.read_csv(f_prev, dtype=str)
            code_col = 'stock_code' if 'stock_code' in df_prev.columns else ('統一代號' if '統一代號' in df_prev.columns else None)
            
            if code_col:
                rank_cols = [code_col] + [f'B1_{d}日排名' for d in [5, 20, 60, 120] if f'B1_{d}日排名' in df_prev.columns]
                df_prev_ranks = df_prev[rank_cols].copy()
                df_prev_ranks = df_prev_ranks.rename(columns={code_col: 'stock_code'})
                df_prev_ranks['stock_code'] = df_prev_ranks['stock_code'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip().str.zfill(4)
                df_prev_ranks = df_prev_ranks.rename(columns={f'B1_{d}日排名': f'B1_{d}日前一日排名' for d in [5, 20, 60, 120]})
        except Exception: pass

    if not df_prev_ranks.empty:
        master_b1 = pd.merge(master_b1, df_prev_ranks, on='stock_code', how='left')

    # 🚀 計算最新的 B1_X日△排名
    for d in [5, 20, 60, 120]:
        col_today = f'B1_{d}日排名'
        col_yest = f'B1_{d}日前一日排名'
        col_delta = f'B1_{d}日△排名'
        
        if col_today not in master_b1.columns: master_b1[col_today] = np.nan
        if col_yest not in master_b1.columns: master_b1[col_yest] = np.nan
        
        master_b1[col_today] = pd.to_numeric(master_b1[col_today], errors='coerce')
        master_b1[col_yest] = pd.to_numeric(master_b1[col_yest], errors='coerce')
        
        def calc_b1_rank_delta(row):
            t = row[col_today]
            y = row[col_yest]
            if pd.isna(t): return "-" # 本日未進榜
            if pd.isna(y): return "🆕 新進榜" # 昨天沒進榜，今天進榜
            diff = y - t # 排名數字變小表示上升 (例如昨5 今2 -> 5-2 = +3)
            if diff > 0: return f"🔺 +{int(diff)}"
            elif diff < 0: return f"🔻 {int(diff)}"
            else: return "➖ 0"
            
        master_b1[col_delta] = master_b1.apply(calc_b1_rank_delta, axis=1)

    if 'B1_外資持有(千張)' in master_b1.columns and 'B1_外資持股(%)' in master_b1.columns:
        master_b1['估算總發行張數'] = np.where(master_b1['B1_外資持股(%)'] > 0, (master_b1['B1_外資持有(千張)'] * 1000) / (master_b1['B1_外資持股(%)'] / 100), np.nan)

    # 🌟 完整移植 b1_page.py 的「最新動態」邏輯 + 原有多空定調
    def evaluate_b1_full_dynamics(r):
        pos_sec = str(r.get('B1_正向上榜區塊', '')) if pd.notna(r.get('B1_正向上榜區塊')) else ''
        neg_sec = str(r.get('B1_負向上榜區塊', '')) if pd.notna(r.get('B1_負向上榜區塊')) else ''
        
        # 1. 原有的多空宏觀定調
        if pos_sec and neg_sec:
            base_tag = "⚠️ 多空交戰 (籌碼分歧)"
        elif pos_sec:
            if '120日' in pos_sec or '60日' in pos_sec: base_tag = "👑 長線吸籌"
            elif '20日' in pos_sec: base_tag = "🔥 波段佈局"
            else: base_tag = "🚀 短線點火"
        elif neg_sec:
            if any(k in neg_sec for k in ['120日', '60日', '30日', '20日']): base_tag = "☠️ 長線提款"
            else: base_tag = "🩸 短線棄守"
        else:
            base_tag = "⚪ 無明顯軌跡"

        # 2. b1_page.py 的「最新動態」運算 (將未上榜的 NaN 視為 0.0)
        vals = [float(r[c]) if (c in r and pd.notna(r[c])) else 0.0 for c in d_cols]
        
        # 若過去 30 天從未出現在正向榜單，直接回傳原有定調
        if not any(v > 0 for v in vals):
            return base_tag
            
        if len(vals) < 2:
            b1_trend = "⚪ 資料不足"
        else:
            dynamics = []
            v0, v1 = vals[0], vals[1]
            diff1 = v0 - v1
            if diff1 > 0:
                is_slowing = False
                if len(vals) >= 3:
                    v2 = vals[2]
                    if v0 > v1 > v2 > 0:
                        dynamics.append("🪜 階梯吸籌")
                    elif len(vals) >= 4 and v0 >= v1 >= v2 >= vals[3] > 0 and v0 > vals[3]:
                        dynamics.append("🛡️ 穩健吸籌")
                    if v1 != 0 and v2 != 0 and diff1 < (v1 - v2):
                        dynamics.append("⚠️ 趨緩")
                        is_slowing = True
                if not is_slowing:
                    dynamics.append("📈 上升")
            elif diff1 < 0:
                dynamics.append("📉 下降")
            else:
                dynamics.append("🔄 持平")

            today_list = [s for s in pos_sec.split(',') if s]
            yest_sec = str(r.get('區塊_1', '')) if pd.notna(r.get('區塊_1')) else ''
            yest_list = [s for s in yest_sec.split(',') if s]

            if v0 > 0 and v1 == 0 and any(v > 0 for v in vals[2:]):
                dynamics.append("🔄 洗盤回歸")
            if 1 <= len(yest_list) <= 3 and len(today_list) > len(yest_list):
                new_entries = [i for i in today_list if i not in yest_list]
                tags = [tag for tag, key in [('🔴5日', '5日'), ('🟡20日', '20日'), ('🟢60日', '60日'), ('🔵120日', '120日')] if any(key in item for item in new_entries)]
                if tags:
                    dynamics.append(f"🚀 衝進{'、'.join(tags)}榜單")
            b1_trend = " | ".join(dynamics)

        # 💡 組合輸出：若原本是「⚪ 無明顯軌跡」(例如昨在榜、今掉出榜)，直接顯示 b1_trend (如：📉 下降)
        if base_tag == "⚪ 無明顯軌跡":
            return b1_trend
        return f"{base_tag} | {b1_trend}"

    # ======================== 上文（保留不動） ========================
    master_b1['B1_法人軌跡動態'] = master_b1.apply(evaluate_b1_full_dynamics, axis=1)

    # ======================== 替換區塊開始 ========================
    # 🛡️ 防線 2B：分別檢查【正向 JSON_History】與【衰退 Down_History】是否與前一日重複
    pos_info, dn_info = "無前日對照", "無前日對照"

    # (1) 正向榜獨立檢核：直接比對今日 B1_正向_法人持股(%) vs 昨日 持股%_1
    if 'B1_正向_法人持股(%)' in master_b1.columns and '持股%_1' in master_b1.columns:
        pos_t0 = pd.to_numeric(master_b1['B1_正向_法人持股(%)'], errors='coerce')
        pos_t1 = pd.to_numeric(master_b1['持股%_1'], errors='coerce')
        pos_valid = pos_t0.notna() & pos_t1.notna()
        if pos_valid.sum() >= 20:
            pos_same_ratio = ((pos_t0[pos_valid] - pos_t1[pos_valid]).abs() < 1e-6).mean() * 100
            pos_info = f"{pos_same_ratio:.1f}% ({pos_valid.sum()}檔)"
            if pos_same_ratio >= 90.0:
                b1_alerts.append(
                    f"❌ [正向 B1 舊資料重複] *JSON_History.csv 重疊 {pos_valid.sum()} 檔中有 {pos_same_ratio:.1f}% 與前一日完全相同，正向檔抓到昨日舊資料！"
                )

    # (2) 衰退榜獨立檢核：直接比對今日 B1_衰退_法人持股(%) vs 昨日 B1_衰退_法人持股(%)_T1
    if 'B1_衰退_法人持股(%)' in master_b1.columns and 'B1_衰退_法人持股(%)_T1' in master_b1.columns:
        dn_t0 = pd.to_numeric(master_b1['B1_衰退_法人持股(%)'], errors='coerce')
        dn_t1 = pd.to_numeric(master_b1['B1_衰退_法人持股(%)_T1'], errors='coerce')
        dn_valid = dn_t0.notna() & dn_t1.notna()
        if dn_valid.sum() >= 20:
            dn_same_ratio = ((dn_t0[dn_valid] - dn_t1[dn_valid]).abs() < 1e-6).mean() * 100
            dn_info = f"{dn_same_ratio:.1f}% ({dn_valid.sum()}檔)"
            if dn_same_ratio >= 90.0:
                b1_alerts.append(
                    f"❌ [衰退 B1 舊資料重複] *Down_History.csv 重疊 {dn_valid.sum()} 檔中有 {dn_same_ratio:.1f}% 與前一日完全相同，衰退檔抓到昨日舊資料！"
                )

    print(f" └─ 🔍 本地歷史前日重複率：正向 {pos_info} ｜ 衰退 {dn_info}")
    # ======================== 替換區塊結束 ========================

    # 🛡️ 防線 3：檢查 GitHub 5日榜單排名是否與前一日完全停滯（防 11/25 與 11/30）
    if 'B1_5日排名' in master_b1.columns and 'B1_5日△排名' in master_b1.columns:
        ranked_5d = master_b1[master_b1['B1_5日排名'].notna()]
        if len(ranked_5d) >= 20:
            zero_rank_ratio = (ranked_5d['B1_5日△排名'] == '➖ 0').mean() * 100
            if zero_rank_ratio >= 90.0:
                b1_alerts.append(
                    f"❌ [GitHub 榜單未更新] B1_5日榜單 {len(ranked_5d)} 檔中有 {zero_rank_ratio:.1f}% 排名變化全為「➖ 0」，GitHub 後台尚未更新！"
                )

    # 清除 30 天的過程欄位，保持 master_features 乾淨
    sec_drop = [f'區塊_{i}' for i in range(1, 30)]
    cols_drop = [c for c in d_cols if c != 'B1_正向_法人持股(%)'] + sec_drop + ['B1_衰退_法人持股(%)_T1', 'B1_總法人持股(%)_T1', 'B1_外資持股(%)_T1']
    master_b1.drop(columns=[c for c in cols_drop if c in master_b1.columns], inplace=True)
    return master_b1, b1_alerts  # 🛡️ 同步回傳 b1_alerts

# ==========================================
# 模組三：B2/B3 法人佔比與連續買賣運算 (嚴格對齊時間)
# ==========================================
def process_b2_category(files, category_name, base_keyword, short_type, is_sell_only, target_date):
    if not files: return pd.DataFrame()
    date_files = defaultdict(list)
    for f in files: 
        d = extract_date_from_name(f)
        if d <= target_date: date_files[d].append(f)
        
    sorted_dates = sorted(date_files.keys(), reverse=True)[:10] 
    
    if not sorted_dates or sorted_dates[0] != target_date: return pd.DataFrame()
    
    base_df = None
    timeframes = ['當日', '2日', '3日', '5日', '10日', '1個月', '3個月', '半年']
    
    for idx, d in enumerate(sorted_dates):
        daily_dfs = []
        for f in date_files[d]:
            try:
                df = pd.read_csv(f, encoding='utf-8-sig')
                df.columns = [str(c).replace(" ", "").replace("\n", "").strip() for c in df.columns]
                id_col = next((c for c in df.columns if '代號' in c), df.columns[0])
                df = df.rename(columns={id_col: 'stock_code'})
                df['stock_code'] = df['stock_code'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip()
                daily_dfs.append(df)
            except: continue
                
        if not daily_dfs: continue
        df_combined = pd.concat(daily_dfs, ignore_index=True).drop_duplicates(subset=['stock_code'], keep='first')
        
        col_mapping = {next((c for c in df_combined.columns if tf in c and base_keyword in c), None): f'B2_{category_name}_{tf}佔{short_type}(%)' for tf in timeframes}
        col_mapping = {k: v for k, v in col_mapping.items() if k}
        
        if idx == 0:
            base_df = df_combined[['stock_code'] + list(col_mapping.keys())].rename(columns=col_mapping).copy()
        else:
            if base_df is not None:
                new_codes = df_combined[~df_combined['stock_code'].isin(base_df['stock_code'])][['stock_code']].copy()
                for new_col in col_mapping.values(): new_codes[new_col] = np.nan
                base_df = pd.concat([base_df, new_codes], ignore_index=True)

    if base_df is None or base_df.empty: return pd.DataFrame()
    for c in [c for c in base_df.columns if '(%)' in c]: base_df[c] = pd.to_numeric(base_df[c], errors='coerce')
    
    c_tdy, c_5d = f'B2_{category_name}_當日佔{short_type}(%)', f'B2_{category_name}_5日佔{short_type}(%)'
    def eval_cont(row):
        t, v5 = row.get(c_tdy, np.nan), row.get(c_5d, np.nan)
        if pd.isna(t) and pd.isna(v5): return "⚪ 榜外無動靜"
        if is_sell_only:
            if pd.isna(t) and v5 > 0: return "📈 掉出賣榜 (賣壓減輕)"
            if pd.isna(v5) and t > 0: return "⚠️ 突擊賣榜 (警戒賣壓)"
            if t > 0: return "🚨 賣壓加劇" if t > v5 else "📉 賣壓趨緩"
            return "🔄 持平"
        else:
            if pd.isna(t): return "📉 掉出買榜 (籌碼鬆動)" if v5 > 0 else "📈 掉出賣榜 (賣壓減輕)" if v5 < 0 else "⚪ 榜外無動靜"
            if pd.isna(v5): return "🆕 突擊買榜" if t > 0 else "⚠️ 突擊賣榜" if t < 0 else "🔄 持平"
            if t > 0: return "🔥 轉賣為買 (強力反轉)" if v5 < 0 else "🔥 強延續" if t > v5 else "⚠️ 買盤趨緩"
            if t < 0: return "🚨 轉買為賣 (提防倒貨)" if v5 > 0 else "🚨 劇烈倒貨" if abs(t) > abs(v5) else "📉 調節洗盤"
            return "🔄 持平"
    base_df[f'B2_{category_name}{short_type}動態'] = base_df.apply(eval_cont, axis=1)
    return base_df

def process_institutional_volume(files, target_date):
    valid_files = [f for f in files if extract_date_from_name(f) == target_date]
    if not valid_files: return pd.DataFrame()
    
    all_dfs = []
    for f in valid_files:
        try:
            df = pd.read_parquet(f) if f.endswith('.parquet') else pd.read_csv(f, encoding='utf-8-sig')
            df.columns = [str(c).replace(" ", "").replace("\n", "").strip() for c in df.columns]
            id_col = next((c for c in df.columns if '代號' in c), None)
            if id_col:
                df = df.rename(columns={id_col: 'stock_code'})
                df['stock_code'] = df['stock_code'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip()
                all_dfs.append(df)
        except: continue
    if not all_dfs: return pd.DataFrame()
    combined = pd.concat(all_dfs, ignore_index=True)
    
    t_cols = {'外資買賣超張數': 'B2_外資買賣超(張)', '投信買賣超張數': 'B2_投信買賣超(張)', '自營買賣超張數': 'B2_自營買賣超(張)', '合計買賣超張數': 'B2_三大法人買賣超(張)'}
    keep, rename = ['stock_code'], {}
    for raw, new in t_cols.items():
        if raw in combined.columns:
            keep.append(raw); rename[raw] = new
            combined[raw] = pd.to_numeric(combined[raw], errors='coerce').fillna(0)
    return combined[keep].rename(columns=rename).copy()

def process_b3_continuous(files, target_date):
    if not files: return pd.DataFrame()
    f_day = [f for f in files if "日" in os.path.basename(f) and "週" not in os.path.basename(f)]
    f_week = [f for f in files if "週" in os.path.basename(f) or "wk" in os.path.basename(f).lower()]
    
    def proc_sub(sub_files, is_daily):
        valid = [f for f in sub_files if extract_date_from_name(f) <= target_date]
        if not valid: return pd.DataFrame()
        latest = sorted([extract_date_from_name(f) for f in valid], reverse=True)[0]
        
        if latest != target_date: return pd.DataFrame()
        
        latest_files = [f for f in valid if extract_date_from_name(f) == target_date]
        all_dfs = []
        for f in latest_files:
            try:
                df = pd.read_csv(f, encoding='utf-8-sig')
                df.columns = [str(c).replace(" ", "").replace("\n", "").strip() for c in df.columns]
                id_col = next((c for c in df.columns if '代號' in c), df.columns[0])
                df = df.rename(columns={id_col: 'stock_code'})
                df['stock_code'] = df['stock_code'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip()
                all_dfs.append(df)
            except: continue
        if not all_dfs: return pd.DataFrame()
        combined = pd.concat(all_dfs, ignore_index=True).drop_duplicates(subset=['stock_code'], keep='first')
        
        cols, rename = ['stock_code'], {}
        for inst in ['外資', '投信', '自營商', '三大法人']:
            t_col, v_col, pv_col, pi_col = f"{inst}連續買賣{'日' if is_daily else '週'}數", f"{inst}連續買賣張數", f"{inst}連續買賣佔成交(%)", f"{inst}連續買賣佔發行量(%)"
            if t_col in combined.columns: cols.append(t_col); rename[t_col] = f"B3_{inst}連買{'日' if is_daily else '週'}數"
            if v_col in combined.columns: cols.append(v_col); rename[v_col] = f"B3_{inst}連買{'日' if is_daily else '週'}張數"
            if pv_col in combined.columns: cols.append(pv_col); rename[pv_col] = f"B3_{inst}連買{'日' if is_daily else '週'}佔成交(%)"
            if pi_col in combined.columns: cols.append(pi_col); rename[pi_col] = f"B3_{inst}連買{'日' if is_daily else '週'}佔發行(%)"
                
        df_res = combined[cols].rename(columns=rename).copy()
        
        for inst in ['外資', '投信', '自營商', '三大法人']:
            col = f"B3_{inst}連買{'日' if is_daily else '週'}數"
            if col in df_res.columns:
                df_res[col] = pd.to_numeric(df_res[col], errors='coerce').fillna(0)
                for pct in [f"B3_{inst}連買{'日' if is_daily else '週'}佔成交(%)", f"B3_{inst}連買{'日' if is_daily else '週'}佔發行(%)"]:
                    if pct in df_res.columns: df_res[pct] = pd.to_numeric(df_res[pct], errors='coerce').fillna(0.0)
                conds = [df_res[col] >= 10, df_res[col] >= 5, df_res[col] > 0, df_res[col] <= -10, df_res[col] <= -5, df_res[col] < 0]
                choices = ["🔥 波段認養", "⚡ 買盤點火", "🆕 試單觀察", "☠️ 終極棄養", "🩸 賣盤連環", "📉 試單轉賣"] if is_daily else ["👑 長線主控", "🚀 趨勢加溫", "🌱 週線發動", "🕳 長線棄守", "⚠️ 趨勢破底", "🥀 週線轉弱"]
                df_res[f"B3_{inst}{'日' if is_daily else '週'}連買動態"] = np.select(conds, choices, default="⚪ 無連續動作")
        return df_res

    df_d, df_w = proc_sub(f_day, True), proc_sub(f_week, False)
    if not df_d.empty and not df_w.empty: return pd.merge(df_d, df_w, on='stock_code', how='outer')
    return df_d if not df_d.empty else df_w

def process_b2_b3_features(DATA_DIR, target_date):
    print(f"▶️ [3/5] 開始處理 B2/B3 法人佔比與連續買賣 (對齊基準日: {target_date})...")
    f_21 = glob.glob(os.path.join(DATA_DIR, "*外資買超佔成交比*.csv")) + glob.glob(os.path.join(DATA_DIR, "*外資賣超佔成交比*.csv"))
    f_22 = glob.glob(os.path.join(DATA_DIR, "*投信買超佔成交比*.csv")) + glob.glob(os.path.join(DATA_DIR, "*投信賣超佔成交比*.csv"))
    f_23 = glob.glob(os.path.join(DATA_DIR, "*外資買超佔發行張數*.csv")) + glob.glob(os.path.join(DATA_DIR, "*外資賣超佔發行張數*.csv"))
    f_24 = glob.glob(os.path.join(DATA_DIR, "*投信買超佔發行張數*.csv")) + glob.glob(os.path.join(DATA_DIR, "*投信賣超佔發行張數*.csv"))
    f_25, f_26 = glob.glob(os.path.join(DATA_DIR, "*外資賣出佔成交比*.csv")), glob.glob(os.path.join(DATA_DIR, "*投信賣出佔成交比*.csv"))
    f_27 = glob.glob(os.path.join(DATA_DIR, "*三大法人買超佔成交比*.csv")) + glob.glob(os.path.join(DATA_DIR, "*三大法人賣超佔成交比*.csv"))
    f_vol = glob.glob(os.path.join(DATA_DIR, "*三大法人累計買超*.parquet")) + glob.glob(os.path.join(DATA_DIR, "*三大法人累計買超*.csv"))
    f_b3 = glob.glob(os.path.join(DATA_DIR, "*連續買*.csv"))
    
    dfs = [
        process_b2_category(f_21, "外資", "買賣超佔成交", "成交", False, target_date),
        process_b2_category(f_22, "投信", "買賣超佔成交", "成交", False, target_date),
        process_b2_category(f_23, "外資", "買賣超佔發行", "發行", False, target_date),
        process_b2_category(f_24, "投信", "買賣超佔發行", "發行", False, target_date),
        process_b2_category(f_25, "外資賣出", "賣出佔成交", "成交", True, target_date),
        process_b2_category(f_26, "投信賣出", "賣出佔成交", "成交", True, target_date),
        process_b2_category(f_27, "三大法人", "買賣超佔成交", "成交", False, target_date),
        process_institutional_volume(f_vol, target_date),
        process_b3_continuous(f_b3, target_date)
    ]
    dfs = [d for d in dfs if not d.empty]
    if not dfs: return None
    
    master_b23 = dfs[0]
    for d in dfs[1:]: master_b23 = pd.merge(master_b23, d, on='stock_code', how='outer')
    
    master_b23 = master_b23.fillna({c: "⚪ 榜外/無資料" for c in master_b23.columns if '動態' in c})
    master_b23 = master_b23.fillna({c: 0.0 for c in master_b23.columns if '連買' in c and ('數' in c or '佔' in c)})
    return master_b23

# ==========================================
# 模組四：B4 資券多空淨值特徵 (嚴格對齊時間)
# ==========================================
def process_b4_dynamic_category(files, category_name, val_indicator, unit_suffix, target_date):
    if not files: return pd.DataFrame()
    date_files = defaultdict(list)
    for f in files: 
        d = extract_date_from_name(f)
        if d <= target_date: date_files[d].append(f)
        
    sorted_dates = sorted(date_files.keys(), reverse=True)[:10] 
    
    if not sorted_dates or sorted_dates[0] != target_date: return pd.DataFrame()
    
    base_df = None
    timeframes = ['當日', '2日', '3日', '5日', '10日', '1個月', '3個月', '半年']
    
    for idx, d in enumerate(sorted_dates):
        daily_dfs = []
        for f in date_files[d]:
            try:
                df = pd.read_csv(f, encoding='utf-8-sig')
                df.columns = [str(c).replace(" ", "").replace("\n", "").strip() for c in df.columns]
                id_col = next((c for c in df.columns if '代號' in c), df.columns[0])
                df = df.rename(columns={id_col: 'stock_code'})
                df['stock_code'] = df['stock_code'].astype(str).str.replace(r'\.0$', '', regex=True).str.strip()
                daily_dfs.append(df)
            except: continue
            
        if not daily_dfs: continue
        df_combined = pd.concat(daily_dfs, ignore_index=True).drop_duplicates(subset=['stock_code'], keep='first')
        
        col_mapping = {next((c for c in df_combined.columns if tf in c and val_indicator in c), None): f'B4_{category_name}_{tf}增減{unit_suffix}' for tf in timeframes}
        col_mapping = {k: v for k, v in col_mapping.items() if k}
        
        if idx == 0:
            cols_to_keep = ['stock_code'] + [c for c in col_mapping.keys() if c in df_combined.columns]
            base_df = df_combined[cols_to_keep].rename(columns=col_mapping).copy()
        else:
            if base_df is not None:
                new_codes = df_combined[~df_combined['stock_code'].isin(base_df['stock_code'])][['stock_code']].copy()
                for new_col in col_mapping.values(): new_codes[new_col] = np.nan
                base_df = pd.concat([base_df, new_codes], ignore_index=True)

    if base_df is None or base_df.empty: return pd.DataFrame()
    
    for c in [c for c in base_df.columns if '增減' in c]:
        base_df[c] = pd.to_numeric(base_df[c].astype(str).str.replace(',', '', regex=False).str.replace('%', '', regex=False), errors='coerce')
        
    return base_df

def process_b4_features(DATA_DIR, target_date):
    print(f"▶️ [4/5] 開始處理 B4 信用交易資券籌碼 (對齊基準日: {target_date})...")
    f_margin_v = glob.glob(os.path.join(DATA_DIR, "*融資*張數*.csv"))
    f_margin_p = glob.glob(os.path.join(DATA_DIR, "*融資*幅度*.csv"))
    f_sbl_v = glob.glob(os.path.join(DATA_DIR, "*借券賣出*張數*.csv"))
    f_sbl_a = glob.glob(os.path.join(DATA_DIR, "*借券賣出*金額*.csv"))
    f_sbl_p = glob.glob(os.path.join(DATA_DIR, "*借券賣出*幅度*.csv"))
    f_short_v = glob.glob(os.path.join(DATA_DIR, "*融券*張數*.csv"))
    f_short_p = glob.glob(os.path.join(DATA_DIR, "*融券*幅度*.csv"))
    
    df_mg_v = process_b4_dynamic_category(f_margin_v, "融資", "張數", "(張)", target_date)
    df_mg_p = process_b4_dynamic_category(f_margin_p, "融資", "%", "(%)", target_date)
    df_sbl_v = process_b4_dynamic_category(f_sbl_v, "借券賣出", "張數", "(張)", target_date)
    df_sbl_a = process_b4_dynamic_category(f_sbl_a, "借券賣出", "萬元", "(萬)", target_date)
    df_sbl_p = process_b4_dynamic_category(f_sbl_p, "借券賣出", "%", "(%)", target_date)
    df_sh_v = process_b4_dynamic_category(f_short_v, "融券", "張數", "(張)", target_date)
    df_sh_p = process_b4_dynamic_category(f_short_p, "融券", "%", "(%)", target_date)
    
    dfs = [df for df in [df_mg_v, df_mg_p, df_sbl_v, df_sbl_a, df_sbl_p, df_sh_v, df_sh_p] if not df.empty]
    if not dfs: return None
        
    master_b4 = dfs[0]
    for df in dfs[1:]: master_b4 = pd.merge(master_b4, df, on='stock_code', how='outer')
        
    def get_margin_tag(row):
        v_tdy, v_5d, p_5d = row.get('B4_融資_當日增減(張)', np.nan), row.get('B4_融資_5日增減(張)', np.nan), row.get('B4_融資_5日增減(%)', np.nan)
        if pd.isna(v_tdy) and pd.isna(v_5d): return "⚪ 榜外無動靜"
        if v_tdy > 0: return "📈 散戶大舉進場" if v_tdy > 1000 or (not pd.isna(p_5d) and p_5d > 5) else "⚠️ 融資漸增"
        if v_tdy < 0: return "📉 浮額大洗盤" if v_tdy < -1000 or (not pd.isna(p_5d) and p_5d < -5) else "🛡️ 融資收斂"
        if v_5d > 0: return "⚠️ 融資累積中"
        if v_5d < 0: return "🛡️ 籌碼沉澱"
        return "🔄 持平"

    def get_sbl_tag(row):
        v_tdy, a_5d, p_5d = row.get('B4_借券賣出_當日增減(張)', np.nan), row.get('B4_借券賣出_5日增減(萬)', np.nan), row.get('B4_借券賣出_5日增減(%)', np.nan)
        if pd.isna(v_tdy) and pd.isna(a_5d): return "⚪ 空單休兵"
        if v_tdy > 0: return "⚠️ 空軍大舉佈局" if (not pd.isna(a_5d) and a_5d > 5000) or (not pd.isna(p_5d) and p_5d > 10) else "🚨 借券漸增"
        if v_tdy < 0: return "💥 巨量借券回補" if (not pd.isna(a_5d) and a_5d < -5000) or (not pd.isna(p_5d) and p_5d < -10) else "🔥 緩步回補"
        if a_5d > 0: return "🚨 外資潛伏空單"
        if a_5d < 0: return "🔥 波段回補中"
        return "🔄 持平"

    def get_short_tag(row):
        v_tdy, v_5d, p_5d = row.get('B4_融券_當日增減(張)', np.nan), row.get('B4_融券_5日增減(張)', np.nan), row.get('B4_融券_5日增減(%)', np.nan)
        if pd.isna(v_tdy) and pd.isna(v_5d): return "⚪ 空軍休兵"
        if v_tdy > 0: return "⚠️ 散戶大舉放空" if v_5d > 1000 or (not pd.isna(p_5d) and p_5d > 20) else "🚨 融券漸增"
        if v_tdy < 0: return "💥 融券斷頭回補" if v_5d < -1000 or (not pd.isna(p_5d) and p_5d < -20) else "🔥 融券退場"
        if v_5d > 0: return "🚨 融券累積中"
        if v_5d < 0: return "🔥 波段回補中"
        return "🔄 持平"

    master_b4['B4_融資動態'] = master_b4.apply(get_margin_tag, axis=1)
    master_b4['B4_借券賣出動態'] = master_b4.apply(get_sbl_tag, axis=1)
    master_b4['B4_融券動態'] = master_b4.apply(get_short_tag, axis=1)
    
    def _s_or_default(df, col, default=0):
        return df[col] if col in df.columns else pd.Series(default, index=df.index)

    master_b4['B4_軋空_融資大減'] = (_s_or_default(master_b4, 'B4_融資_5日增減(張)') <= -1000).map({True: '✔️', False: ''})
    master_b4['B4_軋空_借券回補'] = (_s_or_default(master_b4, 'B4_借券賣出_5日增減(萬)') <= -1000).map({True: '✔️', False: ''})
    master_b4['B4_軋空_融券大增'] = (_s_or_default(master_b4, 'B4_融券_5日增減(張)') >= 500).map({True: '✔️', False: ''})
    master_b4['B4_套牢_融資大增'] = (_s_or_default(master_b4, 'B4_融資_5日增減(張)') >= 1000).map({True: '✔️', False: ''})
    master_b4['B4_套牢_借券大增'] = (_s_or_default(master_b4, 'B4_借券賣出_5日增減(萬)') >= 1000).map({True: '✔️', False: ''})

    return master_b4

# ==========================================
# 模組新增：B6 鉅額交易動向 (嚴格對齊時間)
# ==========================================
def process_b6_features(DATA_DIR, target_date):
    print(f"▶️ [增補] 開始處理 B6 鉅額交易 (對齊基準日: {target_date})...")
    files = glob.glob(os.path.join(DATA_DIR, "*鉅額*.csv"))
    valid_files = [f for f in files if extract_date_from_name(f) == target_date]
    if not valid_files: return None

    df_blocks = []
    for f in valid_files:
        df = pd.DataFrame()
        for enc in ['utf-8-sig', 'cp950', 'big5', 'utf-8']:
            try:
                with open(f, 'r', encoding=enc) as file:
                    lines = file.readlines()
                    header_idx = 0
                    for i, line in enumerate(lines[:10]):
                        if '代號' in line or '名稱' in line or '成交' in line:
                            header_idx = i
                            break
                df = pd.read_csv(f, encoding=enc, skiprows=header_idx)
                break
            except Exception: continue
        if df.empty: continue

        df.columns = [str(c).replace(" ", "").replace("\n", "").replace("\ufeff", "").strip() for c in df.columns]
        col_code = next((c for c in df.columns if '代號' in c or '證券代號' in c), None)
        col_price = next((c for c in df.columns if '價' in c), None)
        col_vol = next((c for c in df.columns if '股數' in c or '張數' in c or '成交量' in c), None)
        col_amt = next((c for c in df.columns if '金額' in c or '總額' in c or '成交值' in c), None)
        col_type = next((c for c in df.columns if '交易別' in c or '類別' in c or '交易型態' in c), None)

        if all([col_code, col_price, col_vol, col_amt]):
            df['stock_code'] = df[col_code].astype(str).str.replace(r'\.0$', '', regex=True).str.replace(r'\D', '', regex=True).str.zfill(4)
            df['成交價'] = pd.to_numeric(df[col_price].astype(str).str.replace(',', '', regex=False), errors='coerce')
            df['成交股數'] = pd.to_numeric(df[col_vol].astype(str).str.replace(',', '', regex=False), errors='coerce')
            df['成交金額'] = pd.to_numeric(df[col_amt].astype(str).str.replace(',', '', regex=False), errors='coerce')
            df['交易別'] = df[col_type].fillna('-') if col_type else '-'
            
            df = df[(df['stock_code'] != '0000') & (df['stock_code'] != '') & (~df['stock_code'].isna())]
            df_blocks.append(df)

    if not df_blocks: return None

    df_block = pd.concat(df_blocks, ignore_index=True)
    grouped = df_block.groupby('stock_code').agg({
        '交易別': lambda x: '、'.join(sorted(set([str(i) for i in x.dropna() if str(i).strip() != '-']))),
        '成交價': lambda x: ' / '.join(sorted(set([f"{float(i):.2f}".rstrip('0').rstrip('.') for i in x.dropna()]))),
        '成交股數': 'sum',
        '成交金額': 'sum'
    }).reset_index()

    grouped['B6_鉅額交易別'] = grouped['交易別']
    grouped['B6_鉅額成交價區間'] = grouped['成交價']
    grouped['B6_鉅額成交張數'] = (grouped['成交股數'] / 1000).astype(int)
    grouped['B6_鉅額總額(萬)'] = (grouped['成交金額'] / 10000).round(2)
    
    return grouped[['stock_code', 'B6_鉅額交易別', 'B6_鉅額成交價區間', 'B6_鉅額成交張數', 'B6_鉅額總額(萬)']]

# ==========================================
# 模組新增：B7 董監持股與質押動向 (月級別低頻特徵)
# ==========================================
def process_b7_features(DATA_DIR):
    print("▶️ [增補] 開始處理 B7 董監事持股與質押動向 (低頻月更新特徵)...")
    search_patterns = [
        os.path.join(DATA_DIR, "*質押*.parquet"),
        os.path.join(DATA_DIR, "*董監*.parquet"),
        os.path.join(DATA_DIR, "*質押*.csv"),
        os.path.join(DATA_DIR, "*董監*.csv")
    ]
    files = set()
    for pattern in search_patterns:
        files.update(glob.glob(pattern))
        
    if not files: return None

    df_list = []
    for f in list(files):
        df = None
        if f.endswith('.parquet'):
            try: df = pd.read_parquet(f)
            except Exception: pass
        else:
            for enc in ['utf-8-sig', 'big5', 'cp950', 'utf-8']:
                try:
                    df = pd.read_csv(f, encoding=enc, header=0, dtype=str)
                    break
                except: pass
                
        if df is not None and not df.empty:
            df.columns = [re.sub(r'[\s\n\r\t\u3000\ufeff]+', '', str(c)) for c in df.columns]
            df = df.loc[:, ~df.columns.duplicated()]
            df_list.append(df)
            
    if not df_list: return None
        
    master_df = pd.concat(df_list, ignore_index=True)
    
    c_code = next((c for c in master_df.columns if "代號" in c), None)
    c_month = next((c for c in master_df.columns if "持股資料月份" in c), None)
    c_hold = next((c for c in master_df.columns if "全體董監持股(%)" in c), None)
    c_pledge = next((c for c in master_df.columns if "全體董監質押(%)" in c), None)
    
    if not all([c_code, c_month]): return None

# ======================== 上文（保留不動） ========================
    master_df = master_df.dropna(subset=[c_code, c_month])
    master_df['stock_code'] = master_df[c_code].astype(str).str.replace(r'\.0$', '', regex=True).str.strip().str.zfill(4)
# ======================== 替換區塊開始 ========================
    master_df[c_month] = master_df[c_month].apply(normalize_year_month_6)
    master_df = master_df.dropna(subset=[c_month])
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================

    df_b7_features = pd.DataFrame({'stock_code': master_df['stock_code'].unique()})

    # --- 1. 計算董監持股趨勢 (擴充為近月 + 前1~前5月增減) ---
    if c_hold:
        hold_df = master_df[['stock_code', c_month, c_hold]].copy()
        hold_df[c_hold] = pd.to_numeric(hold_df[c_hold].astype(str).str.replace('%', '', regex=False).str.replace(',', '', regex=False), errors='coerce')
        hold_df = hold_df.drop_duplicates(subset=['stock_code', c_month], keep='first')
        pivot_h = hold_df.pivot(index='stock_code', columns=c_month, values=c_hold).reset_index()
        
        m_cols_h = sorted([c for c in pivot_h.columns if c != 'stock_code'], reverse=True)[:7]
        
        if len(m_cols_h) >= 1:
            pivot_h['B7_董監最新持股(%)'] = pivot_h[m_cols_h].bfill(axis=1).iloc[:, 0]
        else:
            pivot_h['B7_董監最新持股(%)'] = np.nan

        delta_cols = [
            'B7_董監近月增減(%)',
            'B7_前1月增減(%)',
            'B7_前2月增減(%)',
            'B7_前3月增減(%)',
            'B7_前4月增減(%)',
            'B7_前5月增減(%)'
        ]
        
        for i, col_name in enumerate(delta_cols):
            if len(m_cols_h) >= i + 2:
                pivot_h[col_name] = (pivot_h[m_cols_h[i]] - pivot_h[m_cols_h[i+1]]).round(2)
            else:
                pivot_h[col_name] = np.nan

        def get_hold_trend(row):
            val = row['B7_董監近月增減(%)']
            if pd.isna(val): return "⚪ 無資料"
            if val >= 1.0: base_trend = "🔥 大增"
            elif val >= 0.1: base_trend = "📈 增"
            elif val > 0: base_trend = "↗️ 微增"
            elif val == 0: base_trend = "🔄 持平"
            elif val > -0.1: base_trend = "↘️ 微減"
            else: base_trend = "🚨 大減"
            
            consec_inc = 0
            for c in delta_cols:
                v = row.get(c, np.nan)
                if pd.notna(v) and v > 0:
                    consec_inc += 1
                else:
                    break
            if consec_inc >= 2:
                return f"{base_trend} (🔥連{consec_inc}月增)"
            return base_trend

        pivot_h['B7_董監持股動態'] = pivot_h.apply(get_hold_trend, axis=1)
        
        keep_cols = ['stock_code', 'B7_董監最新持股(%)', 'B7_董監持股動態'] + delta_cols
        df_b7_features = pd.merge(df_b7_features, pivot_h[keep_cols], on='stock_code', how='left')

    # --- 2. 計算質押比趨勢 ---
    if c_pledge:
        pledge_df = master_df[['stock_code', c_month, c_pledge]].copy()
        pledge_df[c_pledge] = pd.to_numeric(pledge_df[c_pledge].astype(str).str.replace('%', '', regex=False).str.replace(',', '', regex=False), errors='coerce')
        pledge_df = pledge_df.drop_duplicates(subset=['stock_code', c_month], keep='first')
        pivot_p = pledge_df.pivot(index='stock_code', columns=c_month, values=c_pledge).reset_index()
        m_cols_p = sorted([c for c in pivot_p.columns if c != 'stock_code'], reverse=True)[:2]
        
        if len(m_cols_p) >= 2:
            pivot_p['B7_近月質押增減(%)'] = (pivot_p[m_cols_p[0]] - pivot_p[m_cols_p[1]]).round(2)
            pivot_p['B7_最新質押比(%)'] = pivot_p[m_cols_p[0]]
            def get_pledge_trend(row):
                val = row['B7_近月質押增減(%)']
                latest_ratio = row['B7_最新質押比(%)']
                
                if pd.isna(val): base_trend = "⚪ 無資料"
                elif val >= 5.0: base_trend = "🚨 暴增"
                elif val >= 1.0: base_trend = "⚠️ 大增"
                elif val > 0:    base_trend = "↗️ 微增"
                elif val == 0:   base_trend = "➖ 持平"
                elif val <= -5.0: base_trend = "🌟 遽減"
                elif val <= -1.0: base_trend = "✅ 大減"
                else:            base_trend = "↘️ 微減"
                
                if pd.notna(latest_ratio) and latest_ratio >= 50.0:
                    return f"🔥極度危險 ({base_trend})"
                elif pd.notna(latest_ratio) and latest_ratio >= 30.0:
                    return f"⚠️警戒區 ({base_trend})"
                else:
                    return base_trend

            pivot_p['B7_質押動態'] = pivot_p.apply(get_pledge_trend, axis=1)
            df_b7_features = pd.merge(df_b7_features, pivot_p[['stock_code', 'B7_最新質押比(%)', 'B7_近月質押增減(%)', 'B7_質押動態']], on='stock_code', how='left')

    # --- 3. 抓取其他最新數據 ---
    latest_m = master_df[c_month].max()
    latest_df = master_df[master_df[c_month] == latest_m].drop_duplicates(subset=['stock_code'], keep='first').copy()
    
    vol_col = next((c for c in latest_df.columns if "全體董監持股(萬張)" in c or "全體董監持股" in c and "張" in c), None)
    pledge_vol_col = next((c for c in latest_df.columns if "全體董監質押(萬張)" in c or "全體董監質押" in c and "張" in c), None)
    
    if vol_col:
        latest_df['B7_董監持股(萬張)'] = pd.to_numeric(latest_df[vol_col].astype(str).str.replace(',', '', regex=False), errors='coerce').round(2)
        df_b7_features = pd.merge(df_b7_features, latest_df[['stock_code', 'B7_董監持股(萬張)']], on='stock_code', how='left')
    if pledge_vol_col:
        latest_df['B7_董監質押(萬張)'] = pd.to_numeric(latest_df[pledge_vol_col].astype(str).str.replace(',', '', regex=False), errors='coerce').round(2)
        df_b7_features = pd.merge(df_b7_features, latest_df[['stock_code', 'B7_董監質押(萬張)']], on='stock_code', how='left')

    return df_b7_features

# ==========================================
# 模組新增：B5 大股東持股動向 (週級別特徵)
# ==========================================
def process_major_shareholders_for_master(DATA_DIR, target_level):
    """擷取單一級距的 B5 大股東資料"""
    files = []
    for ext in ('*.parquet', '*.csv', '*.CSV'):
        files.extend(glob.glob(os.path.join(DATA_DIR, f"*大股東*{ext}")))
    if not files: return pd.DataFrame()
    
    groups = {}
    for f in files:
        m = re.search(r'(\d{8})', os.path.basename(f))
# ======================== 上文（保留不動） ========================
        key = m.group(1) if m else "UNKNOWN"
        groups.setdefault(key, []).append(f)
    
# ======================== 替換區塊開始 ========================
    merged, all_dates_8 = [], []
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
    target_num = target_level.replace('1千', '1000').replace('千', '000')

    for prefix, fs in sorted(groups.items(), reverse=True):
        chunks = []
        detected_date = None
        
        for f in fs:
            df = None
            if f.endswith('.parquet'):
                try: df = pd.read_parquet(f)
                except Exception: pass
            else:
                for enc in ['utf-8-sig', 'big5', 'cp950', 'utf-8']:
                    try:
                        df = pd.read_csv(f, encoding=enc)
                        break 
                    except: pass
            
            if df is None or df.empty: continue
            
            df.columns = [re.sub(r'[\s\n\r\t\u3000\ufeff]+', '', str(c)) for c in df.columns]
            df = df.loc[:, ~df.columns.duplicated()]
            
            c_code = next((c for c in df.columns if '代號' in c or '代碼' in c), None)
            c_name = next((c for c in df.columns if '名稱' in c), None)
            c_date = next((c for c in df.columns if '日期' in c), None)
            
            c_abs = next((c for c in df.columns if (target_level in c or target_num in c) and ('%' in c or '比例' in c) and '增減' not in c and '差' not in c and ('超過' in c or '以上' in c)), None)
            c_delta = next((c for c in df.columns if (target_level in c or target_num in c) and ('增減' in c or '差' in c) and ('超過' in c or '以上' in c)), None)
            
            is_inverted = False
            if not c_abs or not c_delta:
                c_abs = next((c for c in df.columns if (target_level in c or target_num in c) and ('%' in c or '比例' in c) and '增減' not in c and '差' not in c and '以下' in c), None)
                c_delta = next((c for c in df.columns if (target_level in c or target_num in c) and ('增減' in c or '差' in c) and '以下' in c), None)
                if c_abs and c_delta: is_inverted = True 
            
            if not all([c_code, c_name, c_abs, c_delta]): continue
            
            try:
                df['stock_code'] = df[c_code].astype(str).str.replace(r'\.0$', '', regex=True).str.strip()
                raw_abs = pd.to_numeric(df[c_abs].astype(str).str.replace('%', '', regex=False), errors='coerce').astype('float32')
                raw_delta = pd.to_numeric(df[c_delta].astype(str).str.replace('+', '', regex=False).str.replace('%', '', regex=False), errors='coerce').astype('float32')
                
                if is_inverted:
                    df['持股%'] = (100.0 - raw_abs.fillna(100.0)).astype('float32')
                    df['增減%'] = (-1.0 * raw_delta.fillna(0.0)).astype('float32')
# ======================== 上文（保留不動） ========================
                else:
                    df['持股%'] = raw_abs
                    df['增減%'] = raw_delta
                
# ======================== 替換區塊開始 ========================
                if detected_date is None and c_date and not df[c_date].dropna().empty:
                    raw_val = df[c_date].dropna().iloc[0]
                    ref_prefix = prefix if len(prefix) == 8 else datetime.datetime.fromtimestamp(os.path.getmtime(f)).strftime("%Y%m%d")
                    detected_date = normalize_trade_date_8(raw_val, ref_prefix)
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
                
                chunks.append(df[['stock_code', '持股%', '增減%']].dropna(subset=['stock_code']))
            except: continue
        
# ======================== 上文（保留不動） ========================
        if chunks:
            comb = pd.concat(chunks, ignore_index=True)
            comb = comb.drop_duplicates(subset=['stock_code'], keep='first').reset_index(drop=True)
# ======================== 替換區塊開始 ========================
            date_8 = detected_date if (detected_date and len(detected_date) == 8) else (prefix if len(prefix) == 8 else "00000000")
            comb = comb.rename(columns={'持股%': f"ABS_{date_8}", '增減%': f"DELTA_{date_8}"})
            
            if date_8 not in all_dates_8: 
                all_dates_8.append(date_8)
                merged.append(comb)
            else:
                idx = all_dates_8.index(date_8)
                merged[idx] = pd.concat([merged[idx], comb]).drop_duplicates(subset=['stock_code'], keep='first').reset_index(drop=True)

    if merged:
        master = merged[0]
        for m in merged[1:]: 
            master = pd.merge(master, m, on='stock_code', how='outer')
                
        sorted_dates_8 = sorted(all_dates_8, reverse=True)
        latest_date_8 = sorted_dates_8[0]
        
        rename_dict = {}
        if f"ABS_{latest_date_8}" in master.columns:
            rename_dict[f"ABS_{latest_date_8}"] = f"B5_{target_level}_最新持有(%)"
            
        for i, d in enumerate(sorted_dates_8[:6]): 
            old_col = f"DELTA_{d}"
            if old_col in master.columns:
                new_col = f"B5_{target_level}_當週增減(%)" if i == 0 else f"B5_{target_level}_前{i}週增減(%)"
                rename_dict[old_col] = new_col

        calc_cols_6 = [f"DELTA_{d}" for d in sorted_dates_8[:6] if f"DELTA_{d}" in master.columns]
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
        six_week_col = f'B5_{target_level}_6週增減(%)'
        if len(calc_cols_6) < 6: master[six_week_col] = np.nan
        else: master[six_week_col] = master[calc_cols_6].sum(axis=1, min_count=1).astype('float32')

        def get_1w_trend(val):
            if pd.isna(val): return "⚪ 無資料"
            if val >= 1.5: return "🚀 劇增"
            if val >= 1.0: return "🔥 大增"
            if val >= 0.5: return "📈 小增"
            if val > 0:    return "↗️ 微增"
            if val == 0:   return "🔄 持平"
            if val > -0.5: return "↘️ 微減"
            if val > -1.0: return "📉 小減"
            if val > -1.5: return "⚠️ 大減"
            return "🚨 劇減"
            
        def get_6w_trend(val):
            if pd.isna(val): return "⚪ 資料不足6週"
            if val >= 5.0: return "🚀 長期劇增"
            if val >= 3.0: return "🔥 長期大增"
            if val >= 1.0: return "📈 長期小增"
            if val > 0:    return "↗️ 長期微增"
            if val == 0:   return "🔄 長期持平"
            if val > -1.0: return "↘️ 長期微減"
            if val > -3.0: return "📉 長期小減"
# ======================== 上文（保留不動） ========================
            if val > -5.0: return "⚠️ 長期大減"
            return "🚨 長期劇減"

# ======================== 替換區塊開始 ========================
        master[f'B5_{target_level}週動態'] = master[f"DELTA_{latest_date_8}"].apply(get_1w_trend)
        master[f'B5_{target_level}6週動態'] = master[six_week_col].apply(get_6w_trend)

        if target_level in ['1千', '400']:
            TOP_N_RANK = 200
            
            all_delta_cols = [f"DELTA_{d}" for d in sorted_dates_8 if f"DELTA_{d}" in master.columns]
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
            delta_matrix = master[all_delta_cols].to_numpy()
            def calc_b5_streak(row_arr):
                streak, sign = 0, None
                for val in row_arr:
                    if pd.isna(val) or abs(val) < 0.01: break
                    cur_sign = 1 if val > 0 else -1
                    if sign is None: sign, streak = cur_sign, cur_sign
                    elif sign == cur_sign: streak += cur_sign
                    else: break
                if streak >= 2: return f"🔥 連增 {streak} 週"
                elif streak <= -2: return f"🩸 連減 {-streak} 週"
                elif streak == 1: return "↗️ 轉增 1 週"
                elif streak == -1: return "↘️ 轉減 1 週"
                return "🔄 持平"
# ======================== 上文（保留不動） ========================
            master[f'B5_{target_level}_連買動態'] = [calc_b5_streak(r) for r in delta_matrix]

# ======================== 替換區塊開始 ========================
            for w in [1, 4, 6, 12]:
                curr_w_cols = [f"DELTA_{d}" for d in sorted_dates_8[:w] if f"DELTA_{d}" in master.columns]
                prev_w_cols = [f"DELTA_{d}" for d in sorted_dates_8[1:w+1] if f"DELTA_{d}" in master.columns]
                
                if w == 1: chg_col = f"DELTA_{latest_date_8}"
# ======================== 替換區塊結束 ========================
# ======================== 下文（保留不動） ========================
                elif w == 6: chg_col = six_week_col
                else:
                    chg_col = f'B5_{target_level}_{w}週增減(%)'
                    master[chg_col] = np.nan if len(curr_w_cols) < w else master[curr_w_cols].sum(axis=1, min_count=1).astype('float32')

                rank_col = f'B5_{target_level}_{w}週排名'
                delta_rank_col = f'B5_{target_level}_{w}週△排名'

                if chg_col in master.columns and master[chg_col].notna().any():
                    master[rank_col] = master[chg_col].where(master[chg_col] > 0).rank(ascending=False, method='min')
                else:
                    master[rank_col] = np.nan

                if len(prev_w_cols) == w:
                    prev_sum = master[prev_w_cols].sum(axis=1, min_count=1)
                    prev_rank = prev_sum.where(prev_sum > 0).rank(ascending=False, method='min')
                else:
                    prev_rank = pd.Series(np.nan, index=master.index)

                def calc_b5_rank_delta(c_r, p_r):
                    if pd.isna(c_r) or c_r > TOP_N_RANK: return "-"
                    if pd.isna(p_r) or p_r > TOP_N_RANK: return "🆕 新進榜"
                    diff = int(p_r - c_r)
                    if diff > 0: return f"🔺 +{diff}"
                    elif diff < 0: return f"🔻 {diff}"
                    return "➖ 0"

                master[delta_rank_col] = [calc_b5_rank_delta(c, p) for c, p in zip(master[rank_col], prev_rank)]

            def make_b5_section_tags(row):
                tags = []
                for w, label in [(1, '🔴1週'), (4, '🟡4週'), (6, '🟢6週'), (12, '🔵12週')]:
                    r = row.get(f'B5_{target_level}_{w}週排名', np.nan)
                    if pd.notna(r) and 0 < r <= TOP_N_RANK: tags.append(label)
                return " ".join(tags)
            master[f'B5_{target_level}_上榜區塊'] = master.apply(make_b5_section_tags, axis=1)

        master = master.rename(columns=rename_dict)
        
        if target_level in ['1千', '400']:
            cols_order = [
                'stock_code',
                f'B5_{target_level}_上榜區塊', f'B5_{target_level}_連買動態', f'B5_{target_level}週動態', f'B5_{target_level}6週動態', f'B5_{target_level}_最新持有(%)',
                f'B5_{target_level}_當週增減(%)', f'B5_{target_level}_4週增減(%)', f'B5_{target_level}_6週增減(%)', f'B5_{target_level}_12週增減(%)',
                f'B5_{target_level}_1週排名', f'B5_{target_level}_4週排名', f'B5_{target_level}_6週排名', f'B5_{target_level}_12週排名',
                f'B5_{target_level}_1週△排名', f'B5_{target_level}_4週△排名', f'B5_{target_level}_6週△排名', f'B5_{target_level}_12週△排名',
                f'B5_{target_level}_前1週增減(%)', f'B5_{target_level}_前2週增減(%)', f'B5_{target_level}_前3週增減(%)', f'B5_{target_level}_前4週增減(%)', f'B5_{target_level}_前5週增減(%)'
            ]
        else:
            cols_order = ['stock_code', f'B5_{target_level}週動態', f'B5_{target_level}6週動態', six_week_col]
            if f"B5_{target_level}_最新持有(%)" in master.columns: cols_order.append(f"B5_{target_level}_最新持有(%)")
            for new_col in rename_dict.values():
                if new_col not in cols_order: cols_order.append(new_col)
            
        final_df = master[[c for c in cols_order if c in master.columns]].copy()
        for c in final_df.select_dtypes(include=['float32', 'float64']).columns:
            if not any(k in c for k in ['4週增減', '6週增減', '12週增減', '排名']):
                final_df[c] = final_df[c].fillna(0.0)
        return final_df
    return pd.DataFrame()

def process_b5_features(DATA_DIR):
    print("▶️ [增補] 開始處理 B5 大股東籌碼特徵...")
    levels = ['1千', '800', '600', '400', '200', '100']
    dfs = []
    for lvl in levels:
        df = process_major_shareholders_for_master(DATA_DIR, lvl)
        if not df.empty: dfs.append(df)
            
    if not dfs: return None
        
    master_b5 = dfs[0]
    for df in dfs[1:]: master_b5 = pd.merge(master_b5, df, on='stock_code', how='outer')
        
    s_1k_6w = master_b5['B5_1千_6週增減(%)'] if 'B5_1千_6週增減(%)' in master_b5.columns else pd.Series(-1, index=master_b5.index)
    s_1k_1w = master_b5['B5_1千_當週增減(%)'] if 'B5_1千_當週增減(%)' in master_b5.columns else pd.Series(0, index=master_b5.index)
    s_400_6w = master_b5['B5_400_6週增減(%)'] if 'B5_400_6週增減(%)' in master_b5.columns else pd.Series(-1, index=master_b5.index)
    s_400_1w = master_b5['B5_400_當週增減(%)'] if 'B5_400_當週增減(%)' in master_b5.columns else pd.Series(0, index=master_b5.index)
    master_b5['B5_大戶共振_雙增'] = np.where((s_1k_6w > 0) & (s_1k_1w > 0) & (s_400_6w > 0) & (s_400_1w > 0), '✔️', '')
    
    return master_b5

# ==========================================
# 模組五：大一統合併與終極精算
# ==========================================
def run_master_pipeline():
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    os.chdir(BASE_DIR)
    DATA_DIR = os.path.join(BASE_DIR, "data")
    OUTPUT_DIR = DATA_DIR
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    print(f"📂 鎖定工作目錄：{BASE_DIR}")
    
    # 1. 抓取 B0 基準日期
    df_b0, target_date = process_b0_features(DATA_DIR, OUTPUT_DIR)
    if df_b0 is None:
        return print("❌ 缺少 B0 基礎檔案，合併失敗。")
        
    print(f"\n🎯 系統鎖定基準日期: {target_date} (以 B0 最新日期為發動機)")
    
    # 執行 B00 大盤與期權宏觀模組，並將「相對大盤強弱」插入 df_b0 前段
    macro_info = process_b00_macro_features(DATA_DIR, OUTPUT_DIR, target_date)
    if pd.notna(macro_info.get('twse_pct')):
        bench_pct = macro_info['twse_pct']
        alpha_series = (df_b0['漲跌幅'] - bench_pct).round(2)
        alpha_tag = np.select(
            [
                (bench_pct <= -1.5) & (df_b0['漲跌幅'] > 0),
                alpha_series >= 3.0,
                alpha_series >= 1.0,
                alpha_series <= -3.0,
                alpha_series <= -1.0
            ],
            [
                "👑 逆勢收紅 (極強抗跌)",
                "🚀 遠強於大盤 (領漲/抗跌)",
                "🛡️ 強於大盤 (相對抗跌)",
                "🩸 遠弱於大盤 (重災領跌)",
                "🥀 弱於大盤"
            ],
            default="⚖️ 隨盤震盪"
        )
        insert_pos = df_b0.columns.get_loc('資金延續趨勢') + 1 if '資金延續趨勢' in df_b0.columns else 5
        df_b0.insert(insert_pos, 'B0_強於大盤(%)', alpha_series)
        df_b0.insert(insert_pos + 1, 'B0_相對大盤強弱', alpha_tag)
    
    # 2. 將基準日期傳入所有子模組
    df_b1, b1_alerts = process_b1_features(DATA_DIR, target_date)  # 🛡️ 接收 b1_alerts
    df_b23 = process_b2_b3_features(DATA_DIR, target_date)
    df_b4 = process_b4_features(DATA_DIR, target_date)
    df_b5 = process_b5_features(DATA_DIR)
    df_b6 = process_b6_features(DATA_DIR, target_date)   
    df_b7 = process_b7_features(DATA_DIR) 

    print("▶️ [5/5] 執行 B0+B1+B2+B3+B4+B5+B6+B7 表格淨化中...")
    
    drop_targets = ['股票代號', '股票名稱', '證券代號', '證券名稱', '名稱', '日期', '排名']
    
    for df in [df_b0, df_b1, df_b23, df_b4, df_b5, df_b6, df_b7]:
        if df is not None:
            df.drop(columns=[c for c in drop_targets if c in df.columns], inplace=True, errors='ignore')

    # === 合併主體 ===
    df_master = df_b0.copy()
    if df_b1 is not None: df_master = pd.merge(df_master, df_b1, on='stock_code', how='left')
    if df_b23 is not None: df_master = pd.merge(df_master, df_b23, on='stock_code', how='left')
    if df_b4 is not None: df_master = pd.merge(df_master, df_b4, on='stock_code', how='left')
    if df_b5 is not None: df_master = pd.merge(df_master, df_b5, on='stock_code', how='left')
    if df_b6 is not None: df_master = pd.merge(df_master, df_b6, on='stock_code', how='left')
    if df_b7 is not None: df_master = pd.merge(df_master, df_b7, on='stock_code', how='left')

    cols_to_drop = [c for c in df_master.columns if c.endswith('_x') or c.endswith('_y')]
    if cols_to_drop: df_master.drop(columns=cols_to_drop, inplace=True)
    
    vol_mapping = {
        'B1_外資買賣超張數': 'B2_外資買賣超(張)',
        'B1_投信買賣超張數': 'B2_投信買賣超(張)',
        'B1_自營買賣超張數': 'B2_自營買賣超(張)',
        'B1_合計買賣超張數': 'B2_三大法人買賣超(張)'
    }
    for b1_col, b2_col in vol_mapping.items():
        if b1_col in df_master.columns and b2_col in df_master.columns:
            df_master[b1_col] = df_master[b1_col].combine_first(df_master[b2_col])
            df_master.drop(columns=[b2_col], inplace=True)
        elif b2_col in df_master.columns:
            df_master.rename(columns={b2_col: b1_col}, inplace=True)

    df_master = df_master.copy()

    # === 🚀 最精準的法人與大戶金額計算 ===
    if 'B1_合計買賣超張數' in df_master.columns and '成交' in df_master.columns:
        df_master['B1_1日法人金額(萬)'] = (df_master['B1_合計買賣超張數'] * df_master['成交']) / 10
        
    if '估算總發行張數' in df_master.columns:
        for d in [5, 20, 60, 120]:
            if f'B1_{d}日△Change' in df_master.columns and f'{d}日均價' in df_master.columns:
                df_master[f'B1_{d}日法人金額(萬)'] = (df_master['估算總發行張數'] * (df_master[f'B1_{d}日△Change'] / 100) * df_master[f'{d}日均價']) / 10

        for lvl in ['1千', '400']:
            b5_weekly_cols = [c for c in [f'B5_{lvl}_當週增減(%)', f'B5_{lvl}_前1週增減(%)', f'B5_{lvl}_前2週增減(%)', 
                                          f'B5_{lvl}_前3週增減(%)', f'B5_{lvl}_前4週增減(%)', f'B5_{lvl}_前5週增減(%)'] if c in df_master.columns]
            if b5_weekly_cols and '20日均量(張)' in df_master.columns:
                max_1w_jump = df_master[b5_weekly_cols].abs().max(axis=1)
                implied_jump_lots = df_master['估算總發行張數'] * (max_1w_jump / 100.0)
                weekly_mkt_vol = df_master['20日均量(張)'].fillna(df_master.get('5日均量(張)', 0)) * 5.0
                
                is_non_market = (max_1w_jump >= 3.0) & (weekly_mkt_vol > 0) & (implied_jump_lots > weekly_mkt_vol * 0.8)
                df_master[f'B5_{lvl}_異動性質'] = np.where(
                    is_non_market, 
                    "⚠️ 非現貨異動(私募/除權/CB)", 
                    np.where(df_master.get(f'B5_{lvl}_6週增減(%)', 0) > 0, "✅ 市場現貨吸籌", "-")
                )

            b5_price_map = {
                1: (f'B5_{lvl}_當週增減(%)', '5日均價'),
                4: (f'B5_{lvl}_4週增減(%)', '20日均價'),
                6: (f'B5_{lvl}_6週增減(%)', '30日均價'),
                12: (f'B5_{lvl}_12週增減(%)', '60日均價')
            }
            for w, (b5_chg_col, ma_price_col) in b5_price_map.items():
                if b5_chg_col in df_master.columns and ma_price_col in df_master.columns:
                    df_master[f'B5_{lvl}_{w}週金額(萬)'] = (
                        df_master['估算總發行張數'] * (df_master[b5_chg_col] / 100.0) * df_master[ma_price_col]
                    ).div(10.0).round(1)

    # B6 防守價位狀態邏輯
    if 'B6_鉅額成交價區間' in df_master.columns and '成交' in df_master.columns:
        def check_block_trade_defense(row):
            b_prices_str = str(row.get('B6_鉅額成交價區間', ''))
            c_price = row.get('成交', np.nan)
            if pd.isna(c_price) or b_prices_str in ['', 'nan', '-']:
                return "⚪ 無鉅額交易"
            try:
                prices = [float(p.strip()) for p in b_prices_str.split('/') if p.strip()]
                if not prices: return "⚪ 無法解析"
                max_p, min_p = max(prices), min(prices)
                if c_price > max_p: return "🟢 強勢站上"
                elif c_price < min_p: return "🔴 跌破套牢"
                else: return "🟡 區間防守"
            except:
                return "⚪ 資料異常"
        df_master['B6_防守價位狀態'] = df_master.apply(check_block_trade_defense, axis=1)

    # 🧩 欄位智慧重排
    base_and_b0 = [c for c in df_master.columns if not re.match(r'^B[1234567]_', c)] 
    b1_cols = [c for c in df_master.columns if c.startswith('B1_')]
    b2_cols = [c for c in df_master.columns if c.startswith('B2_')]
    b3_cols = [c for c in df_master.columns if c.startswith('B3_')]
    b4_cols = [c for c in df_master.columns if c.startswith('B4_')]

    special_b5_tails, special_b5_amts, special_b5_flags, exclude_b5 = {}, {}, {}, []
    for lvl in ['1千', '400']:
        special_b5_tails[lvl] = [f'B5_{lvl}_前{i}週增減(%)' for i in range(1, 6) if f'B5_{lvl}_前{i}週增減(%)' in df_master.columns]
        special_b5_amts[lvl] = [f'B5_{lvl}_{w}週金額(萬)' for w in [1, 4, 6, 12] if f'B5_{lvl}_{w}週金額(萬)' in df_master.columns]
        special_b5_flags[lvl] = [f'B5_{lvl}_異動性質'] if f'B5_{lvl}_異動性質' in df_master.columns else []
        exclude_b5.extend(special_b5_tails[lvl] + special_b5_amts[lvl] + special_b5_flags[lvl])

    raw_b5_cols = [c for c in df_master.columns if c.startswith('B5_') and c not in exclude_b5]
    b5_cols = []
    for c in raw_b5_cols:
        b5_cols.append(c)
        for lvl in ['1千', '400']:
            if c == f'B5_{lvl}_上榜區塊':
                b5_cols.extend(special_b5_flags[lvl])
            elif c == f'B5_{lvl}_12週△排名':
                b5_cols.extend(special_b5_amts[lvl])
                b5_cols.extend(special_b5_tails[lvl])
            
    b6_cols = [c for c in df_master.columns if c.startswith('B6_')]
    b7_cols = [c for c in df_master.columns if c.startswith('B7_')] 
    
    ordered_cols = base_and_b0 + b1_cols + b2_cols + b3_cols + b4_cols + b5_cols + b6_cols + b7_cols 
    missing_cols = [c for c in df_master.columns if c not in ordered_cols]
    df_master = df_master[ordered_cols + missing_cols]
    
    out_parquet = f"{OUTPUT_DIR}/{target_date}_master_features.parquet"
    out_csv = f"{OUTPUT_DIR}/{target_date}_master_features.csv"
    out_ai_txt = f"{OUTPUT_DIR}/{target_date}_master_features_AI_Analysis.txt"
    
    # 🌟 1. 統一將 df_master 所有浮點數四捨五入至小數點後第 2 位
    float_cols = df_master.select_dtypes(include=['float32', 'float64']).columns
    df_master[float_cols] = df_master[float_cols].round(2)

    # 💾 2. 先輸出 CSV 與 NBLM 專用 TXT
    df_master.to_csv(out_csv, index=False, encoding='utf-8-sig')

    # 🤖 3. 輸出給 AI (NotebookLM) 專用大表
    df_ai = df_master.dropna(axis=1, how='all').copy()
    for col in df_ai.select_dtypes(include=['float32', 'float64']).columns:
        df_ai[col] = df_ai[col].map(lambda x: "" if pd.isna(x) else ("0" if x == 0 else f"{x:.2f}".rstrip('0').rstrip('.')))
    df_ai.to_csv(out_ai_txt, index=False, encoding='utf-8')

    # 💾 4. 輸出 Parquet（若個別欄位型別混雜則自動轉字串保護）
    try:
        df_master.to_parquet(out_parquet, index=False)
    except Exception as e:
        print(f"⚠️ Parquet 直接存檔失敗 ({e})，改以安全轉型後重存...")
        df_safe = df_master.copy()
        for col in df_safe.select_dtypes(include=['object']).columns:
            df_safe[col] = df_safe[col].astype(str)
        df_safe.to_parquet(out_parquet, index=False)

    print(f"\n🎉 完美大一統 B0~B7 ETL 執行完畢！")
    print(f"📁 檔案已存至：\n  - {out_parquet}\n  - {out_csv}\n  - {out_ai_txt} (🤖 AI NBLM 專用檔)")

    # 🛡️ 置底醒目警報（放在 Enter 關閉視窗正上方，確保不會被洗掉）
    if b1_alerts:
        print("\n" + "!" * 72)
        print("🚨 【人為注意：B1 籌碼資料異常／尚未更新警報】")
        for msg in b1_alerts:
            print(f"   {msg}")
        print("👉 建議處置：B0/B2~B7 已正常產出；待 GitHub (DDong) 更新完成後，")
        print("            請重抓 B1 檔案並重新執行本腳本覆蓋即可！")
        print("!" * 72)
    else:
        print("\n✅ 【B1 新鮮度檢核通過】GitHub 遠端與本地歷史檔皆已正常更新！")

# ==========================================
# 程式執行入口 (含錯誤捕捉與防閃退暫停)
# ==========================================
if __name__ == "__main__":
    import traceback
    try:
        run_master_pipeline()
    except Exception:
        print("\n❌ 執行過程發生錯誤：")
        traceback.print_exc()
    finally:
        input("\n✅ 執行結束，請按 Enter 鍵關閉視窗...")
