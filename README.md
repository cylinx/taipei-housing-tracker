# 台北市中古屋房價趨勢 & 4 區釋出物件追蹤

支援 **iPhone + Mac** 瀏覽的靜態追蹤儀表板，透過 **GitHub Actions 每日自動更新**、**GitHub Pages 免費託管**：

1. **台北市 12 區中古屋成交價格趨勢圖**
   - 資料來源：內政部不動產交易實價登錄開放資料（`plvr.land.moi.gov.tw`）
   - 統計口徑：屋齡 ≥ 5 年中古住宅，自動排除車位價積、親友/特殊交易、預售與毛胚屋
   - 可切換 **「電梯大樓/華廈」vs「全中古住宅」** 與 **「平均單價」vs「中位數單價」**（萬/坪）
2. **中山區、中正區、松山區、文山區釋出物件追蹤**
   - 資料來源：**永慶房仲網** + **信義房屋**（自動排除純商辦、店面、廠辦、公寓）
   - 條件：電梯大樓、電梯華廈、2 房或以上
   - 內建 **新上架 NEW**、**降價追蹤**、**與同區電梯實登均價溢/折價比較**、**收藏 / 隱藏 / 看房筆記**

---

## 快速調整篩選條件（`config.json`）

可直接編輯 [config.json](./config.json)：
- `listings.max_price_wan`：抓取時總價上限（單位：萬，例如 `3000`；`null` 代表不限，改在網頁即時篩選）
- `listings.max_age_years`：抓取時屋齡上限（`null` 代表不限）
- `listings.pages_per_district`：每個行政區在永慶 / 信義抓取的頁數

---

## 本機手動更新與預覽

```bash
pip3 install -r requirements.txt
python3 scripts/update_data.py
python3 -m http.server 8080
```
接著用瀏覽器打開 `http://localhost:8080`。

---

## 部署到 GitHub Pages + 自動每日更新

1. 在 GitHub 建立新 Repo（例如 `taipei-housing-tracker`），並推送本資料夾：
   ```bash
   cd "/Users/CYLin/Library/Mobile Documents/com~apple~CloudDocs/Tools/taipei-housing-tracker"
   git init && git checkout -b main
   git add . && git commit -m "Initial commit: Taipei housing tracker"
   git remote add origin https://github.com/cylinx/taipei-housing-tracker.git
   git push -u origin main
   ```
2. 到 Repo 的 **Settings → Pages** → **Branch** 選 `main` / `/ (root)` → **Save**。
3. 到 Repo 的 **Settings → Actions → General → Workflow permissions** 確認已勾選 **Read and write permissions**（讓排程能自動 commit 更新 `data/*.json`）。
4. 之後每天台灣時間早上 08:30 會自動更新資料，也可隨時到 **Actions → Update Taipei Housing Data → Run workflow** 手動立即更新！
5. 在 iPhone Safari 打開 `https://cylinx.github.io/taipei-housing-tracker/` → **分享 → 加入主畫面** 即可像原生 App 一樣隨時看房。
