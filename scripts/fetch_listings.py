#!/usr/bin/env python3
"""
抓取台北市 中山區、中正區、松山區、文山區 釋出物件（永慶房仲網 + 信義房屋）：
- 條件：電梯大樓、電梯華廈、2 房或以上（排除純商辦、店面、廠辦、土地）
- 自動比對歷史快照（data/price_history.json），標記「新上架 NEW」與「降價金額」
- 結合實價登錄同區電梯大樓/華廈近期均價，自動計算每筆物件開價的溢價/折價百分比
- 若某平台因暫時性網路異常抓取失敗，自動保留該平台前一次資料不清空畫面
"""

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone, timedelta
try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None
from mrt_distance import enrich_listings_with_details_and_mrt

TAIPEI_TZ = timezone(timedelta(hours=8))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}

ALLOWED_TYPES = ("大樓", "華廈")
EXCLUDED_TYPE_KEYWORDS = ("辦公", "商辦", "店面", "廠辦", "土地", "車位", "農舍", "透天", "公寓", "別墅")
EXCLUDED_TITLE_KEYWORDS = ("純辦", "商辦", "A辦", "辦公室", "店面", "金店", "收租店", "廠辦", "車位專賣")


def fetch_html(url, ctx, retries=2):
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=22, context=ctx) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise last_err


def parse_number(text):
    if text is None:
        return None
    m = re.search(r"([\d,]+(?:\.\d+)?)", str(text))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def parse_rooms(layout_text):
    if not layout_text:
        return None
    m = re.search(r"(\d+)\s*房", str(layout_text))
    return int(m.group(1)) if m else None


def normalize_building_type(raw_type):
    t = str(raw_type or "").strip()
    if not t:
        return ""
    if any(bad in t for bad in EXCLUDED_TYPE_KEYWORDS):
        return ""
    if "華廈" in t:
        return "電梯華廈"
    if "大樓" in t:
        return "電梯大樓"
    return ""


def is_valid_residential_listing(item, min_rooms, max_price_wan, max_age_years):
    if not item.get("buildingType"):
        return False
    title = item.get("title", "")
    if any(bad in title for bad in EXCLUDED_TITLE_KEYWORDS):
        return False
    price = item.get("priceWan")
    if not price or price <= 0:
        return False
    if max_price_wan and price > max_price_wan:
        return False
    rooms = item.get("rooms")
    if rooms is not None and rooms < min_rooms:
        return False
    age = item.get("ageYears")
    if max_age_years and age is not None and age > max_age_years:
        return False
    return True


def scrape_yungching_district(district_name, pages, delay, ctx, max_price_wan=None):
    items_by_id = {}
    price_seg = f"-{int(max_price_wan)}_price/" if max_price_wan else ""
    path_seg = urllib.parse.quote(f"台北市-{district_name}_c/{price_seg}2-_rm/電梯大樓,華廈_type/")
    base_url = f"https://buy.yungching.com.tw/region/{path_seg}"

    for pg in range(1, pages + 1):
        url = base_url if pg == 1 else f"{base_url}?pg={pg}"
        html = fetch_html(url, ctx)
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.select("li.search-result-list-item")
        if not cards:
            break

        page_new = 0
        for li in cards:
            a = li.select_one("a.link[href]") or li.select_one("a[href*='house/']")
            if not a:
                continue
            href = a.get("href", "").strip()
            m_id = re.search(r"house/(\d+)", href)
            if not m_id:
                continue
            raw_id = m_id.group(1)
            uid = f"yc_{raw_id}"
            if uid in items_by_id:
                continue

            full_url = f"https://buy.yungching.com.tw/house/{raw_id}"
            title_el = li.select_one(".caseName")
            addr_el = li.select_one("span.address")
            comm_el = li.select_one("span.community")
            type_el = li.select_one(".caseType")
            reg_el = li.select_one(".regArea")
            main_el = li.select_one(".mainArea")
            price_el = li.select_one("div.price")
            origin_el = li.select_one("span.origin-price")
            car_el = li.select_one("span.car-price")
            info_el = li.select_one(".case-info")
            img_el = li.select_one(".img-wrapper img")

            title = title_el.get_text(strip=True) if title_el else ""
            address = addr_el.get_text(strip=True) if addr_el else f"台北市{district_name}"
            community = comm_el.get_text(strip=True) if comm_el else ""
            raw_type = type_el.get_text(strip=True) if type_el else ""
            btype = normalize_building_type(raw_type)

            price_wan = parse_number(price_el.get_text(strip=True) if price_el else "")
            origin_wan = parse_number(origin_el.get_text(strip=True) if origin_el else "")
            car_price_wan = parse_number(car_el.get_text(strip=True) if car_el else "")
            total_ping = parse_number(reg_el.get_text(strip=True) if reg_el else "")
            main_ping = parse_number(main_el.get_text(strip=True) if main_el else "")

            info_spans = [sp.get_text(strip=True) for sp in info_el.find_all("span")] if info_el else []
            age_years = None
            floor_text = ""
            layout_text = ""
            parking_text = ""
            for sp in info_spans:
                if re.match(r"^\d+(?:\.\d+)?年$", sp):
                    age_years = parse_number(sp)
                elif "樓" in sp and ("/" in sp or "~" in sp or "B" in sp):
                    floor_text = sp
                elif "房" in sp:
                    # 簡化「3房(室)2廳2衛」->「3房2廳2衛」
                    layout_text = re.sub(r"\(室\)", "", sp).split("(")[0].strip()
                elif "車位" in sp:
                    parking_text = sp

            rooms = parse_rooms(layout_text)
            tags = [
                t.get_text(strip=True)
                for t in li.select("li.tag-item")
                if t.get_text(strip=True) and t.get_text(strip=True) not in ("永慶房屋", "永慶不動產", "有巢氏房屋", "台慶不動產")
            ][:5]

            unit_price_wan = None
            if price_wan and total_ping and total_ping > 0:
                unit_price_wan = round(price_wan / total_ping, 1)

            items_by_id[uid] = {
                "id": uid,
                "source": "永慶房仲網",
                "sourceKey": "yungching",
                "district": district_name,
                "title": title,
                "address": address,
                "community": community,
                "buildingType": btype,
                "rawType": raw_type,
                "priceWan": round(price_wan, 1) if price_wan else None,
                "siteOriginPriceWan": round(origin_wan, 1) if origin_wan else None,
                "carPriceWan": round(car_price_wan, 1) if car_price_wan else None,
                "totalPing": round(total_ping, 2) if total_ping else None,
                "mainPing": round(main_ping, 2) if main_ping else None,
                "unitPriceWan": unit_price_wan,
                "ageYears": round(age_years, 1) if age_years is not None else None,
                "floor": floor_text,
                "layout": layout_text,
                "rooms": rooms,
                "parking": parking_text,
                "tags": tags,
                "url": full_url,
                "image": img_el.get("src", "") if img_el else "",
            }
            page_new += 1

        if page_new == 0:
            break
        if pg < pages:
            time.sleep(delay)

    return list(items_by_id.values())


def scrape_sinyi_district(district_name, zip_code, pages, delay, ctx, max_price_wan=None):
    items_by_id = {}
    price_seg = f"0-{int(max_price_wan)}-price/" if max_price_wan else ""

    for pg in range(1, pages + 1):
        url = f"https://www.sinyi.com.tw/buy/list/Taipei-city/{zip_code}-zip/{price_seg}2-up-room/building-huaxia-type/new-desc/{pg}"
        html = fetch_html(url, ctx)
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.select("a[href*='/buy/house/']")
        if not cards:
            break

        page_new = 0
        for a in cards:
            href = a.get("href", "").strip()
            m_id = re.search(r"/buy/house/([A-Za-z0-9]+)", href)
            if not m_id:
                continue
            raw_id = m_id.group(1)
            uid = f"sy_{raw_id}"
            if uid in items_by_id:
                continue

            full_url = f"https://www.sinyi.com.tw/buy/house/{raw_id}"
            price_el = a.select_one("[class*='price-num']")
            origin_el = a.select_one("[class*='origin-price'], [class*='original-price'], [class*='del-price']")
            title_el = a.select_one("[class*='buyHouseCard__title']")
            addr_el = a.select_one("[class*='buyHouseCard__address']")
            comm_el = a.select_one("[class*='community-link']")
            type_el = a.select_one("[class*='type-badge']")
            ping_el = a.select_one("[class*='houseSpecCard__ping']")
            age_el = a.select_one("[class*='houseSpecCard__age']")
            bottom_el = a.select_one("[class*='houseSpecCard__bottom']")
            img_el = a.select_one("img[src*='res.sinyi.com.tw/buy/']")

            price_wan = parse_number(price_el.get_text(strip=True) if price_el else "")
            origin_wan = parse_number(origin_el.get_text(strip=True) if origin_el else "")
            title = title_el.get_text(strip=True) if title_el else ""
            address = addr_el.get_text(strip=True) if addr_el else f"台北市{district_name}"
            community = comm_el.get_text(strip=True) if comm_el else ""
            raw_type = type_el.get_text(strip=True) if type_el else ""
            btype = normalize_building_type(raw_type)

            total_ping = parse_number(ping_el.get_text(strip=True) if ping_el else "")
            age_years = parse_number(age_el.get_text(strip=True) if age_el else "")

            bottom_text = bottom_el.get_text(" ", strip=True) if bottom_el else ""
            layout_m = re.search(r"\d+房(?:\d+廳)?(?:\d+衛)?", bottom_text)
            layout_text = layout_m.group(0) if layout_m else bottom_text
            rooms = parse_rooms(layout_text)

            floor_m = re.search(r"(?:B?\d+(?:~B?\d+)?/\d+樓|\d+樓)", bottom_text)
            floor_text = floor_m.group(0) if floor_m else ""

            # 檢查信義降價百分比標示（例如 11 %）
            card_text = a.get_text(" | ", strip=True)
            pct_m = re.search(r"萬\s*\|\s*(\d+(?:\.\d+)?)\s*\|\s*%", card_text)
            if pct_m and price_wan and not origin_wan:
                drop_pct = float(pct_m.group(1))
                if 0 < drop_pct < 60:
                    origin_wan = round(price_wan / (1.0 - drop_pct / 100.0), 0)

            tags = []
            if "店長推薦" in card_text:
                tags.append("店長推薦")
            if "車位" in card_text or "車位" in title:
                tags.append("含車位")

            unit_price_wan = None
            if price_wan and total_ping and total_ping > 0:
                unit_price_wan = round(price_wan / total_ping, 1)

            items_by_id[uid] = {
                "id": uid,
                "source": "信義房屋",
                "sourceKey": "sinyi",
                "district": district_name,
                "title": title,
                "address": address,
                "community": community,
                "buildingType": btype,
                "rawType": raw_type,
                "priceWan": round(price_wan, 1) if price_wan else None,
                "siteOriginPriceWan": round(origin_wan, 1) if origin_wan else None,
                "carPriceWan": None,
                "totalPing": round(total_ping, 2) if total_ping else None,
                "mainPing": None,
                "unitPriceWan": unit_price_wan,
                "ageYears": round(age_years, 1) if age_years is not None else None,
                "floor": floor_text,
                "layout": layout_text,
                "rooms": rooms,
                "parking": "有車位" if "車位" in title else "",
                "tags": tags,
                "url": full_url,
                "image": img_el.get("src", "") if img_el else "",
            }
            page_new += 1

        if page_new == 0:
            break
        if pg < pages:
            time.sleep(delay)

    return list(items_by_id.values())


def post_json(url, payload, referer, ctx, retries=2):
    last_err = None
    data = json.dumps(payload).encode("utf-8")
    hdrs = dict(HEADERS)
    hdrs["Content-Type"] = "application/json"
    hdrs["Accept"] = "application/json, */*;q=0.8"
    hdrs["Referer"] = referer
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
            with urllib.request.urlopen(req, timeout=22, context=ctx) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise last_err


def scrape_hbhousing_district(district_name, zip_code, pages, delay, ctx, max_price_wan=None):
    """抓取住商不動產（含大家房屋聯賣）台北市指定行政區：電梯大樓(3) + 華廈(1)、2 房以上。"""
    items_by_id = {}
    api_url = "https://www.hbhousing.com.tw/proxy/api/HB/BuyHouseRelated/GetHouseDataCount"
    page_rows = 25

    for pg in range(1, pages + 1):
        body = {
            "page": pg,
            "pageRows": page_rows,
            "cityNo": "3",  # 台北市
            "zipCode": [str(zip_code)],
            "style": ["1", "3"],  # 1=華廈, 3=大樓
            "roomStart": 2,
        }
        if max_price_wan:
            body["priceFinish"] = int(max_price_wan)

        res = post_json(api_url, body, "https://www.hbhousing.com.tw/", ctx)
        rows = (res.get("data") or {}).get("buyHouseListDatas") or []
        if not rows:
            break

        page_new = 0
        for r in rows:
            sn = str(r.get("sn") or "").strip()
            if not sn:
                continue
            uid = f"hb_{sn}"
            if uid in items_by_id:
                continue

            raw_type = str(r.get("style") or "").strip()
            obj_type = str(r.get("type") or "").strip()
            if any(bad in obj_type for bad in EXCLUDED_TYPE_KEYWORDS):
                continue
            btype = normalize_building_type(raw_type)

            price_wan = parse_number(r.get("price") or r.get("salePrice"))
            origin_wan = parse_number(r.get("originalPrice"))
            total_ping = parse_number(r.get("area"))
            main_a = parse_number(r.get("mainArea")) or 0.0
            aff_a = parse_number(r.get("affiliatedArea")) or 0.0
            main_ping = round(main_a + aff_a, 2) if main_a > 0 else None

            age_years = parse_number(r.get("age"))
            rooms = r.get("room")
            rooms = int(rooms) if isinstance(rooms, (int, float)) and rooms > 0 else parse_rooms(r.get("special"))

            layout_text = str(r.get("special") or "").strip()
            layout_text = re.sub(r"\(室\)", "", layout_text)
            if not layout_text and rooms:
                hall = r.get("hall") or 0
                bath = r.get("bath") or 0
                layout_text = f"{rooms}房{hall}廳{bath}衛"

            fl = str(r.get("floor") or "").strip()
            flt = str(r.get("floorTotal") or "").strip()
            floor_text = f"{fl}/{flt}樓" if (fl and flt) else (f"{fl}樓" if fl else "")

            doorplate = str(r.get("doorplate") or "").strip()
            address = doorplate if doorplate.startswith(("台北", "臺北")) else f"台北市{doorplate or district_name}"

            parking_raw = str(r.get("parking") or "").strip()
            if parking_raw in ("無", "無車位", "None"):
                parking_raw = ""

            lat = r.get("lat")
            lng = r.get("lon")
            if lat is not None and lng is not None:
                try:
                    lat, lng = float(lat), float(lng)
                    if not (24.90 <= lat <= 25.25 and 121.40 <= lng <= 121.70):
                        lat, lng = None, None
                except (ValueError, TypeError):
                    lat, lng = None, None

            tags = []
            if r.get("mrt"):
                tags.append(str(r["mrt"]).replace("捷運-", "近捷運") + "站")
            if r.get("rooftopAddition"):
                tags.append("含頂加")

            unit_price_wan = round(price_wan / total_ping, 1) if (price_wan and total_ping and total_ping > 0) else None

            items_by_id[uid] = {
                "id": uid,
                "source": "住商不動產",
                "sourceKey": "hbhousing",
                "district": district_name,
                "title": str(r.get("objName") or "").strip(),
                "address": address,
                "community": str(r.get("community") or "").strip(),
                "buildingType": btype,
                "rawType": raw_type,
                "priceWan": round(price_wan, 1) if price_wan else None,
                "siteOriginPriceWan": round(origin_wan, 1) if origin_wan else None,
                "carPriceWan": None,
                "carPing": None,
                "totalPing": round(total_ping, 2) if total_ping else None,
                "mainPing": main_ping,
                "unitPriceWan": unit_price_wan,
                "ageYears": round(age_years, 1) if age_years is not None else None,
                "floor": floor_text,
                "layout": layout_text,
                "rooms": rooms,
                "parking": parking_raw,
                "tags": tags[:5],
                "url": f"https://www.hbhousing.com.tw/detail?sn={sn}",
                "image": str(r.get("photo1") or ""),
                "lat": lat,
                "lng": lng,
            }
            page_new += 1

        if page_new == 0 or len(rows) < page_rows:
            break
        if pg < pages:
            time.sleep(delay)

    return list(items_by_id.values())


def scrape_cthouse_district(district_name, pages, delay, ctx, max_price_wan=None):
    """抓取中信房屋台北市指定行政區：電梯大樓 + 華廈、2 房以上（API 自帶精確座標、車位價與車位坪數）。"""
    items_by_id = {}
    api_url = "https://buy.cthouse.com.tw/api/house_list.ashx"
    price_seg = f"0-{int(max_price_wan)}-price/" if max_price_wan else ""
    arg = f"台北市-city/{district_name}-town/{price_seg}2-up-room/電梯大樓-華廈-type/"

    for pg in range(1, pages + 1):
        res = post_json(api_url, {"arg": arg, "page": pg}, "https://buy.cthouse.com.tw/", ctx)
        houses = res.get("houses") or []
        if not houses:
            break

        page_new = 0
        for h in houses:
            hid = h.get("id")
            if not hid:
                continue
            uid = f"ct_{hid}"
            if uid in items_by_id:
                continue

            # 排除非住宅用途（house_type_usage: 1=住宅）
            usage = h.get("house_type_usage")
            if usage is not None and str(usage) not in ("1", ""):
                continue

            # house_type_class: 1=電梯大樓, 2=華廈；若總樓層 >= 11 亦視為電梯大樓
            htc = h.get("house_type_class")
            total_floors = parse_number(h.get("storey_above_ground"))
            if htc == 1 or (total_floors and total_floors >= 11):
                btype = "電梯大樓"
                raw_type = "電梯大樓"
            elif htc == 2 or (total_floors and total_floors <= 10):
                btype = "電梯華廈"
                raw_type = "華廈"
            else:
                btype = "電梯大樓"
                raw_type = "電梯大樓"

            price_wan = parse_number(h.get("sell_price"))
            origin_wan = parse_number(h.get("origin_trust_fee"))
            total_ping = parse_number(h.get("house_area") or h.get("size_val"))
            main_ping = parse_number(h.get("area_size"))
            if not main_ping:
                mb = parse_number(h.get("main_build")) or 0.0
                pa = parse_number(h.get("porch_area")) or 0.0
                main_ping = round(mb + pa, 2) if mb > 0 else None

            age_years = parse_number(h.get("age") if h.get("age") is not None else h.get("age_val"))
            rooms = h.get("room")
            rooms = int(rooms) if isinstance(rooms, (int, float)) and rooms > 0 else parse_rooms(h.get("r_type"))
            layout_text = str(h.get("r_type") or h.get("type_val") or "").strip()
            floor_text = str(h.get("floor_val") or "").strip().replace("共", "")

            # 解析中信車位類型、車位價、車位坪數（mortgage 欄位為車位坪數）
            parking_parts = []
            car_price_wan = parse_number(h.get("parking_lot_price"))
            car_ping = parse_number(h.get("mortgage"))
            pmulti = h.get("parking_lot_multi")
            if isinstance(pmulti, list) and pmulti:
                for p in pmulti:
                    if not isinstance(p, dict):
                        continue
                    ex = str(p.get("parking_lot_exit") or "").strip()
                    tp = str(p.get("parking_lot_type") or "").strip()
                    combo = f"{ex}{tp}".strip()
                    if combo and combo not in parking_parts:
                        parking_parts.append(combo)
                    if not car_price_wan and p.get("parking_lot_price"):
                        car_price_wan = parse_number(p.get("parking_lot_price"))
                    if not car_ping and p.get("mortgage"):
                        car_ping = parse_number(p.get("mortgage"))
            parking_text = "、".join(parking_parts)
            if car_ping is not None and (car_ping <= 0 or car_ping >= 40):
                car_ping = None
            if car_price_wan is not None and (car_price_wan <= 0 or car_price_wan >= 1500):
                car_price_wan = None

            # 從 object_tag 取得社區名稱與特色標籤
            community = ""
            tags = []
            otags = h.get("object_tag")
            if isinstance(otags, list):
                for t in otags:
                    if isinstance(t, list) and len(t) >= 2:
                        t_kind, t_label = str(t[0]), str(t[1]).strip()
                        if t_kind == "1" and not community:
                            community = t_label
                        elif t_kind == "2" and len(tags) < 3:
                            tags.append(t_label.replace("捷運-", "近捷運") + "站")
            if h.get("direction"):
                tags.append(str(h["direction"]).strip())

            lat = h.get("latitude")
            lng = h.get("longitude")
            if lat is not None and lng is not None:
                try:
                    lat, lng = float(lat), float(lng)
                    if not (24.90 <= lat <= 25.25 and 121.40 <= lng <= 121.70):
                        lat, lng = None, None
                except (ValueError, TypeError):
                    lat, lng = None, None

            rel_url = str(h.get("url") or f"/house/{hid}.html")
            full_url = rel_url if rel_url.startswith("http") else f"https://buy.cthouse.com.tw{rel_url}"
            img = str(h.get("hp_photo1s") or "")
            if not img and isinstance(h.get("s_imgs"), list) and h["s_imgs"]:
                img = str(h["s_imgs"][0])

            addr = str(h.get("address") or f"台北市{district_name}").replace("臺北市", "台北市")
            unit_price_wan = round(price_wan / total_ping, 1) if (price_wan and total_ping and total_ping > 0) else None

            items_by_id[uid] = {
                "id": uid,
                "source": "中信房屋",
                "sourceKey": "cthouse",
                "district": district_name,
                "title": str(h.get("case_name") or "").strip(),
                "address": addr,
                "community": community,
                "buildingType": btype,
                "rawType": raw_type,
                "priceWan": round(price_wan, 1) if price_wan else None,
                "siteOriginPriceWan": round(origin_wan, 1) if origin_wan else None,
                "carPriceWan": round(car_price_wan, 1) if car_price_wan else None,
                "carPing": round(car_ping, 2) if car_ping else None,
                "totalPing": round(total_ping, 2) if total_ping else None,
                "mainPing": round(main_ping, 2) if main_ping else None,
                "unitPriceWan": unit_price_wan,
                "ageYears": round(age_years, 1) if age_years is not None else None,
                "floor": floor_text,
                "layout": layout_text,
                "rooms": rooms,
                "parking": parking_text,
                "tags": tags[:5],
                "url": full_url,
                "image": img,
                "lat": lat,
                "lng": lng,
            }
            page_new += 1

        total_pages = int(res.get("totalpage") or 1)
        if page_new == 0 or pg >= total_pages:
            break
        if pg < pages:
            time.sleep(delay)

    return list(items_by_id.values())


def load_json_safe(path, fallback):
    if not os.path.exists(path):
        return fallback
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return fallback


def _norm_floor_pair(floor_text):
    s = str(floor_text or "").replace("共", "").replace("樓", "").strip()
    m = re.match(r"^(B?\d+(?:~B?\d+)?)/(\d+)$", s)
    return (m.group(1), m.group(2)) if m else (None, None)


def _norm_road_name(addr):
    s = str(addr or "").replace("臺北市", "台北市")
    s = re.sub(r"^台北市.{2,3}區", "", s)
    tr = str.maketrans("123456789", "一二三四五六七八九")
    s = re.sub(r"(\d)段", lambda m: m.group(1).translate(tr) + "段", s)
    return s.strip()


def _are_same_unit(a, b):
    if a.get("district") != b.get("district"):
        return False
    pa, pb = a.get("totalPing"), b.get("totalPing")
    if not pa or not pb or abs(pa - pb) > 0.25:
        return False
    ra, rb = a.get("rooms"), b.get("rooms")
    if ra and rb and ra != rb:
        return False
    aa, ab = a.get("ageYears"), b.get("ageYears")
    if aa is not None and ab is not None and abs(aa - ab) > 1.2:
        return False
    fa1, ft1 = _norm_floor_pair(a.get("floor"))
    fa2, ft2 = _norm_floor_pair(b.get("floor"))
    if fa1 and fa2 and fa1 != fa2:
        return False
    if ft1 and ft2 and ft1 != ft2:
        return False
    ma, mb = a.get("mainPing"), b.get("mainPing")
    if ma is not None and mb is not None and abs(ma - mb) > 1.0:
        return False
    pra, prb = a.get("priceWan"), b.get("priceWan")
    if pra and prb and abs(pra - prb) / max(pra, prb) > 0.18:
        return False
    road_a, road_b = _norm_road_name(a.get("address")), _norm_road_name(b.get("address"))
    road_match = bool(road_a and road_b and (road_a == road_b or road_a in road_b or road_b in road_a))
    if not road_match:
        main_close = (ma is not None and mb is not None and abs(ma - mb) <= 0.3)
        if not (abs(pa - pb) <= 0.08 and main_close):
            return False
    return True


def assign_duplicate_groups(listings):
    """
    以 Union-Find 找出跨平台/同平台疑似相同物件（同區、同路段、同建坪/主+陽、同樓層、同房數、同屋齡），
    寫入 dupGroupId / dupGroupSize / dupBrokerCount / dupMinPriceWan / dupMaxPriceWan / dupPriceSpreadWan。
    """
    n = len(listings)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    by_dist = defaultdict(list)
    for idx, it in enumerate(listings):
        by_dist[it.get("district", "")].append(idx)

    for idxs in by_dist.values():
        k = len(idxs)
        for i in range(k):
            ii = idxs[i]
            a = listings[ii]
            for j in range(i + 1, k):
                jj = idxs[j]
                if _are_same_unit(a, listings[jj]):
                    union(ii, jj)

    clusters = defaultdict(list)
    for idx in range(n):
        clusters[find(idx)].append(idx)

    multi_group_count = 0
    spread_group_count = 0

    for idxs in clusters.values():
        members = [listings[i] for i in idxs]
        if len(members) >= 2:
            multi_group_count += 1
            stable_gid = "g_" + min(str(m["id"]) for m in members)
            prices = [m["priceWan"] for m in members if m.get("priceWan")]
            min_p = min(prices) if prices else None
            max_p = max(prices) if prices else None
            spread = round(max_p - min_p, 1) if (min_p is not None and max_p is not None) else 0.0
            if spread > 0:
                spread_group_count += 1
            broker_cnt = len({m.get("sourceKey") for m in members if m.get("sourceKey")})
            for m in members:
                m["dupGroupId"] = stable_gid
                m["dupGroupSize"] = len(members)
                m["dupBrokerCount"] = broker_cnt
                m["dupMinPriceWan"] = min_p
                m["dupMaxPriceWan"] = max_p
                m["dupPriceSpreadWan"] = spread
        else:
            m = members[0]
            m["dupGroupId"] = None
            m["dupGroupSize"] = 1
            m["dupBrokerCount"] = 1
            m["dupMinPriceWan"] = m.get("priceWan")
            m["dupMaxPriceWan"] = m.get("priceWan")
            m["dupPriceSpreadWan"] = 0.0

    unique_count = len(clusters)
    print(f"  [DEDUP] Unique properties={unique_count} / {n} raw listings | multi_groups={multi_group_count}, with_price_spread={spread_group_count}")
    return unique_count, multi_group_count, spread_group_count


def fetch_all_listings(config_path, moi_path, history_path, output_path):
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)["listings"]

    targets = cfg["target_districts"]
    min_rooms = int(cfg.get("min_rooms", 2))
    max_price_wan = cfg.get("max_price_wan")
    max_age_years = cfg.get("max_age_years")
    pages_cfg = cfg.get("pages_per_district", {})
    delay = float(cfg.get("request_delay_sec", 0.6))
    new_badge_days = int(cfg.get("new_badge_days", 3))

    moi_data = load_json_safe(moi_path, {})
    prev_listings_payload = load_json_safe(output_path, {"listings": []})
    prev_by_source = {"yungching": [], "sinyi": [], "hbhousing": [], "cthouse": []}
    for old_item in prev_listings_payload.get("listings", []):
        sk = old_item.get("sourceKey")
        if sk in prev_by_source:
            prev_by_source[sk].append(old_item)

    history = load_json_safe(history_path, {})
    now = datetime.now(TAIPEI_TZ)
    today_str = now.strftime("%Y-%m-%d")
    now_iso = now.isoformat(timespec="seconds")

    ctx = ssl.create_default_context()
    source_status = {}
    collected = []

    # 1. 永慶房仲網
    yc_items = []
    yc_errors = []
    yc_pages = int(pages_cfg.get("yungching", 3))
    for d in targets:
        dname = d["name"]
        try:
            raw_list = scrape_yungching_district(dname, yc_pages, delay, ctx, max_price_wan=max_price_wan)
            valid = [x for x in raw_list if is_valid_residential_listing(x, min_rooms, max_price_wan, max_age_years)]
            yc_items.extend(valid)
            print(f"  [永慶] {dname}: {len(valid)}/{len(raw_list)} items kept")
        except Exception as e:
            yc_errors.append(f"{dname}: {e}")
            print(f"  [永慶 ERR] {dname}: {e}")
        time.sleep(delay)

    if yc_items:
        collected.extend(yc_items)
        source_status["yungching"] = {
            "name": "永慶房仲網",
            "status": "ok" if not yc_errors else "partial",
            "count": len(yc_items),
            "errors": yc_errors,
            "updatedAt": now_iso,
        }
    else:
        collected.extend(prev_by_source["yungching"])
        source_status["yungching"] = {
            "name": "永慶房仲網",
            "status": "stale" if prev_by_source["yungching"] else "error",
            "count": len(prev_by_source["yungching"]),
            "errors": yc_errors or ["無回傳物件"],
            "updatedAt": prev_listings_payload.get("sourceStatus", {}).get("yungching", {}).get("updatedAt", ""),
        }

    # 2. 信義房屋
    sy_items = []
    sy_errors = []
    sy_pages = int(pages_cfg.get("sinyi", 4))
    for d in targets:
        dname = d["name"]
        zcode = d["zip"]
        try:
            raw_list = scrape_sinyi_district(dname, zcode, sy_pages, delay, ctx, max_price_wan=max_price_wan)
            valid = [x for x in raw_list if is_valid_residential_listing(x, min_rooms, max_price_wan, max_age_years)]
            sy_items.extend(valid)
            print(f"  [信義] {dname}: {len(valid)}/{len(raw_list)} items kept")
        except Exception as e:
            sy_errors.append(f"{dname}: {e}")
            print(f"  [信義 ERR] {dname}: {e}")
        time.sleep(delay)

    if sy_items:
        collected.extend(sy_items)
        source_status["sinyi"] = {
            "name": "信義房屋",
            "status": "ok" if not sy_errors else "partial",
            "count": len(sy_items),
            "errors": sy_errors,
            "updatedAt": now_iso,
        }
    else:
        collected.extend(prev_by_source["sinyi"])
        source_status["sinyi"] = {
            "name": "信義房屋",
            "status": "stale" if prev_by_source["sinyi"] else "error",
            "count": len(prev_by_source["sinyi"]),
            "errors": sy_errors or ["無回傳物件"],
            "updatedAt": prev_listings_payload.get("sourceStatus", {}).get("sinyi", {}).get("updatedAt", ""),
        }

    # 3. 住商不動產（含大家房屋聯賣）
    hb_items = []
    hb_errors = []
    hb_pages = int(pages_cfg.get("hbhousing", 3))
    for d in targets:
        dname = d["name"]
        zcode = d["zip"]
        try:
            raw_list = scrape_hbhousing_district(dname, zcode, hb_pages, delay, ctx, max_price_wan=max_price_wan)
            valid = [x for x in raw_list if is_valid_residential_listing(x, min_rooms, max_price_wan, max_age_years)]
            hb_items.extend(valid)
            print(f"  [住商] {dname}: {len(valid)}/{len(raw_list)} items kept")
        except Exception as e:
            hb_errors.append(f"{dname}: {e}")
            print(f"  [住商 ERR] {dname}: {e}")
        time.sleep(delay)

    if hb_items:
        collected.extend(hb_items)
        source_status["hbhousing"] = {
            "name": "住商不動產",
            "status": "ok" if not hb_errors else "partial",
            "count": len(hb_items),
            "errors": hb_errors,
            "updatedAt": now_iso,
        }
    else:
        collected.extend(prev_by_source["hbhousing"])
        source_status["hbhousing"] = {
            "name": "住商不動產",
            "status": "stale" if prev_by_source["hbhousing"] else "error",
            "count": len(prev_by_source["hbhousing"]),
            "errors": hb_errors or ["無回傳物件"],
            "updatedAt": prev_listings_payload.get("sourceStatus", {}).get("hbhousing", {}).get("updatedAt", ""),
        }

    # 4. 中信房屋
    ct_items = []
    ct_errors = []
    ct_pages = int(pages_cfg.get("cthouse", 3))
    for d in targets:
        dname = d["name"]
        try:
            raw_list = scrape_cthouse_district(dname, ct_pages, delay, ctx, max_price_wan=max_price_wan)
            valid = [x for x in raw_list if is_valid_residential_listing(x, min_rooms, max_price_wan, max_age_years)]
            ct_items.extend(valid)
            print(f"  [中信] {dname}: {len(valid)}/{len(raw_list)} items kept")
        except Exception as e:
            ct_errors.append(f"{dname}: {e}")
            print(f"  [中信 ERR] {dname}: {e}")
        time.sleep(delay)

    if ct_items:
        collected.extend(ct_items)
        source_status["cthouse"] = {
            "name": "中信房屋",
            "status": "ok" if not ct_errors else "partial",
            "count": len(ct_items),
            "errors": ct_errors,
            "updatedAt": now_iso,
        }
    else:
        collected.extend(prev_by_source["cthouse"])
        source_status["cthouse"] = {
            "name": "中信房屋",
            "status": "stale" if prev_by_source["cthouse"] else "error",
            "count": len(prev_by_source["cthouse"]),
            "errors": ct_errors or ["無回傳物件"],
            "updatedAt": prev_listings_payload.get("sourceStatus", {}).get("cthouse", {}).get("updatedAt", ""),
        }

    # 5. 整合歷史快照（NEW / 降價追蹤）與實價登錄均價溢折價對比
    moi_elev_summary = moi_data.get("summary", {}).get("elevator_used", {})
    moi_all_summary = moi_data.get("summary", {}).get("all_used", {})
    is_initial_run = len(history) == 0
    prev_districts = {x.get("district") for x in prev_listings_payload.get("listings", []) if x.get("district")}
    prev_sources = {x.get("sourceKey") for x in prev_listings_payload.get("listings", []) if x.get("sourceKey")}

    enriched = []
    seen_uids = set()
    for item in collected:
        uid = item["id"]
        if uid in seen_uids:
            continue
        seen_uids.add(uid)

        price = item.get("priceWan")
        dname = item["district"]
        skey = item.get("sourceKey")
        is_new_baseline = (not is_initial_run) and ((dname not in prev_districts) or (skey not in prev_sources))
        hist = history.get(uid)

        if not hist:
            hist = {
                "firstSeen": today_str,
                "lastSeen": today_str,
                "initialPriceWan": price,
                "lastPriceWan": price,
                "baselineOnly": is_initial_run or is_new_baseline,
                "priceEvents": [{"date": today_str, "priceWan": price}],
            }
            history[uid] = hist
        else:
            hist["lastSeen"] = today_str
            if price and hist.get("lastPriceWan") and abs(price - hist["lastPriceWan"]) >= 1:
                hist.setdefault("priceEvents", []).append({"date": today_str, "priceWan": price})
                hist["lastPriceWan"] = price

        # 初次建檔或新加入行政區的首批物件不標為 NEW，之後每日新增的才標為 NEW
        first_seen_dt = datetime.strptime(hist["firstSeen"], "%Y-%m-%d").replace(tzinfo=TAIPEI_TZ)
        days_since_first = (now - first_seen_dt).days
        is_new = (not hist.get("baselineOnly", False)) and (not is_initial_run) and (days_since_first <= new_badge_days)

        # 計算降價（優先採跨日追蹤降幅，其次採房仲原站標示之原價降幅）
        tracked_drop = 0.0
        if price and hist.get("initialPriceWan") and hist["initialPriceWan"] > price:
            tracked_drop = round(hist["initialPriceWan"] - price, 1)

        site_drop = 0.0
        if price and item.get("siteOriginPriceWan") and item["siteOriginPriceWan"] > price:
            site_drop = round(item["siteOriginPriceWan"] - price, 1)

        price_drop_wan = max(tracked_drop, site_drop)
        price_drop_source = "tracked" if tracked_drop > 0 else ("site" if site_drop > 0 else "")

        # 實價登錄同區「中古電梯大樓/華廈」近 3 個月均價比較
        dname = item["district"]
        bench_obj = moi_elev_summary.get(dname) or moi_all_summary.get(dname) or {}
        bench_avg = bench_obj.get("recent3mAvg")
        bench_median = bench_obj.get("recent3mMedian")

        diff_pct = None
        if item.get("unitPriceWan") and bench_avg and bench_avg > 0:
            diff_pct = round((item["unitPriceWan"] - bench_avg) / bench_avg * 100, 1)

        item_out = dict(item)
        item_out.update({
            "firstSeen": hist["firstSeen"],
            "isNew": is_new,
            "priceDropWan": price_drop_wan if price_drop_wan > 0 else 0,
            "priceDropSource": price_drop_source,
            "priceHistory": hist.get("priceEvents", []),
            "districtMoiAvg": bench_avg,
            "districtMoiMedian": bench_median,
            "vsMoiPct": diff_pct,
        })
        enriched.append(item_out)

    # 3.5 補上詳情（車位價/坪數/類型 + 扣除車位單價）與最近捷運站距離
    data_dir = os.path.dirname(output_path)
    enrich_listings_with_details_and_mrt(
        enriched,
        os.path.join(data_dir, "mrt_cache.json"),
        os.path.join(data_dir, "geo_cache.json"),
    )

    # 3.6 依據扣除車位後的純建物單價，重新計算與同區電梯實登均價的溢折價 %
    for item_out in enriched:
        bench_avg = item_out.get("districtMoiAvg")
        if item_out.get("unitPriceWan") and bench_avg and bench_avg > 0:
            item_out["vsMoiPct"] = round((item_out["unitPriceWan"] - bench_avg) / bench_avg * 100, 1)
        else:
            item_out["vsMoiPct"] = None

    # 3.7 相同物件跨平台分群與價差計算（供網頁折疊與比價）
    unique_count, multi_group_count, spread_group_count = assign_duplicate_groups(enriched)

    # 依「新上架 > 有降價 > 相對實登折價幅度 > 總價由低到高」排序
    enriched.sort(key=lambda x: (
        0 if x.get("isNew") else 1,
        0 if (x.get("priceDropWan") or 0) > 0 else 1,
        x["vsMoiPct"] if x.get("vsMoiPct") is not None else 999,
        x["priceWan"] if x.get("priceWan") is not None else 999999,
    ))

    # 清理超過 60 天未再出現的歷史紀錄，避免 price_history.json 無限膨脹
    cutoff = (now - timedelta(days=60)).strftime("%Y-%m-%d")
    history = {k: v for k, v in history.items() if v.get("lastSeen", today_str) >= cutoff}

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(history_path, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)

    payload = {
        "updatedAt": now_iso,
        "filters": {
            "districts": [d["name"] for d in targets],
            "buildingTypes": ["電梯大樓", "電梯華廈"],
            "minRooms": min_rooms,
            "maxPriceWan": max_price_wan,
            "maxAgeYears": max_age_years,
        },
        "totalCount": len(enriched),
        "uniquePropertyCount": unique_count,
        "multiGroupCount": multi_group_count,
        "priceSpreadGroupCount": spread_group_count,
        "newCount": sum(1 for x in enriched if x.get("isNew")),
        "priceDropCount": sum(1 for x in enriched if (x.get("priceDropWan") or 0) > 0),
        "sourceStatus": source_status,
        "listings": enriched,
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"[LISTINGS] Saved {output_path}: {len(enriched)} total ({payload['newCount']} NEW, {payload['priceDropCount']} price drops).")
    return payload


if __name__ == "__main__":
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    fetch_all_listings(
        os.path.join(base, "config.json"),
        os.path.join(base, "data", "price_trends.json"),
        os.path.join(base, "data", "price_history.json"),
        os.path.join(base, "data", "listings.json"),
    )
