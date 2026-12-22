#!/usr/bin/env python3
"""
台北市房價趨勢 + 釋出物件 統一更新腳本
用法：
  python3 scripts/update_data.py             # 更新全部（實價登錄 + 釋出物件）
  python3 scripts/update_data.py --moi-only  # 僅更新實價登錄趨勢
  python3 scripts/update_data.py --list-only # 僅更新釋出物件
"""

import argparse
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

from fetch_moi_prices import fetch_moi_trends
from fetch_listings import fetch_all_listings


def main():
    parser = argparse.ArgumentParser(description="Update Taipei housing trends and listings data.")
    parser.add_argument("--moi-only", action="store_true", help="Only update MOI real-price trends.")
    parser.add_argument("--list-only", action="store_true", help="Only update active listings.")
    args = parser.parse_args()

    config_path = os.path.join(ROOT_DIR, "config.json")
    moi_path = os.path.join(ROOT_DIR, "data", "price_trends.json")
    history_path = os.path.join(ROOT_DIR, "data", "price_history.json")
    listings_path = os.path.join(ROOT_DIR, "data", "listings.json")

    if not args.list_only:
        print("=== Step 1: Updating MOI Real-Price Trends (Taipei 12 Districts) ===")
        fetch_moi_trends(config_path, moi_path)

    if not args.moi_only:
        print("\n=== Step 2: Updating Active Listings (Target Districts from config.json) ===")
        fetch_all_listings(config_path, moi_path, history_path, listings_path)

    print("\nAll updates completed successfully!")


if __name__ == "__main__":
    main()
