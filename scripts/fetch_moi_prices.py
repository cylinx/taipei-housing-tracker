#!/usr/bin/env python3
"""
抓取內政部不動產交易實價登錄開放資料（台北市 a_lvr_land_a.csv），
計算台北市 12 區中古屋（屋齡 >= 5 年，排除車位與特殊交易）每月平均與中位數成交單價（萬/坪）。
同時產出「全中古住宅」與「中古電梯大樓/華廈」兩組序列，供網頁趨勢圖與物件溢折價對比使用。
"""

import csv
import io
import json
import os
import statistics
import ssl
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from datetime import datetime, timezone, timedelta

PING_PER_SQM = 0.3025  # 1 m^2 = 0.3025 ping; 1 ping = 3.305785 m^2
SQM_PER_PING = 3.305785

TAIPEI_TZ = timezone(timedelta(hours=8))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}

SPECIAL_NOTE_KEYWORDS = (
    "親友", "員工", "共有人", "特殊關係", "關係人", "二親等", "夫妻", "父子", "母子",
    "兄弟", "姊妹", "法拍", "標售", "債權", "急買急賣", "毛胚", "預售", "建商",
    "都更", "合建", "重劃", "畸零地", "地上權", "使用權", "凶宅", "海砂", "輻射",
)

RESIDENTIAL_BUILDING_TYPES = {
    "住宅大樓(11層含以上有電梯)",
    "華廈(10層含以下有電梯)",
    "公寓(5樓含以下無電梯)",
    "套房(1房1廳1衛)",
}

ELEVATOR_BUILDING_TYPES = {
    "住宅大樓(11層含以上有電梯)",
    "華廈(10層含以下有電梯)",
}


def get_recent_roc_seasons(quarters_back=12):
    now = datetime.now(TAIPEI_TZ)
    roc_year = now.year - 1911
    current_q = (now.month - 1) // 3 + 1
    seasons = []
    y, q = roc_year, current_q
    for _ in range(quarters_back + 1):
        seasons.append(f"{y}S{q}")
        q -= 1
        if q < 1:
            q = 4
            y -= 1
    seasons.reverse()
    return seasons


def parse_roc_date(raw):
    """將民國日期（如 1151202 或 0980515 或 880515）轉為 (year, month, day)。"""
    s = "".join(ch for ch in str(raw or "").strip() if ch.isdigit())
    if len(s) == 7:
        y = int(s[:3]) + 1911
        m = int(s[3:5])
        d = int(s[5:7])
    elif len(s) == 6:
        y = int(s[:2]) + 1911
        m = int(s[2:4])
        d = int(s[4:6])
    elif len(s) == 5:
        y = int(s[:3]) + 1911
        m = int(s[3:5])
        d = 15
    else:
        return None
    if not (1950 <= y <= 2035 and 1 <= m <= 12):
        return None
    d = max(1, min(28, d))
    return (y, m, d)


def safe_float(val, default=0.0):
    try:
        s = str(val or "").strip().replace(",", "")
        return float(s) if s else default
    except ValueError:
        return default


def get_recent_10day_releases(days_back=110):
    """產生近 ~110 天內的內政部旬檔發布日期（每月 1、11、21 日，格式 YYYYMMDD），補齊尚未封存成季檔的最新成交資料。"""
    now = datetime.now(TAIPEI_TZ)
    start = now - timedelta(days=days_back)
    releases = []
    y, m = start.year, start.month
    while (y, m) <= (now.year, now.month):
        for day in (1, 11, 21):
            dt = datetime(y, m, day, tzinfo=TAIPEI_TZ)
            if start <= dt <= now:
                releases.append(f"{y:04d}{m:02d}{day:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return releases


def download_csv(url, ctx, zip_member=None):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            raw = resp.read()
            if len(raw) < 120:
                return None
            if zip_member and raw[:2] == b"PK":
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    target = None
                    for name in zf.namelist():
                        if name.lower().endswith(zip_member.lower()):
                            target = name
                            break
                    if not target:
                        return None
                    return zf.read(target).decode("utf-8-sig", errors="replace")
            if raw[:2] == b"PK":
                return None
            return raw.decode("utf-8-sig", errors="replace")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, zipfile.BadZipFile) as e:
        print(f"  [SKIP] {url} ({e})")
        return None


def compute_stats(values):
    if not values:
        return None
    return {
        "avg": round(sum(values) / len(values), 1),
        "median": round(statistics.median(values), 1),
        "count": len(values),
    }


def fetch_moi_trends(config_path, output_path):
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)["moi"]

    city_code = cfg.get("city_code", "a")
    quarters_back = int(cfg.get("quarters_back", 12))
    min_age = float(cfg.get("min_used_age_years", 5))
    min_unit = float(cfg.get("min_unit_price_wan", 20))
    max_unit = float(cfg.get("max_unit_price_wan", 350))
    districts = cfg["districts"]
    district_set = set(districts)

    ctx = ssl.create_default_context()
    seasons = get_recent_roc_seasons(quarters_back)

    urls = [
        (s, f"https://plvr.land.moi.gov.tw/DownloadSeason?season={s}&fileName={city_code}_lvr_land_a.csv", None)
        for s in seasons
    ]
    for rel in get_recent_10day_releases(110):
        urls.append((
            f"10d_{rel}",
            f"https://plvr.land.moi.gov.tw/DownloadHistory?type=csv&fileName={rel}",
            f"{city_code}_lvr_land_a.csv",
        ))
    urls.append(("current", f"https://plvr.land.moi.gov.tw/Download?fileName={city_code}_lvr_land_a.csv", None))

    seen_tx_ids = set()
    # buckets[series_key][district][YYYY-MM] -> list of unit_wan_per_ping
    buckets = {
        "all_used": defaultdict(lambda: defaultdict(list)),
        "elevator_used": defaultdict(lambda: defaultdict(list)),
    }
    loaded_sources = []
    total_raw_rows = 0
    total_valid_rows = 0

    for label, url, zip_member in urls:
        text = download_csv(url, ctx, zip_member=zip_member)
        if not text:
            continue
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
        if not header or "鄉鎮市區" not in header:
            continue
        # 第 2 列為英文欄位說明
        next(reader, None)
        col = {name.strip(): idx for idx, name in enumerate(header)}

        def get_col(row, name):
            idx = col.get(name)
            return row[idx].strip() if idx is not None and idx < len(row) else ""

        source_rows = 0
        for row in reader:
            if len(row) < 23:
                continue
            total_raw_rows += 1
            tx_id = get_col(row, "編號")
            if tx_id:
                if tx_id in seen_tx_ids:
                    continue
                seen_tx_ids.add(tx_id)

            district = get_col(row, "鄉鎮市區")
            if district not in district_set:
                continue

            tx_sign = get_col(row, "交易標的")
            if "房地" not in tx_sign:
                continue

            btype = get_col(row, "建物型態")
            if btype not in RESIDENTIAL_BUILDING_TYPES:
                continue

            main_use = get_col(row, "主要用途")
            if main_use and all(k not in main_use for k in ("住", "國民住宅", "見其他登記事項", "商業用")):
                # 排除純工業/停車/農業用途；台北市住商混合常見「商業用/見其他登記事項」
                continue
            if main_use and any(k in main_use for k in ("工業", "廠房", "停車", "農")):
                continue

            note = get_col(row, "備註")
            if note and any(kw in note for kw in SPECIAL_NOTE_KEYWORDS):
                continue

            tx_date = parse_roc_date(get_col(row, "交易年月日"))
            built_date = parse_roc_date(get_col(row, "建築完成年月"))
            if not tx_date or not built_date:
                continue

            # 屋齡計算（排除新成屋/預售交屋，嚴格定義中古屋）
            age_years = (tx_date[0] - built_date[0]) + (tx_date[1] - built_date[1]) / 12.0
            if age_years < min_age:
                continue

            # 排除車位計算實坪單價（萬/坪）
            total_price = safe_float(get_col(row, "總價元"))
            total_area_m2 = safe_float(get_col(row, "建物移轉總面積平方公尺"))
            park_price = safe_float(get_col(row, "車位總價元"))
            park_area_m2 = safe_float(get_col(row, "車位移轉總面積平方公尺"))
            raw_unit_m2 = safe_float(get_col(row, "單價元平方公尺"))

            unit_m2 = 0.0
            if park_price > 0 and park_area_m2 > 0:
                net_price = total_price - park_price
                net_area = total_area_m2 - park_area_m2
                if net_price > 0 and net_area > 8:
                    unit_m2 = net_price / net_area
            elif raw_unit_m2 > 0:
                unit_m2 = raw_unit_m2
            elif total_price > 0 and total_area_m2 > 8:
                unit_m2 = total_price / total_area_m2

            if unit_m2 <= 0:
                continue

            unit_wan_per_ping = unit_m2 * SQM_PER_PING / 10000.0
            if not (min_unit <= unit_wan_per_ping <= max_unit):
                continue

            ym = f"{tx_date[0]:04d}-{tx_date[1]:02d}"
            buckets["all_used"][district][ym].append(unit_wan_per_ping)
            if btype in ELEVATOR_BUILDING_TYPES:
                buckets["elevator_used"][district][ym].append(unit_wan_per_ping)

            total_valid_rows += 1
            source_rows += 1

        if source_rows > 0:
            loaded_sources.append(label)
            print(f"  [MOI] {label}: +{source_rows} valid used-home deals")

    # 取得近 30 個月（有足夠樣本的月份）
    all_months = sorted({
        ym
        for d in districts
        for ym in buckets["all_used"][d].keys()
    })

    # 過濾掉交易日期異常太舊的補登紀錄，保留近 30 個月
    now = datetime.now(TAIPEI_TZ)
    max_ym = f"{now.year:04d}-{now.month:02d}"
    all_months = [m for m in all_months if m <= max_ym]
    if len(all_months) > 30:
        all_months = all_months[-30:]

    # 若最後月份因實價登錄申報延遲導致全台北市樣本 < 200 筆，移出主趨勢避免最後點位與近3月均價失真
    while len(all_months) > 3:
        last_m = all_months[-1]
        last_cnt = sum(len(buckets["all_used"][d].get(last_m, [])) for d in districts)
        if last_cnt < 200:
            all_months.pop()
        else:
            break

    series_out = {}
    summary_out = {}

    for series_key in ("all_used", "elevator_used"):
        series_out[series_key] = {}
        summary_out[series_key] = {}

        recent_3m = all_months[-3:] if len(all_months) >= 3 else all_months
        prev_3m = all_months[-6:-3] if len(all_months) >= 6 else []
        yoy_3m = all_months[-15:-12] if len(all_months) >= 15 else []

        for d in districts:
            monthly_list = []
            for ym in all_months:
                vals = buckets[series_key][d].get(ym, [])
                st = compute_stats(vals)
                monthly_list.append(st)
            series_out[series_key][d] = monthly_list

            # 近 3 個月加權均價與中位數（最穩定，作為物件溢折價基準）
            r3_vals = [v for ym in recent_3m for v in buckets[series_key][d].get(ym, [])]
            p3_vals = [v for ym in prev_3m for v in buckets[series_key][d].get(ym, [])]
            y3_vals = [v for ym in yoy_3m for v in buckets[series_key][d].get(ym, [])]

            r3_st = compute_stats(r3_vals) or {"avg": None, "median": None, "count": 0}
            p3_st = compute_stats(p3_vals)
            y3_st = compute_stats(y3_vals)

            qoq_pct = None
            if r3_st["avg"] and p3_st and p3_st["avg"]:
                qoq_pct = round((r3_st["avg"] - p3_st["avg"]) / p3_st["avg"] * 100, 1)

            yoy_pct = None
            if r3_st["avg"] and y3_st and y3_st["avg"]:
                yoy_pct = round((r3_st["avg"] - y3_st["avg"]) / y3_st["avg"] * 100, 1)

            summary_out[series_key][d] = {
                "recent3mAvg": r3_st["avg"],
                "recent3mMedian": r3_st["median"],
                "recent3mCount": r3_st["count"],
                "qoqPct": qoq_pct,
                "yoyPct": yoy_pct,
            }

    payload = {
        "updatedAt": datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
        "source": "內政部不動產交易實價登錄開放資料 (plvr.land.moi.gov.tw)",
        "methodology": f"台北市12區中古住宅（屋齡≥{int(min_age)}年），已排除車位價積、親友/特殊交易、預售與毛胚屋，單價為萬/坪。",
        "loadedSeasons": loaded_sources,
        "totalRawRows": total_raw_rows,
        "totalValidDeals": total_valid_rows,
        "months": all_months,
        "recentWindowLabel": f"{all_months[-3]} ~ {all_months[-1]}" if len(all_months) >= 3 else (all_months[-1] if all_months else ""),
        "districts": districts,
        "series": series_out,
        "summary": summary_out,
    }

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"[MOI] Saved {output_path}: {len(all_months)} months ({all_months[0] if all_months else ''}~{all_months[-1] if all_months else ''}), {total_valid_rows} valid deals.")
    return payload


if __name__ == "__main__":
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    fetch_moi_trends(
        os.path.join(base, "config.json"),
        os.path.join(base, "data", "price_trends.json"),
    )
