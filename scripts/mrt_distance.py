#!/usr/bin/env python3
"""
台北市捷運站距離 + 物件詳情（車位類型 / 車位價 / 車位坪數 / 不含車位單價）計算與快取模組：
- 內建大台北已通車捷運站 WGS84 座標表（文湖/淡水信義/松山新店/中和新蘆/板南/環狀線）
- 信義房屋：從物件詳情頁 __NEXT_DATA__ 取得精確建物經緯度、車位類型/車位價、停車空間坪數、主+陽、樓層
- 永慶房仲網：
  * 含車位物件：從詳情頁取得「含車位坪數」與原站「扣除車位價/車位坪數」單價
  * 捷運距離：以路段地址透過 OpenStreetMap Nominatim 查詢經緯度（快取於 data/geo_cache.json），並搭配近捷運標籤輔助
- 物件詳情快取統一存於 data/mrt_cache.json（與既有 GitHub Actions 排程相容，日後每日只查新上架物件）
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


def normalize_parking_category(parking_text, is_parking=False):
    """將各平台車位描述標準化為統一分類，供前端篩選。"""
    t = str(parking_text or "").strip()
    if not t or t in ("無", "無車位", "沒有", "無停車位"):
        return "其他車位" if is_parking else "無車位"
    if "坡道平面" in t:
        return "坡道平面"
    if "昇降平面" in t or "升降平面" in t:
        return "升降平面"
    if "坡道機械" in t:
        return "坡道機械"
    if any(k in t for k in ("昇降機械", "升降機械", "塔式", "倉儲", "機械", "平移")):
        return "機械/塔式"
    if "平面" in t:
        return "坡道平面"
    return "其他車位"


def _find_sinyi_house_obj(node):
    if isinstance(node, dict):
        if "parking" in node and ("areaBuilding" in node or "totalPrice" in node):
            return node
        for v in node.values():
            r = _find_sinyi_house_obj(v)
            if r is not None:
                return r
    elif isinstance(node, list):
        for v in node:
            r = _find_sinyi_house_obj(v)
            if r is not None:
                return r
    return None


def extract_sinyi_detail(url, ctx):
    """從信義房屋詳情頁 __NEXT_DATA__ 取得座標、車位類型/車位價/車位坪數、主+陽、樓層。"""
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=18, context=ctx) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            return None
        nd = json.loads(m.group(1))
        obj = _find_sinyi_house_obj(nd)
        if not obj:
            return None

        lat = obj.get("latitude")
        lng = obj.get("longitude")
        if lat is not None and lng is not None:
            lat, lng = float(lat), float(lng)
            if not (24.90 <= lat <= 25.25 and 121.40 <= lng <= 121.70):
                lat, lng = None, None

        is_parking = bool(obj.get("isParking"))
        parking_raw = str(obj.get("parking") or "").strip()
        if parking_raw in ("無", "無車位", "None"):
            parking_raw = ""

        # 解析信義車位價，例如「1個升降機械(車位總價：200萬)」或「車位總價：250萬」
        car_price_wan = None
        m_cp = re.search(r"車位(?:總)?價[：:\s]*([\d,]+(?:\.\d+)?)\s*萬", parking_raw)
        if m_cp:
            try:
                car_price_wan = float(m_cp.group(1).replace(",", ""))
            except ValueError:
                car_price_wan = None

        # 解析信義 areaInfo 中的停車空間坪數與主+陽
        car_ping = None
        main_ping = None
        area_info = obj.get("areaInfo")
        if isinstance(area_info, list):
            for entry in area_info:
                if not isinstance(entry, dict):
                    continue
                t = str(entry.get("title") or "")
                a = entry.get("area")
                if a is None:
                    continue
                try:
                    a_val = float(a)
                except (ValueError, TypeError):
                    continue
                if "停車" in t or "車位" in t:
                    if a_val > 0:
                        car_ping = round(a_val, 2)
                elif t == "主+陽" and a_val > 0:
                    main_ping = round(a_val, 2)

        if main_ping is None and obj.get("pingUsed"):
            try:
                v = float(obj["pingUsed"])
                if v > 0:
                    main_ping = round(v, 2)
            except (ValueError, TypeError):
                pass

        floor_text = ""
        fl = str(obj.get("floor") or "").strip()
        fls = str(obj.get("floors") or "").strip()
        if fl and fls:
            floor_text = f"{fl}/{fls}樓"
        elif fl:
            floor_text = f"{fl}樓"

        site_uni_price = None
        raw_uni = obj.get("uniPrice")
        if isinstance(raw_uni, (int, float)) and 20 <= float(raw_uni) <= 350:
            site_uni_price = round(float(raw_uni), 2)

        return {
            "detailV2": True,
            "lat": lat,
            "lng": lng,
            "isParking": is_parking or bool(parking_raw),
            "parking": parking_raw,
            "carPriceWan": car_price_wan,
            "carPing": car_ping,
            "mainPing": main_ping,
            "floor": floor_text,
            "siteUniPrice": site_uni_price,
        }
    except Exception:
        return None


def extract_yungching_parking_detail(url, ctx):
    """從永慶房仲網詳情頁取得「含車位坪數」與原站「扣除車位價/車位坪數」單價。"""
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=18, context=ctx) as resp:
            html = resp.read().decode("utf-8", errors="replace")

        # 範例：(含車位13.30坪) 或 含車位 10.50 坪
        car_ping = None
        m_cping = re.search(r"含車位\s*([\d.]+)\s*坪", html)
        if m_cping:
            try:
                v = float(m_cping.group(1))
                if 0 < v < 40:
                    car_ping = round(v, 2)
            except ValueError:
                pass

        # 範例：含車位價250萬元
        car_price_wan = None
        m_cprice = re.search(r"含車位價\s*([\d,]+(?:\.\d+)?)\s*萬", html)
        if m_cprice:
            try:
                v = float(m_cprice.group(1).replace(",", ""))
                if 0 < v < 1500:
                    car_price_wan = round(v, 1)
            except ValueError:
                pass

        # 範例：單價63.47萬/坪 ... 扣除車位價/車位坪數
        site_ex_park_uni = None
        m_uni = re.search(r"單價\s*(?:<[^>]+>\s*)*([\d.]+)\s*萬/坪[\s\S]{0,160}?扣除車位價/車位坪數", html)
        if m_uni:
            try:
                v = float(m_uni.group(1))
                if 20 <= v <= 350:
                    site_ex_park_uni = round(v, 2)
            except ValueError:
                pass

        return {
            "detailV2": True,
            "carPing": car_ping,
            "carPriceWan": car_price_wan,
            "siteExParkUniPrice": site_ex_park_uni,
        }
    except Exception:
        return None


def extract_hbhousing_parking_detail(url, ctx):
    """從住商不動產詳情頁 __NUXT_DATA__ 取得精確車位類型（parkingMethod）、車位坪數與單價。"""
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=18, context=ctx) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        m = re.search(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            return None
        arr = json.loads(m.group(1))

        def res(idx, d=0):
            if d > 4 or not isinstance(idx, int) or idx < 0 or idx >= len(arr):
                return idx
            v = arr[idx]
            if isinstance(v, list):
                if len(v) == 2 and isinstance(v[0], str) and v[0] in ("ShallowReactive", "Reactive", "Ref"):
                    return res(v[1], d + 1)
                return [res(x, d + 1) if isinstance(x, int) else x for x in v[:10]]
            if isinstance(v, dict):
                return {k: (res(val, d + 1) if isinstance(val, int) else val) for k, val in v.items()}
            return v

        target = None
        for i, it in enumerate(arr):
            if isinstance(it, dict) and "parkingArea" in it and "uprice" in it:
                target = res(i)
                break
        if not target:
            return None

        pm = str(target.get("parkingMethod") or "").strip()
        p_area = float(target.get("parkingArea") or 0)
        f_area = float(target.get("facilityParkingArea") or 0)
        car_ping = round(p_area if p_area > 0 else f_area, 2) if (p_area > 0 or f_area > 0) else None
        if car_ping is not None and car_ping >= 40:
            car_ping = None

        uprice = target.get("uprice")
        site_uni = None
        if isinstance(uprice, (int, float)) and 20 <= float(uprice) <= 350:
            site_uni = round(float(uprice), 2)

        return {
            "detailV2": True,
            "parkingMethod": pm,
            "carPing": car_ping,
            "siteUniPrice": site_uni,
        }
    except Exception:
        return None


def geocode_nominatim(query, ctx):
    """使用 OpenStreetMap Nominatim 查詢台北市路段/社區座標（回傳 (lat, lng) 或 None）。"""
    q = str(query or "").strip()
    if not q or len(q) <= 6:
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


def compute_ex_parking_unit_price(item, detail_entry=None):
    """
    計算扣除車位價與車位坪數後的純建物單價（萬/坪），並標記是否已排除車位。
    """
    price = item.get("priceWan")
    total_ping = item.get("totalPing")
    raw_unit = round(price / total_ping, 1) if (price and total_ping and total_ping > 0) else None
    item["rawUnitPriceWan"] = raw_unit

    has_parking = bool(item.get("hasParking"))
    car_price = item.get("carPriceWan")
    car_ping = item.get("carPing")
    site_ex_uni = detail_entry.get("siteExParkUniPrice") if detail_entry else None
    site_sy_uni = detail_entry.get("siteUniPrice") if detail_entry else None

    if not has_parking:
        item["unitPriceWan"] = raw_unit
        item["unitPriceExcludesParking"] = True
        item["unitPriceNote"] = "無車位"
        return

    # 1. 有明確車位價 + 車位坪數：直接精算 (總價 - 車位價) / (建坪 - 車位坪)
    if price and total_ping and car_price and car_price > 0 and car_ping and car_ping > 0:
        net_price = price - car_price
        net_ping = total_ping - car_ping
        if net_price > 0 and net_ping >= 5:
            calc = round(net_price / net_ping, 1)
            if 15 <= calc <= 350:
                item["unitPriceWan"] = calc
                item["unitPriceExcludesParking"] = True
                item["unitPriceNote"] = f"已扣車位 {car_price:g}萬 / {car_ping:g}坪"
                return

    # 2. 永慶原站已標示「扣除車位價/車位坪數」之單價
    if site_ex_uni and 15 <= site_ex_uni <= 350:
        item["unitPriceWan"] = round(site_ex_uni, 1)
        item["unitPriceExcludesParking"] = True
        item["unitPriceNote"] = "依原站扣除車位單價"
        return

    # 3. 信義原站數值型單價（僅在不含車位拆算字串時才為數字）
    if site_sy_uni and 15 <= site_sy_uni <= 350:
        item["unitPriceWan"] = round(site_sy_uni, 1)
        item["unitPriceExcludesParking"] = True
        item["unitPriceNote"] = "依原站建物單價"
        return

    # 4. 含車位但原站未拆列單獨車位價或車位坪數 → 誠實標示為「含車位單價」
    item["unitPriceWan"] = raw_unit
    item["unitPriceExcludesParking"] = False
    if car_price and not car_ping:
        item["unitPriceNote"] = f"含車位價 {car_price:g}萬（原站未揭露車位坪數）"
    elif car_ping and not car_price:
        item["unitPriceNote"] = f"含車位 {car_ping:g}坪（原站未揭露車位價）"
    else:
        item["unitPriceNote"] = "含車位未拆算"


def enrich_listings_with_details_and_mrt(listings, mrt_cache_path, geo_cache_path, max_new_details=600, max_new_geo=300):
    """
    替每筆物件補上：
    - 車位欄位：hasParking / parkingCategory / parking / carPriceWan / carPing
    - 扣除車位單價：unitPriceWan / rawUnitPriceWan / unitPriceExcludesParking / unitPriceNote
    - 捷運資訊：nearestMrt / nearestMrtLines / mrtDistanceM / mrtWalkMin / mrtPrecision
    所有詳情與座標快取於 data/mrt_cache.json 與 data/geo_cache.json。
    """
    ctx = ssl.create_default_context()
    mrt_cache = load_json_safe(mrt_cache_path, {})
    geo_cache = load_json_safe(geo_cache_path, {})

    # 1. 信義房屋：尚未取得 detailV2 的物件（並行抓詳情：座標 + 車位 + 坪數）
    sinyi_todo = [
        item for item in listings
        if item.get("sourceKey") == "sinyi"
        and not (isinstance(mrt_cache.get(item["id"]), dict) and mrt_cache[item["id"]].get("detailV2"))
    ][:max_new_details]

    if sinyi_todo:
        print(f"  [DETAIL] Fetching Sinyi detail (coords + parking/area) for {len(sinyi_todo)} listings...")

        def sy_worker(item):
            return item["id"], extract_sinyi_detail(item["url"], ctx)

        ok_cnt = 0
        with ThreadPoolExecutor(max_workers=6) as ex:
            futures = [ex.submit(sy_worker, it) for it in sinyi_todo]
            for fut in as_completed(futures):
                uid, detail = fut.result()
                if detail:
                    prev = mrt_cache.get(uid) if isinstance(mrt_cache.get(uid), dict) else {}
                    merged = dict(prev)
                    merged.update({k: v for k, v in detail.items() if v is not None or k not in ("lat", "lng")})
                    mrt_cache[uid] = merged
                    ok_cnt += 1
        print(f"  [DETAIL] Sinyi details resolved: {ok_cnt}/{len(sinyi_todo)}")

    # 2. 永慶房仲網：僅針對「有車位」且尚未取得 detailV2 的物件抓車位坪數與扣除車位單價
    yc_park_todo = [
        item for item in listings
        if item.get("sourceKey") == "yungching"
        and (bool(item.get("parking")) or bool(item.get("carPriceWan")))
        and not (isinstance(mrt_cache.get(item["id"]), dict) and mrt_cache[item["id"]].get("detailV2"))
    ][:max_new_details]

    if yc_park_todo:
        print(f"  [DETAIL] Fetching Yungching parking details (car ping & ex-parking price) for {len(yc_park_todo)} listings...")

        def yc_worker(item):
            return item["id"], extract_yungching_parking_detail(item["url"], ctx)

        ok_cnt = 0
        with ThreadPoolExecutor(max_workers=6) as ex:
            futures = [ex.submit(yc_worker, it) for it in yc_park_todo]
            for fut in as_completed(futures):
                uid, detail = fut.result()
                if detail:
                    mrt_cache[uid] = detail
                    ok_cnt += 1
        print(f"  [DETAIL] Yungching parking details resolved: {ok_cnt}/{len(yc_park_todo)}")

    # 2.5 住商不動產：僅針對「有車位」且尚未取得 detailV2 的物件抓精確車位類型與車位坪數
    hb_park_todo = [
        item for item in listings
        if item.get("sourceKey") == "hbhousing"
        and bool(item.get("parking")) and str(item.get("parking")) not in ("無", "無車位")
        and not (isinstance(mrt_cache.get(item["id"]), dict) and mrt_cache[item["id"]].get("detailV2"))
    ][:max_new_details]

    if hb_park_todo:
        print(f"  [DETAIL] Fetching HBHousing parking details for {len(hb_park_todo)} listings...")

        def hb_worker(item):
            return item["id"], extract_hbhousing_parking_detail(item["url"], ctx)

        ok_cnt = 0
        with ThreadPoolExecutor(max_workers=6) as ex:
            futures = [ex.submit(hb_worker, it) for it in hb_park_todo]
            for fut in as_completed(futures):
                uid, detail = fut.result()
                if detail:
                    mrt_cache[uid] = detail
                    ok_cnt += 1
        print(f"  [DETAIL] HBHousing parking details resolved: {ok_cnt}/{len(hb_park_todo)}")

    # 3. 永慶（及其他缺少精確座標者）：查詢唯一路段座標
    unique_addrs_todo = []
    seen_q = set()
    for item in listings:
        if item.get("lat") and item.get("lng"):
            continue
        c = mrt_cache.get(item["id"])
        if isinstance(c, dict) and c.get("lat") and c.get("lng"):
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
                time.sleep(1.05)
        print(f"  [MRT] Nominatim geocoded: {geo_ok}/{len(unique_addrs_todo)}")

    # 4. 套用車位、不含車位單價、捷運距離至每筆物件
    stats = {"ex_park_deducted": 0, "has_park_unsplit": 0, "no_park": 0, "exact": 0, "road": 0, "tag": 0}

    for item in listings:
        uid = item["id"]
        det = mrt_cache.get(uid) if isinstance(mrt_cache.get(uid), dict) else {}

        # 合併詳情頁抓到的車位與面積資訊
        if item.get("sourceKey") == "sinyi" and det.get("detailV2"):
            if det.get("parking"):
                item["parking"] = det["parking"]
            elif not det.get("isParking"):
                item["parking"] = ""
            if det.get("carPriceWan"):
                item["carPriceWan"] = det["carPriceWan"]
            if det.get("carPing"):
                item["carPing"] = det["carPing"]
            if det.get("mainPing") and not item.get("mainPing"):
                item["mainPing"] = det["mainPing"]
            if det.get("floor") and not item.get("floor"):
                item["floor"] = det["floor"]
            is_park = bool(det.get("isParking") or item.get("parking") or item.get("carPriceWan") or item.get("carPing"))
        else:
            if item.get("sourceKey") == "hbhousing" and det.get("detailV2"):
                if det.get("parkingMethod"):
                    item["parking"] = det["parkingMethod"]
            if det.get("carPing") and not item.get("carPing"):
                item["carPing"] = det["carPing"]
            if det.get("carPriceWan") and not item.get("carPriceWan"):
                item["carPriceWan"] = det["carPriceWan"]
            is_park = bool(
                (item.get("parking") and str(item.get("parking")).strip() not in ("無", "無車位"))
                or item.get("carPriceWan")
                or item.get("carPing")
            )

        item["hasParking"] = is_park
        item["parkingCategory"] = normalize_parking_category(item.get("parking"), is_parking=is_park)

        # 重算扣除車位單價
        compute_ex_parking_unit_price(item, detail_entry=det)
        if not item["hasParking"]:
            stats["no_park"] += 1
        elif item["unitPriceExcludesParking"]:
            stats["ex_park_deducted"] += 1
        else:
            stats["has_park_unsplit"] += 1

        # 捷運距離計算（優先採用物件自帶精確經緯度，如住商/中信或信義快取座標）
        info = None
        precision = ""
        item_lat = item.get("lat") or det.get("lat")
        item_lng = item.get("lng") or det.get("lng")
        if item_lat and item_lng:
            info = find_nearest_mrt(float(item_lat), float(item_lng))
            if info:
                precision = "exact"
                stats["exact"] += 1

        if not info:
            addr = str(item.get("address") or "").strip()
            c = geo_cache.get(addr)
            if c:
                info = find_nearest_mrt(c["lat"], c["lng"])
                tag_stations = extract_operational_mrt_from_tags(item.get("tags"))
                if info and tag_stations:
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
                    stats["road"] += 1

        if not info:
            tag_stations = extract_operational_mrt_from_tags(item.get("tags"))
            if tag_stations:
                st = STATION_BY_NAME[tag_stations[0]]
                info = {
                    "nearestMrt": st[0],
                    "nearestMrtLines": st[1],
                    "mrtDistanceM": 550,
                    "mrtWalkMin": 8,
                }
                precision = "tag"
                stats["tag"] += 1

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

    os.makedirs(os.path.dirname(mrt_cache_path), exist_ok=True)
    with open(mrt_cache_path, "w", encoding="utf-8") as f:
        json.dump(mrt_cache, f, ensure_ascii=False, indent=2)
    with open(geo_cache_path, "w", encoding="utf-8") as f:
        json.dump(geo_cache, f, ensure_ascii=False, indent=2)

    print(
        f"  [ENRICH] Parking unit price: no_park={stats['no_park']}, "
        f"ex_park_deducted={stats['ex_park_deducted']}, unsplit={stats['has_park_unsplit']} | "
        f"MRT: exact={stats['exact']}, road={stats['road']}, tag={stats['tag']}"
    )
    return listings


# 向下相容別名
enrich_listings_with_mrt = enrich_listings_with_details_and_mrt
