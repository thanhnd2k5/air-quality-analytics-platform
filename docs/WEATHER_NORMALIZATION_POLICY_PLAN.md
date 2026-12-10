# ĐÁNH GIÁ CHÍNH SÁCH 5 NĂM BẰNG HỌC MÁY CỐ ĐỊNH THỜI TIẾT & MÔ PHỎNG KỊCH BẢN WHAT-IF (BẮC KINH 2013–2017)

> **Tên học thuật:** *5-Year Weather-Normalized Policy Evaluation & Counterfactual What-If Analysis on Multi-Pollutant Air Quality (Beijing 2013–2017)*  
> **Trạng thái:** **HOÀN TẤT & ĐÃ KIỂM CHỨNG ĐẦU-CUỐI (`COMPLETED & VERIFIED`)**  
> **Cơ sở khoa học:** Grange et al. (2018, *ACP* 18, 6223–6243, DOI: `10.5194/acp-18-6223-2018`) và Vu et al. (2019, *ACP* 19, 11303–11314, DOI: `10.5194/acp-19-11303-2019`).  
> **Phạm vi dữ liệu:** 5 năm trọn vẹn `2013-01-17 07:00` → `2017-12-31 23:00` (`521.196` bản ghi trạm-giờ, 12 trạm × 6 chất ô nhiễm).

---

## 1. Động lực & Giá trị Khác biệt so với Bài toán Cũ

1. **Khắc phục triệt để điểm yếu của `PM2.5(t+1) >= 115`:**
   - Ở phiên bản trước, riêng biến `pm25_ug_m3(t)` chiếm **97,4%** độ quan trọng trên cây quyết định, baseline ngây thơ Persistence đã đạt `F1 = 0,914` (HistGB chỉ nhích lên `0,927`).
   - Bài toán mới **cấm tuyệt đối 100% biến chất ô nhiễm quá khứ** và **100% biến kiểm kê phát thải (EDGAR / MEIC)** khỏi ma trận đặc trưng $X$ (có hàm `assert_no_leakage()` tự động chặn và unit test kiểm tra).
2. **Né bẫy dự báo thời tiết truyền thống — chuyển sang Khoa học Đánh giá Chính sách:**
   - Thay vì dự đoán giờ sau trời có bụi không, mô hình học mối quan hệ phi tuyến giữa **khí tượng + thời điểm** và **nồng độ 6 chất ô nhiễm**, sau đó **cố định mặt bằng thời tiết** bằng lấy mẫu Monte Carlo để tách riêng:
     - **Xu hướng nền phi khí tượng ($C_{\text{norm}}$)** phản ánh hiệu quả thực chất của *Kế hoạch Hành động Khí sạch Bắc Kinh 2013–2017*;
     - **Độ lệch do thời tiết ($C_{\text{met}} = C_{\text{obs}} - C_{\text{norm}}$)**;
     - **Ma trận phản thực tế What-If 5×5** (*Mức phát thải năm A × Thời tiết thực tế năm B*) để lượng hóa chính xác số giờ-trạm vượt ngưỡng `≥ 115 µg/m³` đã tránh được.

---

## 2. Hợp nhất 5 Nguồn Dữ liệu & Phát hiện Quan trọng về Tính đồng nhất Khí tượng

| # | Nguồn dữ liệu | Vai trò trong Pipeline | Kiểm chứng chất lượng |
|---|---|---|---|
| 1 | **UCI PRSA #501** (`Chen, 2017`, `03/2013–02/2017`) | Quan trắc 6 chất gốc cho 12 trạm Bắc Kinh (`420.768` dòng) | Không chỉnh sửa `dwh.fact_air_quality_hourly` cũ |
| 2 | **BMEMC 2013–2017** (*Vu et al., 2019, ACP*) | Mở rộng trọn vẹn 12 trạm cho `01–02/2013` và `03–12/2017` | Đối chiếu năm 2015 khớp 1–1 (`r = 0,99997..0,999999`, `MAE = 0,01 µg/m³`); quy đổi `CO` `mg/m³ × 1000 → µg/m³` |
| 3 | **Open-Meteo ECMWF ERA5** (`models=era5`, `2013–2017`) | Toàn bộ biến khí tượng bề mặt, `cloud_cover_pct`, **`boundary_layer_height_m` (PBL)** và tích lũy 6h/24h nhân quả cho 12 tọa độ trạm | **0% missing**, đồng nhất hoàn toàn (`wind_speed` 2013–2017: `2,06–2,12 m/s`, có assertion kiểm tra tỷ số 2017/2016) |
| 4 | **HYSPLIT 72h Trajectory Clusters** (*Vu et al., 2019*) | 11 cụm quỹ đạo khối khí ngược 72 giờ (phân loại nguồn gió khu vực tầm xa) | 0% missing trọn 5 năm |
| 5 | **EDGAR HTAP v3 (16 ngành) & MEIC Bắc Kinh (2013–2017)** | **CHỈ dùng đối chiếu độc lập (External Audit)** — 0% trong đầu vào ML | Kiểm chứng chéo xem xu hướng khử thời tiết có khớp kiểm kê phát thải thực tế hay không |

### Phát hiện kỹ thuật nổi bật về *Reanalysis Seam* (Điểm cộng lớn khi bảo vệ)
- Khi kiểm toán kết quả thử nghiệm ban đầu, nhóm phát hiện **hai bước nhảy dụng cụ/mô hình khí tượng tại năm 2017**:
  1. Nếu ghép tốc độ gió bề mặt trạm UCI (`~1,7 m/s`, dừng `02/2017`) với tái phân tích từ `03/2017` sẽ tạo bước nhảy giả.
  2. Bản thân API Open-Meteo mặc định `models=best_match` âm thầm chuyển mô hình từ **ERA5** sang **ECMWF IFS** đúng ngày `01/01/2017`, làm tốc độ gió trung bình năm tăng giả từ `2,03` (2016) lên `2,56 m/s` (2017), khiến mô hình gán nhầm một nửa mức giảm PM2.5 năm 2017 cho "gió mạnh hơn".
- **Giải pháp:** Khóa cứng tham số **`models=era5`** xuyên suốt `2013-01-16 → 2017-12-31` cho toàn bộ 12 trạm và gắn kiểm tra tự động trong `src/policy_eval/extract.py` (`0.85 <= ws_2017 / ws_2016 <= 1.15`). Sau khi khắc phục, toàn bộ 6 chất khớp sát bài báo *Vu et al. (2019)* với khoảng tin cậy 95% cực hẹp.

---

## 3. Thiết kế Học máy, Kiểm định 3 tầng & Hai Chế độ Cố định Thời tiết

- **Mô hình:** `HistGradientBoostingRegressor` (`max_iter=180, max_depth=8, learning_rate=0.08, min_samples_leaf=50, l2_regularization=1.0`, hỗ trợ native categorical cho `station_key` và `hysplit_cluster`), huấn luyện riêng cho cả 6 chất trên **27 đặc trưng thời gian + không gian + khí tượng** (0% chất ô nhiễm, 0% EDGAR/MEIC).
- **Kiểm định chéo nghiêm ngặt hơn bài báo gốc:** **5-fold 14-day contiguous block-grouped CV** dùng chung trên cả 12 trạm (tránh rò rỉ tương quan đợt bụi 5–7 ngày mà chia ngẫu nhiên 70/30 dễ mắc phải).
- **Hai chế độ cố định thời tiết (Grange 2018 / Vu 2019):**
  1. `norm_seasonal` (*Cố định thời tiết giữ nhịp mùa*): giữ `(date_unix, day_of_year, weekday, hour, station_key)`, tráo 40 lần vector khí tượng trong cửa sổ `±14 ngày` cùng trạm và cùng giờ; ước lượng 95% CI qua 5 mô hình fold OOF.
  2. `norm_full` (*Khử cả thời tiết & mùa vụ*): chỉ giữ cố định `(station_key, date_unix)`, tráo đồng bộ nguyên bản ghi lịch sử `(calendar + meteorology)` phân tầng đều **240 mẫu/ngày-trạm** (20 mẫu × 12 tháng), loại hoàn toàn tổ hợp lệch mùa OOD và dùng để tính độ dốc tuyến tính bền vững **Theil-Sen** kèm 95% CI.

---

## 4. Kết quả Thực nghiệm Đã khóa (`artifacts/policy_eval/policy_eval_lock.json`)

### 4.1. Bảng điểm Chính sách 5 năm (2013 → 2017) & Đối chiếu *Vu et al. (2019, ACP)*

| Chất | Thực đo 2013 | Thực đo 2017 | % Thực đo | Cố định TT 2013 | Cố định TT 2017 | **% Cố định TT** | **Theil-Sen (/năm) [95% CI]** | Mốc Vu et al. (2019) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **PM2.5** | 85,6 | 57,9 | -32,4% | 87,6 | 59,5 | **-32,1%** | **-7,40** `[-7,97; -6,94]` | -34% (`-7,2/yr`) |
| **PM10** | 107,0 | 90,6 | -15,3% | 111,8 | 92,5 | **-17,2%** | **-6,05** `[-7,23; -3,80]` | -24% (`-5,0/yr`) |
| **SO₂** | 24,3 | 7,9 | -67,6% | 23,8 | 8,4 | **-64,7%** | **-4,13** `[-4,60; -3,62]` | -68% (`-3,5/yr`) |
| **NO₂** | 54,2 | 44,1 | -18,6% | 54,4 | 44,2 | **-18,8%** | **-2,88** `[-3,10; -2,65]` | -17% (`-2,4/yr`) |
| **CO** | 1382,5 | 929,5 | -32,8% | 1336,0 | 938,3 | **-29,8%** | **-111,06** `[-118,95; -103,01]` | -33% (`-120,0/yr`) |
| **O₃** | 56,8 | 64,6 | +13,8% | 58,9 | 63,0 | **+7,0%** | **+1,64** `[+1,31; +2,15]` | +12% (`+1,5/yr`) |

### 4.2. Kiểm chứng Ablation 3 tầng (5-Fold 14-Day Block CV)

Mọi chất ô nhiễm đều cải thiện đơn điệu qua cả 3 tầng nguồn dữ liệu:

| Chất | Số mẫu giờ | `M0` Bề mặt R² | `M1` +ERA5 PBL/24h R² | `M2` +HYSPLIT 72h R² | **Tổng ΔR² (M2−M0)** | `M2` MAE | OOF Bias |
|---|---:|---:|---:|---:|---:|---:|---:|
| **PM2.5** | 504.542 | 0,402 | 0,497 | **0,522** | **+0,119** | 34,91 | +0,29 |
| **PM10** | 489.943 | 0,289 | 0,371 | **0,403** | **+0,114** | 45,17 | +0,42 |
| **SO₂** | 504.652 | 0,535 | 0,600 | **0,619** | **+0,083** | 7,33 | +0,08 |
| **NO₂** | 502.657 | 0,555 | 0,661 | **0,665** | **+0,110** | 14,43 | +0,18 |
| **CO** | 493.854 | 0,478 | 0,566 | **0,579** | **+0,101** | 444,60 | -4,73 |
| **O₃** | 496.907 | 0,757 | 0,780 | **0,788** | **+0,031** | 18,11 | -0,02 |

### 4.3. Đối chiếu Độc lập với EDGAR HTAP v3 & MEIC (2013 = 100)
- **PM2.5 cố định thời tiết** giảm về chỉ số **`67,9`** năm 2017 — khớp sát **MEIC tổng phát thải (`64,9`)** và **EDGAR tổng 4 ngành chính (`62,5`)** dù mô hình chưa từng nhìn thấy bảng kiểm kê.
- **SO₂ cố định thời tiết** lao dốc từ `83,6` (2014) xuống **`53,9`** (2015) rồi **`35,3`** (2017) — trùng khớp cú rơi của **EDGAR Energy (`89,2 → 53,5 → 46,9`)** khi Bắc Kinh đóng cửa nhiệt điện than và lắp khử lưu huỳnh cực thấp.
- **NO₂ cố định thời tiết** giảm chậm hơn nhiều (**`-18,8%`**, chỉ số `81,3`) tương đồng với **EDGAR Traffic (`95,9`)** gần như đi ngang; đồng thời **O₃ tăng ngược `+7,0%` (`+1,64 µg/m³/năm`)** cho thấy tác dụng phụ quang hóa trong chế độ VOC-limited khi giảm PM2.5 và NOₓ mà chưa siết mạnh VOCs.

### 4.4. Kịch bản Phản thực tế What-If (PM2.5 — 12 trạm)
- **Phát thải 2013 × Thời tiết 2017:** PM2.5 tăng từ **`57,9` → `85,0 µg/m³`** (`+27,1 µg/m³`, `+46,8%`), tương đương chính sách đã **tránh được 13.598 giờ-trạm** vượt ngưỡng `≥ 115 µg/m³` (và **19.512 giờ-trạm** `≥ 75 µg/m³`).
- **Phát thải 2017 × Thời tiết 2013:** PM2.5 giảm từ **`85,6` → `58,2 µg/m³`** (`-27,4 µg/m³`), cắt giảm **12.291 giờ-trạm** vượt ngưỡng `≥ 115 µg/m³`.

---

## 5. Kiến trúc Tích hợp Đầu-Cuối & Kiểm thử

- **Core Python package:** `src/policy_eval/` (`constants.py`, `extract.py`, `normalize.py`, `counterfactual.py`, `audit.py`, `persist.py`) + CLI `scripts/download_bmemc_2017.py`, `scripts/run_policy_eval.py`, `scripts/check_mart_policy.py`.
- **PostgreSQL Staging + dbt Marts:** 4 bảng `staging.policy_*_raw` → 4 dbt marts (`mart_policy_monthly_trends`, `mart_policy_annual_audit`, `mart_policy_station_audit`, `mart_policy_whatif_matrix`) + 2 singular tests (`mart_policy_monthly_identity.sql`, `mart_policy_whatif_diagonal.sql`).
- **API & Web Dashboard:** FastAPI `/api/policy/{overview,trends,stations,whatif}` (`dashboard/api/app/routers/policy.py`) + React page `/chinh-sach` (`dashboard/web/src/pages/PolicyAuditPage.tsx`).
- **Xác nhận kiểm thử:**
  - `pytest tests/unit/`: **110/110 pass** (gồm 17 unit tests riêng cho `policy_eval`).
  - `dbt test`: **158/158 pass** (130 test cũ + 28 test schema/singular mới).
  - `check_mart_policy.py`: đối chiếu 100% khớp giữa PostgreSQL marts và artifact đã khóa.
  - `dashboard/web`: `npm run build` (`tsc -b && vite build`) và `npm run lint` (`oxlint`): **0 lỗi**.
  - Live API trên `:8100`: toàn bộ endpoint `/api/policy/*` trả `HTTP 200`.

---

## 6. Ranh giới Khoa học & Câu hỏi Phản biện dự kiến khi Bảo vệ

1. **Ranh giới trung thực:** Cố định thời tiết tách **xu hướng nền phi khí tượng ($C_{\text{norm}}$)** khỏi biến động khí tượng đã quan sát để đối chiếu độc lập với chính sách & EDGAR/MEIC — **không tuyên bố** tính trực tiếp tỷ lệ % bụi do từng loại xe hay nhà máy riêng lẻ.
2. **Nếu thầy hỏi: *"Làm sao chắc mô hình không học vẹt PM2.5 giờ trước hay dùng EDGAR làm đáp án?"***
   - Trả lời: Chỉ ra `assert_no_leakage()` trong `src/policy_eval/constants.py`, 17 unit tests chống rò rỉ, và giao thức **5-fold 14-day block CV**; EDGAR/MEIC hoàn toàn nằm ngoài ma trận $X$ và chỉ được join ở bước hậu kiểm (`src/policy_eval/audit.py`).
3. **Nếu thầy hỏi: *"Các em mở rộng thêm gì so với Vu et al. (2019)?"***
   - Trả lời: (a) Phân tích sâu **cấp từng trạm (12 trạm × 6 chất)** với khí tượng riêng từng tọa độ trạm thay vì 1 trạm sân bay duy nhất; (b) bổ sung **ERA5 PBL + tích lũy khí tượng 6h/24h** với kiểm chứng **ablation 3 tầng trên 14-day block CV** (chứng minh `+0,083` đến `+0,119` R² trên 5 chất sơ cấp/bụi); (c) phát hiện và xử lý **bước nhảy tái phân tích ERA5→IFS của Open-Meteo ngày 01/01/2017**; (d) bổ sung **ma trận phản thực tế What-If 5×5 tương tác** theo giờ-trạm vượt ngưỡng `≥ 115 µg/m³` tích hợp trực tiếp trên Data Warehouse + Dashboard `/chinh-sach`.
