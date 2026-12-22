#!/usr/bin/env python3
"""
台北市捷運站距離計算與快取模組：
- 內建大台北已通車捷運站 WGS84 座標表（文湖/淡水信義/松山新店/中和新蘆/板南/環狀線）
- 信義房屋：從物件詳情頁 __NEXT_DATA__ 取得精確建物經緯度（以物件 ID 快取於 data/mrt_cache.json）
- 永慶房仲網：以路段地址透過 OpenStreetMap Nominatim 查詢經緯度（以路段快取於 data/geo_cache.json），
  並搭配原站「近捷運XX站」標籤輔助驗證
- 計算最近已通車捷運站名稱、直線距離（公尺）與預估步行時間（分鐘，依直線距離 × 1.25 ÷ 80m/分）
"""

import json
import math
import os
import re
import ssl
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}

NOMINATIM_HEADERS = {
    "User-Agent": "taipei-housing-tracker/1.0 (personal non-commercial tracker)",
    "Accept-Language": "zh-TW,zh;q=0.9",
}

# 大台北已通車捷運站 WGS84 座標表（涵蓋台北市 12 區及相鄰轉乘站）
TAIPEI_MRT_STATIONS = [
    # 淡水信義線 (R)
    ("象山", ["淡水信義線"], 25.032830, 121.569576),
    ("台北101/世貿", ["淡水信義線"], 25.033102, 121.563284),
    ("信義安和", ["淡水信義線"], 25.033310, 121.553526),
    ("大安", ["淡水信義線", "文湖線"], 25.032943, 121.543551),
    ("大安森林公園", ["淡水信義線"], 25.033396, 121.534882),
    ("東門", ["淡水信義線", "中和新蘆線"], 25.033847, 121.528739),
    ("中正紀念堂", ["淡水信義線", "松山新店線"], 25.032729, 121.518270),
    ("台大醫院", ["淡水信義線"], 25.041256, 121.516040),
    ("台北車站", ["淡水信義線", "板南線"], 25.046255, 121.517532),
    ("中山", ["淡水信義線", "松山新店線"], 25.052685, 121.520392),
    ("雙連", ["淡水信義線"], 25.057805, 121.520627),
    ("民權西路", ["淡水信義線", "中和新蘆線"], 25.062905, 121.519320),
    ("圓山", ["淡水信義線"], 25.071353, 121.520118),
    ("劍潭", ["淡水信義線"], 25.084873, 121.525078),
    ("士林", ["淡水信義線"], 25.093538, 121.526230),
    ("芝山", ["淡水信義線"], 25.103060, 121.522514),
    ("明德", ["淡水信義線"], 25.109721, 121.518847),
    ("石牌", ["淡水信義線"], 25.114523, 121.515559),
    ("唭哩岸", ["淡水信義線"], 25.120872, 121.506252),
    ("奇岩", ["淡水信義線"], 25.125491, 121.501132),
    ("北投", ["淡水信義線"], 25.131841, 121.498633),

    # 松山新店線 (G)
    ("松山", ["松山新店線"], 25.050118, 121.577662),
    ("南京三民", ["松山新店線"], 25.051652, 121.564112),
    ("台北小巨蛋", ["松山新店線"], 25.051962, 121.551598),
    ("南京復興", ["松山新店線", "文湖線"], 25.052319, 121.544011),
    ("松江南京", ["松山新店線", "中和新蘆線"], 25.052015, 121.533075),
    ("北門", ["松山新店線"], 25.049578, 121.510190),
    ("西門", ["松山新店線", "板南線"], 25.042090, 121.508303),
    ("小南門", ["松山新店線"], 25.035568, 121.510547),
    ("古亭", ["松山新店線", "中和新蘆線"], 25.026357, 121.522873),
    ("台電大樓", ["松山新店線"], 25.020725, 121.528169),
    ("公館", ["松山新店線"], 25.014908, 121.534216),
    ("萬隆", ["松山新店線"], 25.001853, 121.539051),
    ("景美", ["松山新店線"], 24.993106, 121.541145),
    ("大坪林", ["松山新店線", "環狀線"], 24.982898, 121.541354),
    ("七張", ["松山新店線"], 24.975285, 121.542950),

    # 文湖線 (BR)
    ("動物園", ["文湖線"], 24.998197, 121.579338),
    ("木柵", ["文湖線"], 24.998241, 121.573145),
    ("萬芳社區", ["文湖線"], 24.998585, 121.568102),
    ("萬芳醫院", ["文湖線"], 24.999386, 121.558152),
    ("辛亥", ["文湖線"], 25.005475, 121.557107),
    ("麟光", ["文湖線"], 25.018535, 121.558791),
    ("六張犁", ["文湖線"], 25.023777, 121.553115),
    ("科技大樓", ["文湖線"], 25.026125, 121.543437),
    ("忠孝復興", ["文湖線", "板南線"], 25.041629, 121.543767),
    ("中山國中", ["文湖線"], 25.060849, 121.544227),
    ("松山機場", ["文湖線"], 25.063000, 121.551996),
    ("大直", ["文湖線"], 25.079477, 121.546895),
    ("劍南路", ["文湖線"], 25.084853, 121.555592),
    ("西湖", ["文湖線"], 25.082133, 121.567213),
    ("港墘", ["文湖線"], 25.080028, 121.575081),
    ("文德", ["文湖線"], 25.078532, 121.584761),
    ("內湖", ["文湖線"], 25.083661, 121.594408),
    ("大湖公園", ["文湖線"], 25.083845, 121.602141),
    ("葫洲", ["文湖線"], 25.072701, 121.607158),
    ("東湖", ["文湖線"], 25.067247, 121.611499),
    ("南港軟體園區", ["文湖線"], 25.059905, 121.615953),
    ("南港展覽館", ["文湖線", "板南線"], 25.055288, 121.617500),

    # 中和新蘆線 (O)
    ("頂溪", ["中和新蘆線"], 25.013821, 121.515485),
    ("忠孝新生", ["中和新蘆線", "板南線"], 25.042356, 121.532905),
    ("行天宮", ["中和新蘆線"], 25.059751, 121.533165),
    ("中山國小", ["中和新蘆線"], 25.062653, 121.526417),
    ("大橋頭", ["中和新蘆線"], 25.063274, 121.512872),
    ("台北橋", ["中和新蘆線"], 25.063003, 121.500766),

    # 板南線 (BL)
    ("龍山寺", ["板南線"], 25.035280, 121.499826),
    ("善導寺", ["板南線"], 25.044823, 121.523208),
    ("忠孝敦化", ["板南線"], 25.041478, 121.551098),
    ("國父紀念館", ["板南線"], 25.041349, 121.557802),
    ("市政府", ["板南線"], 25.041171, 121.565228),
    ("永春", ["板南線"], 25.040859, 121.576293),
    ("後山埤", ["板南線"], 25.045055, 121.582522),
    ("昆陽", ["板南線"], 25.050461, 121.593268),
    ("南港", ["板南線"], 25.052116, 121.606686),
]

STATION_NAME_SET = {s[0] for s in TAIPEI_MRT_STATIONS}
STATION_BY_NAME = {s[0]: s for s in TAIPEI_MRT_STATIONS}


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def find_nearest_mrt(lat, lng):
    best = None
    best_dist = 1e9
    for name, lines, slat, slng in TAIPEI_MRT_STATIONS:
        d = haversine_m(lat, lng, slat, slng)
        if d < best_dist:
            best_dist = d
            best = (name, lines)
    if not best:
        return None
    dist_m = int(round(best_dist))
    walk_min = max(1, int(round(dist_m * 1.25 / 80.0)))
    return {
        "nearestMrt": best[0],
        "nearestMrtLines": best[1],
        "mrtDistanceM": dist_m,
        "mrtWalkMin": walk_min,
    }


def extract_sinyi_coords(url, ctx):
    """從信義房屋詳情頁 __NEXT_DATA__ 取得該物件精確建物座標 (lat, lng)。"""
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=18, context=ctx) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            return None
        s = m.group(1)
        m_lat = re.search(r'"latitude"\s*:\s*(25\.\d+|24\.\d+)', s)
        m_lng = re.search(r'"longitude"\s*:\s*(121\.\d+)', s)
        if m_lat and m_lng:
            lat = float(m_lat.group(1))
            lng = float(m_lng.group(1))
            if 24.90 <= lat <= 25.25 and 121.40 <= lng <= 121.70:
                return (lat, lng)
    except Exception:
        pass
    return None


def geocode_nominatim(query, ctx):
    """使用 OpenStreetMap Nominatim 查詢台北市路段/社區座標（回傳 (lat, lng) 或 None）。"""
    q = str(query or "").strip()
    if not q or len(q) <= 6:  # 跳過僅「台北市中山區」這種過粗地址
        return None
    url = "https://nominatim.openstreetmap.org/search?format=json&limit=1&countrycodes=tw&q=" + urllib.parse.quote(q)
    try:
        req = urllib.request.Request(url, headers=NOMINATIM_HEADERS)
        with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
            arr = json.loads(resp.read().decode("utf-8", errors="replace"))
        if arr:
            lat = float(arr[0]["lat"])
            lng = float(arr[0]["lon"])
            if 24.90 <= lat <= 25.25 and 121.40 <= lng <= 121.70:
                return (lat, lng)
    except Exception:
        pass
    return None


def extract_operational_mrt_from_tags(tags):
    """從永慶標籤（如「近捷運行天宮站」）找出已通車的台北捷運站。"""
    found = []
    for t in (tags or []):
        m = re.search(r"近捷運(.+?)站$", str(t).strip())
        if m:
            sname = m.group(1).strip()
            if sname in STATION_NAME_SET:
                found.append(sname)
    return found


def load_json_safe(path, fallback):
    if not os.path.exists(path):
        return fallback
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return fallback


def enrich_listings_with_mrt(listings, mrt_cache_path, geo_cache_path, max_new_sinyi=200, max_new_geo=150):
    """
    替每筆物件補上 nearestMrt / nearestMrtLines / mrtDistanceM / mrtWalkMin / mrtPrecision。
    使用 mrt_cache.json（物件精確座標快取）與 geo_cache.json（路段座標快取），確保日後每日執行極速。
    """
    ctx = ssl.create_default_context()
    mrt_cache = load_json_safe(mrt_cache_path, {})
    geo_cache = load_json_safe(geo_cache_path, {})

    # 1. 信義房屋：針對尚未快取的物件並行取得精確座標
    sinyi_todo = [
        item for item in listings
        if item.get("sourceKey") == "sinyi" and item["id"] not in mrt_cache
    ][:max_new_sinyi]

    if sinyi_todo:
        print(f"  [MRT] Resolving exact coordinates for {len(sinyi_todo)} new Sinyi listings...")

        def worker(item):
            coords = extract_sinyi_coords(item["url"], ctx)
            return item["id"], coords

        ok_cnt = 0
        with ThreadPoolExecutor(max_workers=5) as ex:
            futures = [ex.submit(worker, it) for it in sinyi_todo]
            for fut in as_completed(futures):
                uid, coords = fut.result()
                if coords:
                    mrt_cache[uid] = {"lat": coords[0], "lng": coords[1]}
                    ok_cnt += 1
        print(f"  [MRT] Sinyi exact coords resolved: {ok_cnt}/{len(sinyi_todo)}")

    # 2. 永慶（及其他缺少精確座標者）：針對尚未快取的唯一路段透過 Nominatim 查詢
    unique_addrs_todo = []
    seen_q = set()
    for item in listings:
        if item["id"] in mrt_cache:
            continue
        addr = str(item.get("address") or "").strip()
        if addr and len(addr) > 6 and addr not in geo_cache and addr not in seen_q:
            seen_q.add(addr)
            unique_addrs_todo.append(addr)

    unique_addrs_todo = unique_addrs_todo[:max_new_geo]
    if unique_addrs_todo:
        print(f"  [MRT] Geocoding {len(unique_addrs_todo)} new Taipei road addresses via Nominatim...")
        geo_ok = 0
        for idx, addr in enumerate(unique_addrs_todo):
            coords = geocode_nominatim(addr, ctx)
            if coords:
                geo_cache[addr] = {"lat": coords[0], "lng": coords[1]}
                geo_ok += 1
            else:
                geo_cache[addr] = None
            if idx < len(unique_addrs_todo) - 1:
                time.sleep(1.05)  # 遵守 Nominatim 1 req/sec 禮貌速率限制
        print(f"  [MRT] Nominatim geocoded: {geo_ok}/{len(unique_addrs_todo)}")

    # 3. 套用計算結果至每筆物件
    resolved_exact = 0
    resolved_road = 0
    resolved_tag = 0

    for item in listings:
        uid = item["id"]
        info = None
        precision = ""

        # 優先 A：物件精確座標（信義）
        if uid in mrt_cache and mrt_cache[uid]:
            c = mrt_cache[uid]
            info = find_nearest_mrt(c["lat"], c["lng"])
            if info:
                precision = "exact"
                resolved_exact += 1

        # 優先 B：路段座標（永慶）
        if not info:
            addr = str(item.get("address") or "").strip()
            c = geo_cache.get(addr)
            if c:
                # 若永慶本身標籤已指明某個已通車捷運站，檢查路段座標算出的距離
                info = find_nearest_mrt(c["lat"], c["lng"])
                tag_stations = extract_operational_mrt_from_tags(item.get("tags"))
                if info and tag_stations:
                    # 若原站標註近某已通車捷運站，且路段中心到該站距離 <= 1200m，可取較近者
                    best_tag_info = None
                    for st_name in tag_stations:
                        st = STATION_BY_NAME[st_name]
                        d_m = int(round(haversine_m(c["lat"], c["lng"], st[2], st[3])))
                        if best_tag_info is None or d_m < best_tag_info["mrtDistanceM"]:
                            best_tag_info = {
                                "nearestMrt": st[0],
                                "nearestMrtLines": st[1],
                                "mrtDistanceM": d_m,
                                "mrtWalkMin": max(1, int(round(d_m * 1.25 / 80.0))),
                            }
                    if best_tag_info and best_tag_info["mrtDistanceM"] < info["mrtDistanceM"]:
                        info = best_tag_info
                if info:
                    precision = "road"
                    resolved_road += 1

        # 備援 C：若路段查無座標但永慶有「近捷運XX站」標籤
        if not info:
            tag_stations = extract_operational_mrt_from_tags(item.get("tags"))
            if tag_stations:
                st = STATION_BY_NAME[tag_stations[0]]
                info = {
                    "nearestMrt": st[0],
                    "nearestMrtLines": st[1],
                    "mrtDistanceM": 550,  # 永慶「近捷運」標籤通常為 ~500-600m 內
                    "mrtWalkMin": 8,
                }
                precision = "tag"
                resolved_tag += 1

        if info:
            item["nearestMrt"] = info["nearestMrt"]
            item["nearestMrtLines"] = info["nearestMrtLines"]
            item["mrtDistanceM"] = info["mrtDistanceM"]
            item["mrtWalkMin"] = info["mrtWalkMin"]
            item["mrtPrecision"] = precision
        else:
            item["nearestMrt"] = None
            item["nearestMrtLines"] = []
            item["mrtDistanceM"] = None
            item["mrtWalkMin"] = None
            item["mrtPrecision"] = ""

    # 儲存快取
    os.makedirs(os.path.dirname(mrt_cache_path), exist_ok=True)
    with open(mrt_cache_path, "w", encoding="utf-8") as f:
        json.dump(mrt_cache, f, ensure_ascii=False, indent=2)
    with open(geo_cache_path, "w", encoding="utf-8") as f:
        json.dump(geo_cache, f, ensure_ascii=False, indent=2)

    print(f"  [MRT] Enriched listings: exact={resolved_exact}, road={resolved_road}, tag={resolved_tag} / total={len(listings)}")
    return listings
