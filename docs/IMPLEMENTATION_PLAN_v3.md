# Kế hoạch triển khai v3: Cảnh báo ô nhiễm không bị máy đo hỏng đánh lừa

Repo: `thanhnd2k5/air-quality-analytics-platform`, nhánh gốc `main`. Tạo nhánh mới `feature/v3-quality-alerts`.
File này dành cho AI agent và cả nhóm. Agent đọc hết mục 0 và mục 1 trước khi viết dòng code nào.

---

## 0. Bối cảnh (agent phải nắm)

**Đề tài:** kho dữ liệu và khai phá dữ liệu chất lượng không khí Bắc Kinh, gồm 12 trạm, dữ liệu theo giờ từ 03/2013 đến 02/2017 (UCI #501). Môn INT1422, PTIT.

**Bản đã bảo vệ (được 8 điểm).** Bài khai phá chính là phân loại: giờ tới PM2.5 có vượt 115 µg/m³ không (`src/classification/`, `HORIZON_HOURS = 1`, `ALERT_THRESHOLD = 115`).

**Thầy chê hai điều:**
1. Đề tài phổ thông.
2. Feature importance lệch: cây quyết định dồn 97,4% vào `pm25_ug_m3` (`artifacts/classification/feature_importance_tree.csv`).

**Luật buổi bảo vệ cải thiện:**
- Có 5 phút trình bày.
- Thầy chỉ chấm tính năng và điểm khác so với bản cũ.
- Thấy không có gì đặc sắc là thầy cho dừng.

**Thầy đã trả lời:**
- Không được đổi bài toán chính.
- Được thêm bài toán, tính năng.
- Được dùng thêm dữ liệu và thuật toán ngoài môn.

### 0.1 Câu chuyện chính của bản v3

Báo trước 1 giờ thì nhìn số hiện tại đã đoán đúng khoảng 96% số giờ, nên bản cũ có ích rất ít. Giá trị thật nằm ở 3 chỗ, và mỗi hạng mục của v3 đi vào một chỗ:

| Chỗ có giá trị | Ai cần | Hạng mục |
|---|---|---|
| **Số đo có đáng tin không** (số hỏng thì mọi quyết định phía sau đều sai) | Trung tâm quan trắc, người làm báo cáo | H1 |
| **Lúc ô nhiễm đổi chiều** (sắp bẩn, sắp sạch) | Trường học, người bị hen | H2 |
| **Tầm báo xa hơn và bao giờ hết đợt** | Người lên kế hoạch ngày mai, chính quyền | H3a, H3, H3b |

Câu mở bài cho slide: *"Báo trước 1 giờ thì nhìn số hiện tại cũng đoán được gần hết. Giá trị thật nằm ở lúc ô nhiễm đổi chiều, ở tầm báo xa, và ở chỗ số đo có đáng tin không. Bản cải tiến đi vào đúng ba chỗ đó."*

### 0.2 Những thứ bản cũ ĐÃ trình bày (không được khoe lại như cái mới)

- HistGB t+1: F1 test 0,927, persistence 0,914. McNemar p = 5×10⁻²³.
- Báo trước được 304 trên 1.000 lần ô nhiễm bắt đầu.
- F1 nhị phân theo tầm 1, 3 và 6 giờ (Bảng 6.3 trong báo cáo): 0,914→0,927; 0,806→0,832; 0,702→0,745.
- Cờ `SUSPECT_CAP` (60 dòng), cờ `MISSING_MEASUREMENT`, OLAP cube, star schema, 130 dbt test.
- Trang Phát lại (`/phat-lai`) có trong repo nhưng chưa lên slide.

### 0.3 Việc đã làm offline nhưng CHƯA trình bày (dùng làm nền, đọc decision note trước)

| Thư mục | Kết luận đã có | Dùng thế nào trong v3 |
|---|---|---|
| `artifacts/forecasting/spatial_quality/` + `src/forecasting/spatial_quality.py` | Cờ `suspect_spatiotemporal` (offline, có đọc t+1): train 55 / val 4 / test 7 giờ. Bản causal (chỉ đọc t−1): 643 / 73 / 98 giờ | Là 1 bộ phát hiện trong H1, không viết lại |
| `artifacts/forecasting/spatial_calendar_ablation/` + `src/forecasting/spatial_calendar.py` | M2 (3 trạm gần, IDW) là `PROMOTE_CANDIDATE`. Lịch chỉ dùng cho EDA | Đặc trưng trạm lân cận cho H2, H3, H3b |
| `artifacts/forecasting/upwind_poc/` + `src/forecasting/upwind.py` | Đặc trưng đầu gió M4, kết luận giữ M2 | Đặc trưng thử thêm cho H2, H3 |
| `artifacts/forecasting/pbl_ablation/` | PBL `CLOSE_BRANCH` ở tầm 1 giờ (ΔMAE test −0,017) | Không đưa lại ở tầm 1 giờ. Ở tầm xa chỉ thử nếu lấy kèm trong H3a |
| `artifacts/forecasting/robust_spatial_poc/` | Median thay IDW: đã đóng | Không làm lại |
| `artifacts/classification/onset_6h/` | Bài khởi phát 6 giờ: không gian 506/730 so với luật mức 468/730 | Tham khảo mức tăng hợp lý cho H2 |
| `artifacts/classification/evaluation_hygiene/` + `src/classification/label_window.py` | Nhãn phải nằm trong split | Bắt buộc dùng `rows_inside_split` |
| `src/ingestion/openmeteo_client.py` | Hàm `fetch_historical_weather` gọi Open-Meteo archive | Dùng lại cho H3a |

### 0.4 Số liệu nền đã kiểm (lấy từ artifacts, dùng được trên slide)

- Tập test t+1 có 48.781 dòng. Chỉ 1.999 dòng (4,1%) là giờ đổi trạng thái (giờ tới khác phía 115 so với giờ này): 1.000 lần lên, 999 lần xuống.
- Đúng ở giờ đổi trạng thái: HistGB cũ 29,7% (lên 30,4%, xuống 29,0%), cây quyết định 17,8%, persistence 0%. Ở 96% số giờ còn lại, HistGB cũ đúng 99,4%. Nguồn: `artifacts/classification/predictions.parquet`.
- Trên train, lần đổi chiều tập trung gần ngưỡng: giờ có PM2.5 trong [75, 115) chỉ chiếm 21,6% số giờ đang dưới 115 nhưng chứa 93,1% số lần vượt; [115, 200) chứa 95,5% số lần hạ.
- Ca 20/12/2016, trạm Wanshouxigong:
  - Số đo: 14:00 PM2.5 = 461; 15:00 PM2.5 = 3 (PM10 89, CO 8.800; có thật trong file UCI, dòng 33376); 16:00 = 170; 17:00 = 398.
  - Lúc 15:00, 11 trạm còn lại đo 320–628, nhưng `data_quality_status = OK`.
  - Mô hình cũ, gốc 14:00: báo động (p = 0,999) nhưng nhãn bằng 0 (vì t+1 = 3), nên bị tính là báo nhầm.
  - Mô hình cũ, gốc 15:00: p = 0,585 (ngưỡng 0,5). Cây quyết định và persistence đều bỏ sót.
  - Nguồn: `predictions.parquet`, `artifacts/forecasting/upwind_poc/wanshou_20161220_pollutants.csv`.
- Đợt ô nhiễm (đếm nhanh, cần đếm lại bằng `episode_catalog`):
  - Train: khoảng 4.741 đợt theo trạm, khoảng 335 đợt cả thành phố.
  - Test: khoảng 811 đợt theo trạm (trung vị 7 giờ, dài nhất 113 giờ), khoảng 62 đợt cả thành phố.

---

## 1. Luật chung cho agent (bắt buộc)

1. **Không sửa bản cũ.** Không đụng `artifacts/classification/model_lock.json`, `predictions.parquet`, `metrics.csv`, `FEATURE_COLS_V2`, cũng như các model, mart và endpoint đang có. Mọi thứ mới nằm trong module, bảng, endpoint mới. Bản cũ phải chạy lại ra đúng số cũ: F1 test 0,926969, báo trước 304/1.000.
2. **Split cố định** theo `src/forecasting/constants.py`:
   - train 2013-03-01 → 2015-12-31;
   - val 2016-01-01 → 2016-06-30;
   - test 2016-07-01 → 2016-12-31.

   Nhãn ở tầm h phải nằm trọn trong split của dòng gốc (`src/classification/label_window.py`).
3. **Không nhìn trộm tương lai.** Khi dự đoán tại t, chỉ đọc dữ liệu ở thời điểm ≤ t. Ngoại lệ duy nhất là chế độ có tên `perfect_prog`, chỉ dùng làm đối chứng và phải ghi rõ trên mọi bảng.
4. **Chọn trên val, test chạy một lần.**
   - Ngưỡng, siêu tham số và lựa chọn mô hình chỉ được chọn trên val.
   - Ghi luật chọn vào code (hằng số trong `constants.py` của module) trước khi chạy test.
   - Cấm chỉnh lại sau khi xem test. Cấm chỉnh theo ca 20/12/2016 (ca này chỉ để minh họa).
5. **Báo đúng số ra.** Không đặt trước con số phải đạt. Kết quả xấu vẫn ghi vào decision note. Nếu một cách làm không tốt hơn mốc so sánh thì ghi rõ và không trình bày nó như cải tiến.
6. **Mỗi hạng mục có một `decision_note.md`** theo đúng kiểu các note có sẵn: Decision / Source / Rule / bảng số / giới hạn.
7. **Test.**
   - `python -m pytest tests/unit -q` phải pass toàn bộ (hiện có 93 test). Mỗi module mới có file test riêng.
   - `dbt build` phải pass cả test cũ lẫn test mới.
8. **File lớn.** Không commit parquet trên 20 MB; chỉ commit bản tóm tắt dạng csv/json. Cache dữ liệu ngoài để trong `data/external/` và thêm vào `.gitignore`.
9. **Giao diện tiếng Việt.** Lời văn trung lập: nói "máy đo có lúc hỏng", không nói số liệu chính thức sai hay gian lận.
10. **Thư viện mới** ghi vào `requirements.txt` ở gốc repo (và `dashboard/api/requirements.txt` nếu API cần), kèm phiên bản cụ thể: `scikit-survival` hoặc `lifelines` (H3b), `xarray` + `cfgrib` + `s3fs` (chỉ khi làm H4b). Kiểm tra cài được trên phiên bản Python của repo trước khi dùng; không cài được thì dùng bản thời gian rời rạc trong sklearn.
11. **Đọc trước khi làm.** Trước khi code, đọc các file trong mục 0.3 và cách `scripts/ablation_upwind_offline.py` nạp dữ liệu (`feature_matrix_v2.parquet` + `data/raw/reference/stations.csv` + `wind_panel.parquet`), rồi dùng lại các hàm sẵn có.

---

## 2. Thứ tự ưu tiên

| Mã | Hạng mục | Mức | Vai trò trong 5 phút |
|---|---|---|---|
| H1 | Phát hiện số đo bất thường (bài toán thêm) | P0, bắt buộc | Mở đầu, phần đặc sắc nhất |
| H2 | Bài chính học riêng giờ đổi chiều (sửa lệch importance) | P0, bắt buộc | Trả lời thẳng lời chê importance |
| H3a | Trạm gác ngoài Bắc Kinh: thời tiết tại 2 vòng điểm cách 110–560 km | P1, làm trước hoặc cùng H3 | Một câu trong phần H3 |
| H3 | Báo trước cả ngày (+3 đến +24, mỗi 3 giờ), 4 mức màu, giải thích từng ô | P1 | Tính năng mới cho người dùng |
| H3b | Dự kiến bao giờ đợt ô nhiễm kết thúc (phân tích sống sót) | P1, làm sau H3 | Một câu trong demo H3 |
| H4a | Nhân chứng độc lập: máy đo Đại sứ quán Mỹ (UCI #394) | P2 | Một câu và một số trong phần chứng minh H1 |
| H4b | Dự báo thời tiết thật đã lưu (GEFSv12 reforecast / TIGGE) | P2 | Một đường trong biểu đồ giới hạn tầm báo |
| H5 | Chính sách hay thời tiết (xu hướng sau khi trừ thời tiết) | P3, dự phòng | Slide dự phòng, không trình bày chính |

Hết thời gian ở mức nào thì dừng ở đó. P0 xong là đã đủ bài để trình bày.

---

## 3. H1 — Phát hiện số đo bất thường (P0)

**Mục tiêu.** Với mỗi trạm × giờ, kết luận `ok` hoặc `nghi_hong` kèm lý do.
- Bản **causal** (chỉ đọc dữ liệu ≤ t) dùng cho cảnh báo.
- Bản **offline** (được đọc t+1) chỉ dùng để duyệt và làm sạch nhãn khi chấm điểm.
- Không bao giờ ghi đè PM2.5 gốc.

### 3.1 Trạm ảo (ước lượng "lẽ ra trạm này đo bao nhiêu")

- **Đầu vào:** PM2.5 của các trạm KHÁC tại t và t−1, thời tiết tại t, giờ trong ngày, tháng. Không dùng lịch sử của chính trạm đó, để số hỏng không kéo theo ước lượng.
- **So sánh 3 cách**, chọn trên val theo MAE trên `log1p`:
  - (a) IDW 3 trạm gần (`spatial_calendar._idw`);
  - (b) trung vị 3 trạm gần;
  - (c) `HistGradientBoostingRegressor` trên `log1p`, một mô hình chung có `station_key`, chỉ fit trên train.
- **Tùy chọn (thuật toán ngoài):** một MLP nhỏ (`sklearn.neural_network.MLPRegressor`). Chỉ giữ lại nếu thắng trên val; thua thì ghi là thua.
- **Đầu ra:** `virtual_pm25`, `resid = log1p(obs) − log1p(virtual_pm25)`, và `z = resid / scale`. Trong đó `scale` là MAD của `resid` theo trạm × mùa, tính trên train.

### 3.2 Các bộ phát hiện (`src/quality/detectors.py`)

| Mã lý do | Bắt kiểu hỏng | Cách làm |
|---|---|---|
| `SPIKE_DROP` / `SPIKE_UP` | Tụt hoặc nhảy đột ngột | Cờ khi `z ≤ −k` hoặc `z ≥ k`. Ở bản causal, gộp thêm (OR) với `suspect_spatiotemporal_causal` có sẵn |
| `STUCK` | Đứng số | Cùng giá trị (\|Δ\| ≤ 1 µg/m³) liên tục ≥ L giờ, trong khi trung vị các trạm khác dao động ≥ X µg/m³ trong cùng khoảng |
| `DRIFT` | Lệch dần (máy trôi) | CUSUM hai phía trên `z` (tham số tham chiếu `k_c`, ngưỡng `h_c`). Kỹ thuật kiểm soát chất lượng công nghiệp, nằm ngoài môn |
| `PM25_GT_PM10` | Bất nhất giữa hai chất | Chỉ là cờ mềm để hiển thị, không tính là báo động |

**Cách chọn ngưỡng** (k, L, X, k_c, h_c):
- Chỉ dùng **ngân sách báo nhầm trên val sạch**: trung bình tối đa khoảng 1 đợt báo động mỗi trạm mỗi tháng. Một đợt là các giờ bị gắn cờ liền nhau, gộp lại thành 1.
- KHÔNG dùng lỗi tiêm để chỉnh ngưỡng, để tránh học thuộc kiểu lỗi.
- Ghi các ngưỡng vào `src/quality/constants.py` trước khi chạy test.

**Phân biệt máy hỏng với sự kiện thật:** khi cả thành phố cùng lệch (ví dụ pháo hoa Tết), trạm ảo lệch theo, nên `z` của từng trạm không lớn và không bị gắn cờ. Unit test phải có một ca "cả 12 trạm cùng tăng gấp 3" và kết quả là không gắn cờ.

### 3.3 Thay số

Khi giờ bị gắn `nghi_hong`, đầu vào của mô hình cảnh báo dùng `virtual_pm25` thay cho PM2.5 tại trạm. Các lag và đặc trưng tính từ giờ đó cũng tính lại bằng số thay. Lưu cả số gốc lẫn số thay.

### 3.4 Đánh giá (`src/quality/inject.py`, `src/quality/evaluate.py`)

1. **Tiêm lỗi vào test** (2016 H2), seed cố định, khoảng 1% trạm × giờ. Có 5 kiểu:
   - tụt về 3 µg/m³ trong 1–3 giờ;
   - nhân ×3 đến ×5 trong 1–3 giờ;
   - đứng số trong 6–48 giờ;
   - trôi tuyến tính ±20–50% trong 3–14 ngày;
   - **kiểu chưa thiết kế:** nhiễu ngẫu nhiên gấp 3 lần trong 1–3 ngày. Không bộ phát hiện nào được làm riêng cho kiểu này; báo kết quả riêng.
2. **Chỉ số phát hiện** (khung bài phân loại):
   - ma trận nhầm lẫn theo giờ (`ok` / `hỏng`);
   - recall theo đợt cho từng kiểu lỗi;
   - thời gian từ lúc hỏng tới lúc bắt được;
   - số đợt báo nhầm mỗi trạm mỗi tháng trên test sạch.
3. **Ảnh hưởng tới cảnh báo t+1** (F1, tỉ lệ đúng ở giờ đổi chiều, số lần báo trước khởi phát), chạy trên test có tiêm lỗi:
   - (A) mô hình cũ, đầu vào hỏng;
   - (B) mô hình cũ, đầu vào đã thay số;
   - (C) mô hình H2, đầu vào đã thay số.

   Chạy thêm trên test sạch để chứng minh không làm hại.
4. **Dữ liệu thật:**
   - Thống kê số giờ bị gắn cờ theo trạm × năm trên 2013–2016.
   - Vẽ ca 20/12/2016: đường trạm thật so với trạm ảo, kèm các trạm khác.
5. **Duyệt mù:**
   - Lấy 50 giờ bị gắn cờ và 50 giờ không bị gắn cờ nhưng lệch lớn (\|z\| cao nhất dưới ngưỡng), xáo trộn.
   - Hai người dán nhãn độc lập "hỏng / không hỏng", không xem máy kết luận gì.
   - Báo Cohen's kappa giữa hai người và độ chính xác của cờ.
   - Script `scripts/export_blind_review.py` xuất file csv kèm hình nhỏ cho từng ca.
6. **Chấm điểm với nhãn sạch** (phân tích độ nhạy): bỏ các giờ mà nhãn t+1 bị cờ offline, rồi tính lại F1 của mô hình cũ và mô hình mới. Báo cả hai bản.

### 3.5 Kho dữ liệu (Write–Audit–Publish)

- Script ghi vào `staging.station_quality_flags_raw`, theo kiểu TRUNCATE + COPY như `src/classification/persist.py`.
- Các model dbt mới:
  - `models/warehouse/fact_quality_alarm.sql`: grain trạm × giờ × lý do. Gồm `virtual_pm25`, `observed_pm25`, `z`, `detector`, `mode` (causal/offline), `alarm_episode_id`.
  - `seeds/dim_alarm_reason.csv` + `models/warehouse/dim_alarm_reason.sql`: mã, tên tiếng Việt, mô tả.
  - `models/marts/mart_station_quality_daily.sql`: số cờ theo trạm × ngày × lý do.
  - `models/marts/v_air_quality_hourly_audited.sql`: view = fact gốc + cờ + giá trị thay. Không sửa `fact_air_quality_hourly`.
- dbt test:
  - grain duy nhất;
  - mọi lý do đều có trong dim;
  - mọi cờ đều khớp một dòng của fact;
  - tổng số cờ khớp `artifacts/quality/quality_report.json`.

### 3.6 API và web

- `dashboard/api/app/routers/quality.py` thêm:
  - `GET /api/quality/alarms?station=&start=&end=`
  - `GET /api/quality/alarms/summary`
  - `GET /api/quality/virtual?station=&start=&end=` (đường thật và đường trạm ảo)

  Schema đặt trong `schemas/quality.py`.
- `dashboard/web/src/pages/QualityPage.tsx`:
  - thêm vào map `FLAG` ba nhãn `Tụt/nhảy bất thường`, `Đứng số`, `Lệch dần`;
  - bảng số cờ theo trạm × tháng;
  - danh sách giờ nghi hỏng;
  - biểu đồ trạm thật so với trạm ảo, mặc định mở ca Wanshouxigong 20/12/2016.
- Trang Phát lại (`/phat-lai`, dữ liệu 18–21/12/2016): hiện thêm cờ nghi hỏng và số thay theo từng mẻ giờ, để demo "hệ thống chạy như thật, không nhìn trộm".

### 3.7 File và lệnh

- Code: `src/quality/{__init__,constants,virtual_station,detectors,inject,evaluate,persist}.py`
- Script: `scripts/run_quality_monitor.py`
- Test: `tests/unit/test_quality_*.py`
- Lệnh: `python scripts/run_quality_monitor.py --stage fit|flag|inject|evaluate|load`
- Artifacts trong `artifacts/quality/`: `quality_report.json`, `flags_summary.csv`, `injection_results.csv`, `downstream_alert_impact.csv`, `case_20161220.csv`, `figures/`, `blind_review/`, `decision_note.md`

### 3.8 Nghiệm thu H1

- **Unit test:**
  - bản causal không đổi kết quả khi sửa dữ liệu ở t+1 trở đi;
  - trạm ảo không đọc trạm đang xét;
  - ca "cả thành phố cùng tăng" không bị gắn cờ;
  - tiêm lỗi tái lập được với cùng seed.
- **Báo cáo:** có đủ 6 phần đánh giá ở 3.4. Ngưỡng nằm trong code từ trước khi chạy test.
- **Hệ thống:** dbt build pass, các endpoint trả dữ liệu, trang Quality và trang Phát lại hiển thị.

---

## 4. H2 — Bài chính học riêng giờ đổi chiều (sửa lệch importance) (P0)

### 4.1 Ý tưởng: không đổi đặc trưng, đổi dữ liệu đưa vào train

- **Cũ:** một mô hình train trên MỌI giờ. 96% số giờ là giờ dễ, kiểu "đang 300 thì giờ sau vẫn 300", "đang 20 thì giờ sau vẫn 20". Ở những giờ này chỉ cần nhìn PM2.5 hiện tại là đúng, nên mô hình học đúng một mẹo đó: importance dồn 97%, và ở 4% giờ đổi chiều chỉ đúng khoảng 3/10.
- **Mới:** persistence chỉ là điểm xuất phát, tức là không có dấu hiệu gì thì giữ nguyên trạng thái. Có hai mô hình nhỏ, mỗi cái chỉ được train trên một phần dữ liệu:
  - `up`: chỉ train trên các giờ **đang dưới 115**, đoán giờ tới có vượt không;
  - `down`: chỉ train trên các giờ **đang từ 115 trở lên**, đoán giờ tới có hạ xuống không.
- **Ví dụ vì sao mô hình buộc phải học thứ khác** (dòng dữ liệu của mô hình `up`):

| | PM2.5 hiện tại | Gió | Trạm xung quanh | Giờ sau |
|---|---|---|---|---|
| Giờ A | 110 | Gió nam | Đã lên 200 | 130, vượt |
| Giờ B | 110 | Gió bắc mạnh | Đang 60 | 90, không vượt |

  Cùng con số 110 nên không phân biệt được bằng số hiện tại, chỉ phân biệt được bằng gió và trạm xung quanh. Trong dữ liệu của `up`, chép số hiện tại thì luôn ra "không vượt", sai hết các lần vượt thật, nên mô hình phải tìm dấu hiệu khác.
- **Vì sao importance giảm:** permutation importance là "bỏ thông tin này đi thì đoán sai thêm bao nhiêu".
  - Trên mọi giờ, bỏ PM2.5 hiện tại thì 96% giờ dễ sai hết, nên nó chiếm gần hết.
  - Trên dòng của `up`/`down`, bỏ PM2.5 hiện tại chỉ sai thêm một ít; bỏ gió hay trạm xung quanh mới sai nhiều.
- **Mỗi chiều có nguyên nhân riêng:** bụi vượt lên thường do lặng gió hoặc gió nam, bụi hạ xuống thường do gió bắc hoặc mưa. Tách hai mô hình thì mỗi cái học đúng nguyên nhân của nó.
- **Bẫy thứ hai: trong dữ liệu của `up` vẫn còn rất nhiều giờ dễ.** Trên train, khoảng 78% số giờ đang dưới 115 là giờ dưới 75, gần như không bao giờ vượt trong 1 giờ. Để chúng lại thì mô hình lại học mẹo "số hiện tại thấp thì không vượt". Vì vậy chỉ train trong **vùng gần ngưỡng** (xem 4.2):
  - vùng [75, 115) chỉ chiếm 21,6% số giờ đang dưới 115 nhưng chứa 93,1% số lần vượt;
  - trong vùng này tỉ lệ vượt là 13,1%, thay vì khoảng 3% trên mọi giờ dưới 115;
  - ngoài vùng thì giữ nguyên trạng thái.
- **Bài toán chính KHÔNG đổi:** nhãn (`y_alert` tại t+1), split và thước đo giữ nguyên; đầu ra cuối vẫn là "giờ tới có vượt 115 không".

**Kỳ vọng phải nói thật:**
- Tác dụng thật là **đoán đúng hơn ở giờ đổi chiều**. Biểu đồ importance chỉ là hệ quả đi kèm.
- F1 tổng gần như không đổi (96% giờ dễ vẫn như cũ), nên không lấy F1 tổng ra khoe.
- Mức tăng có thể vừa phải. Bài khởi phát 6 giờ cũ chỉ tăng recall từ 0,641 lên 0,693 khi thêm trạm lân cận.
- Nếu tỉ lệ đúng ở giờ đổi chiều không tăng thì không trình bày H2 như cải tiến.
- Khi trình bày: tính trên mọi giờ, PM2.5 hiện tại vẫn quan trọng nhất (bụi thay đổi chậm, chuyện tự nhiên). Cái sửa được là ở giờ khó. Không nói là đã "xóa" lệch.

### 4.2 Cách làm (`src/classification/flip.py`)

- **Trạng thái hiện tại:** `s_t = 1[PM2.5(t) ≥ 115]`. Nếu H1 đã gắn cờ giờ t thì dùng số thay.
- **Phương án 1, hai mô hình riêng:**
  - `up`: chỉ học trên dòng có `s_t = 0`, đoán `y_alert = 1`;
  - `down`: chỉ học trên dòng có `s_t = 1`, đoán `y_alert = 0`.
  - Dự đoán cuối: `ŷ = s_t` nếu xác suất đổi < τ, ngược lại `ŷ = 1 − s_t`. τ_up và τ_down chọn trên val theo F1 tổng.
- **Phương án 2, một mô hình tăng trọng số:** giữ một mô hình trên mọi giờ như cũ, nhưng giờ đổi chiều có trọng số lớn hơn khi train (hệ số w chọn trên val, ví dụ trong {5, 10, 20}).
- **Vùng gần ngưỡng** (áp dụng cho phương án 1; thử thêm cho phương án 2):
  - `up` chỉ train và chỉ dự đoán trên giờ có PM2.5(t) trong [L, 115); `down` chỉ trên [115, U). Ngoài vùng thì giữ nguyên trạng thái (persistence).
  - Chọn L và U **trên train** sao cho vùng chứa ít nhất 95% số lần đổi chiều của train. Ghi L, U vào `constants.py` trước khi chạy val và test.
  - Số đếm nhanh trên train để tham khảo (agent tính lại):

    | Vùng | Phần trăm số giờ cùng phía | Chứa bao nhiêu % lần đổi chiều | Tỉ lệ đổi chiều trong vùng |
    |---|---|---|---|
    | up [60, 115) | 32,3% | 96,7% | 9,1% |
    | up [75, 115) | 21,6% | 93,1% | 13,1% |
    | down [115, 175) | 53,4% | 91,5% | 15,2% |
    | down [115, 200) | 65,7% | 95,5% | 12,9% |

  - Trên test, báo riêng số lần đổi chiều nằm ngoài vùng (chắc chắn bị bỏ sót).
- **Chọn bản cuối:** chạy 4 bản (phương án 1 không vùng, phương án 1 có vùng, phương án 2, phương án 2 có vùng). Chọn trên val theo tỉ lệ đúng ở giờ đổi chiều, với điều kiện F1 tổng không giảm quá 0,005.
- **Đặc trưng:**
  - `FEATURE_COLS_V2`;
  - 3 trạm gần (`add_spatial_features`) và đầu gió (`add_upwind_features`);
  - khoảng cách tới ngưỡng `115 − PM2.5(t)`;
  - đà tăng giảm Δ1h, Δ3h, Δ6h;
  - đặc trưng trạm gác từ H3a nếu đã có (ghi rõ bản có và không có).

  Không dùng PBL ở tầm 1 giờ (nhánh đã đóng).
- **Mô hình:** HistGB (chính), Logistic Regression, cây quyết định (để giải thích).
- **Mốc so sánh:**
  - persistence;
  - luật mức (báo khi PM2.5(t) ≥ c, c chọn trên val, giống `onset_6h`);
  - HistGB cũ đã khóa.

### 4.3 Chỉ số

- **Số chính:** tỉ lệ đúng ở giờ đổi chiều, tách lên và xuống. Mốc cũ là 30,4% lên và 29,0% xuống.
- Số lần báo trước khởi phát, mốc cũ 304/1.000.
- F1 tổng và số báo nhầm, chỉ để chứng minh không làm hỏng phần dễ.
- **Sửa cách kiểm định:** thay McNemar từng giờ (p-value bị thổi phồng vì các giờ liền nhau phụ thuộc nhau) bằng bootstrap theo khối ngày (1.000 lần). Báo khoảng tin cậy 95% cho chênh lệch tỉ lệ đúng ở giờ đổi chiều và chênh lệch F1.

### 4.4 Importance (phần trình bày cho thầy)

- **Nhóm đặc trưng:**
  - `Mức bụi tại trạm` (PM2.5 t và các lag);
  - `Đà tăng giảm`;
  - `Trạm lân cận + đầu gió`;
  - `Thời tiết`;
  - `Trạm gác ngoài Bắc Kinh` (nếu có H3a);
  - `Chất ô nhiễm khác`;
  - `Lịch`.
- **Đo grouped permutation importance trên val** cho:
  - (a) mô hình cũ trên mọi giờ. Đo lại và lưu artifact; lần đo nhanh trước đây cho khoảng 95% dồn vào lịch sử PM2.5;
  - (b) mô hình mới trên đúng dữ liệu nó học: các giờ của val nằm trong vùng gần ngưỡng.
- **Vì các nhóm tương quan nhau, báo thêm drop-group refit:** fit lại khi bỏ từng nhóm, rồi đo mức giảm tỉ lệ đúng ở giờ đổi chiều.
- **Biểu đồ chính:** hai cột importance cạnh nhau, "mọi giờ (mô hình cũ)" và "giờ đổi chiều (mô hình mới)".

### 4.5 File, lệnh, nghiệm thu

- Code `src/classification/flip.py`, script `scripts/run_classification_flip.py`, test `tests/unit/test_flip.py`.
- Artifacts trong `artifacts/classification_v3/flip/`: `metrics.csv`, `flip_accuracy.csv`, `importance_groups.csv`, `drop_group.csv`, `bootstrap_ci.json`, `figures/`, `decision_note.md`.
- **Nghiệm thu:**
  - script chạy lại bản cũ ra đúng F1 0,926969 và 304/1.000 trước khi chạy bản mới;
  - mô hình mới chỉ fit trên train, τ và w chọn trên val, test chạy một lần.
- **Kho và web:**
  - ghi vào bảng mới `staging.pm25_alert_v3_predictions_raw` với `model_version = 'v3_flip'`, `horizon_h = 1` (dùng chung với H3);
  - trang Cảnh báo có công tắc "Mô hình cũ / Mô hình mới".

---

## 5. H3a — Trạm gác ngoài Bắc Kinh (P1, làm trước hoặc cùng H3)

**Vì sao cần.** 12 trạm đều nằm trong Bắc Kinh, cách nhau vài chục km. Khi báo trước 6–24 giờ, thứ quyết định ngày mai bẩn hay sạch thường đang ở ngoài thành phố: không khí lạnh từ phía tây bắc tràn xuống (bụi tan), hoặc khói bụi từ phía tây nam thổi lên (bụi tăng). Trạm gác là các điểm thời tiết ngoài thành phố, lấy **tại đúng giờ t**, nên toàn là dữ liệu quá khứ, không nhìn trộm.

**Điểm lấy dữ liệu** (khoảng cách, hướng tính từ trung tâm Bắc Kinh 39,90°N 116,40°E; để trong `src/regional/constants.py` dạng cấu hình):

| Vòng | Điểm | Tọa độ | Cách Bắc Kinh | Vai trò |
|---|---|---|---|---|
| Gần | Trương Gia Khẩu (Zhangjiakou) | 40,77°N 114,88°E | ~161 km, tây bắc | Đón không khí lạnh |
| Gần | Bảo Định (Baoding) | 38,87°N 115,46°E | ~140 km, tây nam | Hướng khói bụi thổi lên |
| Gần | Thiên Tân (Tianjin) | 39,13°N 117,20°E | ~110 km, đông nam | Hướng gió ẩm |
| Gần (tùy chọn) | Thừa Đức (Chengde) | 40,95°N 117,96°E | ~176 km, đông bắc | Không khí lạnh đi đường đông bắc |
| Xa | Hohhot | 40,84°N 111,75°E | ~408 km, tây | Thấy không khí lạnh sớm hơn |
| Xa | Erenhot (biên giới Mông Cổ) | 43,65°N 111,98°E | ~555 km, tây bắc | Thấy không khí lạnh sớm nhất, cho tầm 24 giờ |
| Xa (tùy chọn) | Thạch Gia Trang (Shijiazhuang) | 38,04°N 114,51°E | ~264 km, tây nam | Vùng công nghiệp, nguồn khói bụi |

**Lấy dữ liệu.**
- Dùng `src/ingestion/openmeteo_client.fetch_historical_weather` cho từng tọa độ, giai đoạn 2013-03-01 → 2017-02-28, múi giờ `Asia/Shanghai`.
- Biến: `pressure_msl`, `temperature_2m`, `dew_point_2m`, `relative_humidity_2m`, `wind_speed_10m`, `wind_direction_10m`, `precipitation`. Có `boundary_layer_height` thì lấy kèm.
- Lưu `data/external/regional/regional_weather.parquet` (không commit nếu lớn) và một bản tóm tắt nhỏ trong artifacts.
- Ghi hạn chế: Open-Meteo lịch sử là dữ liệu tái phân tích ERA5, cùng loại nguồn với thời tiết Bắc Kinh mà repo đang dùng.

**Đặc trưng** (`src/regional/features.py`, chỉ đọc ≤ t):
- giá trị tại t của từng điểm;
- thay đổi trong 3, 6, 12 giờ qua (ví dụ khí áp tăng, nhiệt độ tụt);
- chênh lệch so với Bắc Kinh: khí áp tây bắc − Bắc Kinh, nhiệt độ tây bắc − Bắc Kinh;
- gió tách thành u và v;
- cờ "gió bắc mạnh ở điểm tây bắc": hướng 270–360° hoặc 0–30° và tốc độ ≥ ngưỡng chọn trên val.

**Đánh giá.** Chạy ablation ở H2, H3 và H3b: cùng dòng dữ liệu, có và không có nhóm trạm gác, báo theo từng tầm. Vòng xa chỉ giữ lại nếu giúp được ở tầm ≥ 12 giờ trên val. Ra số nào báo số đó.

**File và lệnh:** `src/regional/{constants,features}.py`, `scripts/fetch_regional_weather.py`, `tests/unit/test_regional_features.py`. Artifacts trong `artifacts/regional/`: `ablation_by_horizon.csv`, `decision_note.md`.

**Nghiệm thu:** unit test chứng minh đặc trưng tại t không đổi khi sửa dữ liệu sau t; đủ giờ cho cả giai đoạn (báo tỉ lệ thiếu).

---

## 6. H3 — Báo trước cả ngày (+3 đến +24 giờ, mỗi 3 giờ), 4 mức màu, giải thích từng ô (P1)

- **Tầm báo:** cả ngày tới, mỗi 3 giờ một mốc: **+3, +6, +9, +12, +15, +18, +21, +24** (mốc +1 là H2).
  - Tính năng mới là **dải màu 24 giờ tới** theo 4 mức cho từng trạm, kèm giải thích, trạm gác và cách học mới.
  - Bản cũ đã có F1 nhị phân ở +3 và +6, nên không trình bày riêng hai con số đó như cái mới.
- **Cách học ở mỗi tầm:** mỗi tầm một mô hình riêng (dự báo trực tiếp), cùng bộ đặc trưng (bộ của H2 cộng trạm gác H3a).
  - Áp dụng ý của H2 ở mọi tầm: luôn so với persistence và báo riêng tỉ lệ đúng ở những giờ mà mức tại t+h khác mức tại t ("giờ đổi mức").
  - Càng xa thì đổi mức càng nhiều, nên chênh lệch giữa mô hình và mốc sẽ lộ rõ.
- **Dải màu không nhảy lung tung:** tùy chọn làm mượt bằng cách trung bình xác suất với tầm kề bên rồi lấy mức có xác suất cao nhất. Báo cả bản thô lẫn bản làm mượt; chọn bản dùng trên web theo val.
- **Nhãn 4 mức** trên PM2.5(t+h):
  - Xanh < 35;
  - Vàng 35–75;
  - Cam 75–115;
  - Đỏ ≥ 115.

  Giữ thêm nhãn nhị phân ≥ 115 để so với bản cũ. Ghi hạn chế: các mốc gốc là cho trung bình 24 giờ. PM2.5(t+h) lấy qua `observed_pm25_lookup`, và nhãn phải nằm trong split.
- **Chế độ đầu vào:**
  - (A) `causal`: chỉ đọc ≤ t, gồm cả trạm gác H3a. Đây là **số chính**.
  - (B) `forecast_weather`: thêm thời tiết tại t+h lấy từ dự báo thật đã lưu (H4b). Chỉ làm khi H4b xong.
  - (C) `perfect_prog`: thời tiết thật tại t+h cộng nhiễu, chỉ làm đối chứng, ghi rõ "giả định". Lý do không lấy làm số chính: sai số dự báo thật có dạng khác nhiễu ngẫu nhiên (thường là không khí lạnh tới sớm hay muộn vài giờ), nên số sẽ đẹp hơn thực tế.
- **Mô hình:** HistGB đa lớp và Logistic Regression đa lớp.
- **Mốc so sánh:**
  - persistence (mức tại t);
  - **khí hậu**: lớp hay gặp nhất theo trạm × tháng × giờ trên train;
  - **trung bình cùng giờ cùng mùa** đổi sang lớp.
- **Chỉ số:** macro-F1, Cohen's kappa có trọng số bậc hai, ma trận nhầm lẫn 4×4, F1 lớp Đỏ, Brier score và đường hiệu chuẩn cho lớp Đỏ.
- **Đường giới hạn tầm báo:** chạy nhị phân ≥ 115 cho h = 1, 3, 6, 9, 12, 15, 18, 21, 24, 48, 72. Vẽ chênh lệch F1 giữa mô hình và mốc mạnh nhất, mỗi chế độ một đường: (A) không trạm gác, (A) có trạm gác, (B) nếu có. Chỗ nào hết hơn thì ghi rõ: "muốn xa hơn cần dự báo thời tiết".
- **Giải thích từng ô** (`src/classification/explain.py`):
  - Đóng góp nhóm g = p(x) − trung bình p(x với nhóm g lấy từ K = 50 dòng nền cùng trạm, cùng mùa trên train).
  - **Gộp** `Mức bụi tại trạm` với `Trạm lân cận` thành một nhóm "Mức bụi hiện tại (trạm + xung quanh)", để tránh tạo ra tình huống không có thật.
  - Tính sẵn cho các giờ test được dự đoán Cam hoặc Đỏ.
  - Câu mẫu tiếng Việt: "Nếu gió lúc đó như trung bình mùa thì khả năng báo Đỏ giảm X điểm %", "Trương Gia Khẩu đang có gió bắc mạnh, khả năng bụi tan tăng X điểm %".
- **Kho, API, web:**
  - `staging.pm25_alert_v3_predictions_raw` → `models/marts/mart_pm25_alerts_v3.sql` (grain trạm × giờ gốc × tầm × model_version), có dbt test grain.
  - `routers/alerts.py` thêm:
    - `GET /api/alerts/v3/summary?horizon=`
    - `GET /api/alerts/v3/timeline?station=&horizon=&start=&end=`
    - `GET /api/alerts/v3/explain?station=&time=&horizon=`
  - Endpoint cũ giữ nguyên.
  - `AlertsPage.tsx` thêm:
    - công tắc mô hình 1 giờ: "cũ / mới";
    - **dải 24 giờ tới**: 8 ô màu (+3 … +24) cho trạm đang chọn, bấm ô nào thì `ModelExplainer.tsx` hiện biểu đồ thanh ngang đóng góp từng nhóm, kèm câu tiếng Việt;
    - ma trận 4×4 và bảng so với mốc.
- **File:** `src/classification/multi_horizon.py`, `src/classification/explain.py`, `scripts/run_classification_v3.py --horizons 3 6 9 12 15 18 21 24`, `scripts/run_horizon_curve.py --max-h 72`, `tests/unit/test_multi_horizon.py`, `tests/unit/test_explain.py`.
- **Artifacts:** `artifacts/classification_v3/horizons/`, kèm `decision_note.md`.

---

## 7. H3b — Dự kiến bao giờ đợt ô nhiễm kết thúc (P1, làm sau H3)

**Mục tiêu.** Khi một trạm đang trong đợt ô nhiễm, trả lời: còn khoảng bao nhiêu giờ nữa thì PM2.5 xuống dưới 115. Bản cũ chỉ trả lời câu "sắp vượt chưa", chưa trả lời "bao giờ hết". Đây là bài toán thêm (thầy đã cho), không đổi bài chính.

**Định nghĩa đợt.** Dùng `episode_catalog` trong `src/classification/onset.py`: PM2.5 ≥ 115 liên tục từ 3 giờ trở lên, gặp giờ thiếu số đo thì ngắt đợt. Đợt bị cắt ngang bởi giờ thiếu số đo hoặc biên split thì đánh dấu "bị kiểm duyệt" (censored), không bỏ đi. Đợt cả thành phố là khi từ 6 trạm trở lên cùng ≥ 115.

**Dòng dữ liệu.** Mỗi giờ t nằm trong một đợt là một dòng. Mục tiêu là số giờ còn lại tới giờ đầu tiên dưới 115.

**Đặc trưng** (chỉ đọc ≤ t):
- số giờ đợt đã kéo dài;
- mức PM2.5 và khoảng cách tới 115;
- đà tăng giảm;
- hướng gió, tốc độ gió và thay đổi hướng gió trong 3–6 giờ qua;
- **trạm gác tây bắc (H3a):** khí áp tăng, nhiệt độ tụt, gió bắc mạnh ở Trương Gia Khẩu, Erenhot là dấu hiệu không khí lạnh sắp về, đợt sắp hết;
- độ ẩm, mưa;
- trạm lân cận và đầu gió;
- giờ, mùa.

Nếu H1 đã gắn cờ giờ đó thì dùng số thay. Chế độ (B) thêm thời tiết dự báo từ H4b.

**Mô hình:**
- **Mốc đơn giản:** Kaplan–Meier theo số giờ đã kéo dài và theo mùa, tính trên train. Câu hỏi của mốc này là "đợt đã kéo dài N giờ thì thường còn bao lâu".
- **Bản chính, trong sklearn:** thời gian rời rạc. Dùng HistGB đoán P(hết trong 3, 6, 12, 24 giờ), ép cho các xác suất tăng dần theo tầm. Trung vị dự kiến là tầm đầu tiên có P ≥ 0,5. Khoảng ước lượng lấy tại các mức P 0,25 và 0,75.
- **Bản thuật toán ngoài môn:** Random Survival Forest (`scikit-survival`) hoặc Cox (`lifelines`). Chỉ giữ nếu thắng trên val.

**Chỉ số:**
- C-index.
- Brier score tại 6, 12, 24 giờ.
- Sai số tuyệt đối trung vị (giờ) trên các đợt không bị kiểm duyệt.
- Tỉ lệ đoán đúng trong ±3 giờ.

Chấm theo **đợt cả thành phố** (mỗi đợt một phiếu, test chỉ có khoảng 62 đợt) và theo trạm. Báo cả hai, kèm khoảng tin cậy bootstrap theo đợt.

**Importance.** Đo grouped permutation như ở 4.4. Biểu đồ cho thấy nhóm nào quyết định lúc đợt kết thúc (kỳ vọng là gió và trạm gác tây bắc, nhưng ra số nào báo số đó).

**Kho, API, web:**
- `staging.episode_end_v3_raw` → `models/marts/mart_episode_end_v3.sql` (grain trạm × giờ).
- Thêm `GET /api/alerts/v3/episode_end?station=&time=`.
- Trên `AlertsPage.tsx`, khi trạm đang ≥ 115, hiện dòng "Dự kiến hết sau khoảng X giờ (Y–Z giờ)" và lý do chính.

**File:** `src/classification/episode_end.py`, `scripts/run_episode_end.py`, `tests/unit/test_episode_end.py`. Artifacts trong `artifacts/classification_v3/episode_end/`, kèm `decision_note.md`.

**Nghiệm thu:**
- Unit test chứng minh đặc trưng không đọc sau t.
- Đợt bị kiểm duyệt được xử lý đúng: không tính sai số trên phần không quan sát.
- Mọi ngưỡng chọn trên val.

---

## 8. H4 — Dữ liệu ngoài khác (P2)

### H4a. Nhân chứng độc lập: máy đo Đại sứ quán Mỹ

- **Nguồn:** UCI #394 "PM2.5 Data of Five Chinese Cities" (CC BY 4.0, 2010–2015, file nén `FiveCitiePMData.rar`). File Bắc Kinh có cột PM của Dongsi, Dongsihuan, Nongzhanguan và US Post. Phải mở file ra để xác nhận đúng tên cột. Không dùng các cột thời tiết `cbwd`, `Iws`, `Iprec`.
- **Các bước** (`scripts/download_uci_394.py`, `src/quality/witness.py`):
  1. Tải về, giải nén (cần `unrar` hoặc `7z`), lưu vào `data/external/uci394/`.
  2. Khớp giờ: so cột Dongsi của #394 với Dongsi của #501 trên giai đoạn trùng (03/2013–12/2015) ở các độ trễ −3..+3 giờ. Ghi độ trễ khớp nhất và tỉ lệ giờ trùng giá trị. Việc hai nguồn có trùng nhau hay không cũng là một kết quả kiểm tra chất lượng.
  3. Với các giờ H1 gắn cờ ở Dongsi và Nongzhanguan (gần Đại sứ quán), xem máy Đại sứ quán khớp với số của trạm hay khớp với trạm ảo. Dùng chênh lệch log so với mức chênh thường ngày, tính trên train.
  4. Báo tỉ lệ "nhân chứng đứng về phía trạm ảo".
- **Lưu ý:**
  - Giai đoạn này trùng với train, nên đây là kiểm tra cờ trên dữ liệu thật, không phải số test.
  - Máy Đại sứ quán thường đo cao hơn mặt bằng thành phố, nên chỉ so chênh lệch tương đối.

### H4b. Dự báo thời tiết thật đã lưu (thay cho chế độ "giả định" ở tầm 12–72 giờ)

- Open-Meteo chỉ lưu dự báo từ khoảng 2021–2022, KHÔNG dùng được cho 2013–2016.
- **Nguồn chính:** NOAA GEFSv12 reforecast 2000–2019, tải miễn phí trên AWS (bucket `noaa-gefs-retrospective`), không cần tài khoản.
  - Lấy thành viên điều khiển `c00`, lượt chạy 00 UTC (tức 08:00 giờ Bắc Kinh).
  - Lấy các biến nhiệt độ 2m, độ ẩm, gió 10m (u, v), mưa, áp suất. Có PBL thì lấy thêm. Kiểm tên biến trong bucket.
- **Nguồn thay thế:** ECMWF TIGGE (từ 10/2006). Miễn phí cho nghiên cứu và học tập, cần đăng ký. Cắt vùng ngay khi tải.
- **Các bước** (`scripts/fetch_gefs_reforecast.py`, `src/weather_forecast/`):
  1. Đọc GRIB2 bằng `xarray` + `cfgrib`.
  2. Chỉ giữ điểm lưới gần 12 trạm và các điểm trạm gác, lưu vào `data/external/gefs/points.parquet`.
  3. Với gốc t, chỉ dùng lượt chạy phát hành ≤ t (không nhìn trộm).
  4. Map từ tầm h sang bước dự báo tương ứng.
- **Ghi hạn chế:** đây là dự báo chạy lại bằng mô hình đời mới, nên có thể tốt hơn dự báo thật hồi đó.
- **Dùng cho:** chế độ (B) của H3 và H3b, và đường giới hạn tầm báo đến 72h.

---

## 9. H5 — Chính sách hay thời tiết (P3, chỉ làm dự phòng)

- Chỉ làm sau khi xong P0–P2.
- **Cách làm:**
  - Mô hình PM2.5 ~ thời tiết + giờ + ngày trong năm, không có biến xu hướng.
  - Lấy chuỗi "đã trừ thời tiết" bằng cách lấy mẫu lại thời tiết: với mỗi giờ, thay thời tiết bằng thời tiết ngẫu nhiên cùng mùa của các năm khác, lặp lại rồi lấy trung bình.
  - Vẽ trung bình tháng của chuỗi thô và chuỗi đã trừ thời tiết. Chỉ tính năm đủ 12 tháng; 2017 chỉ có 2 tháng thì bỏ.
- **Ghi rõ:**
  - không kết luận nhân quả;
  - dẫn công trình đã làm trước trên chính bộ dữ liệu này (Zhang và cộng sự, 2017, "Cautionary tales on air-quality improvement in Beijing").
- **File:** `scripts/run_deweather_trend.py`, `artifacts/deweather/`.
- Chỉ ra một biểu đồ cho slide dự phòng.

---

## 10. Kịch bản 5 phút (người làm slide dùng; mọi số lấy từ artifacts)

| Thời gian | Nội dung | Số lấy từ |
|---|---|---|
| 0:00–0:40 | Câu mở bài (mục 0.1). Ca 20/12/2016: trạm ghi 3 giữa lúc xung quanh 320–628, hệ thống cũ gắn OK, mô hình cũ bị đánh lừa và chấm điểm cũng sai | `artifacts/quality/case_20161220.csv` |
| 0:40–1:50 | H1: trạm ảo, 3 kiểu hỏng, cờ vào kho, thay số. Demo trang Quality hoặc Phát lại. Bảng tiêm lỗi: cảnh báo cũ tụt bao nhiêu, bản mới giữ bao nhiêu (+ nhân chứng nếu có H4a) | `injection_results.csv`, `downstream_alert_impact.csv` |
| 1:50–3:00 | H2: "Đoán 1 giờ tới thì số hiện tại quan trọng nhất là tự nhiên; mô hình cũ chỉ biết chép số đó". Ở giờ đổi chiều: 30% → X%, 304/1.000 → Y/1.000. Biểu đồ importance hai cột | `artifacts/classification_v3/flip/` |
| 3:00–4:15 | H3a + H3: dải màu 24 giờ tới theo 4 mức, demo bấm ô xem giải thích. Trạm gác Trương Gia Khẩu thấy không khí lạnh trước. Đường giới hạn tầm báo. H3b: bấm vào đợt đang diễn ra, hiện "dự kiến hết sau X giờ" | `artifacts/classification_v3/horizons/`, `artifacts/regional/`, `artifacts/classification_v3/episode_end/` |
| 4:15–5:00 | Hạn chế: lỗi tiêm chưa phải lỗi thật hoàn toàn, mốc 4 mức là cho trung bình ngày, trạm gác là dữ liệu tái phân tích, dự báo thời tiết là bản chạy lại; hướng tiếp | decision notes |

**Slide dự phòng:** H5, chi tiết duyệt mù (kappa), bootstrap CI, bảng so sánh mô hình, ablation trạm gác theo tầm.

**Câu hỏi hay gặp:**
- **"Báo trước 1 giờ thì có ích gì?"** Có ích ở giờ đổi chiều, nên nhóm đo riêng chỗ đó (H2), và mở rộng ra tầm cả ngày (H3).
- **"Lỗi tiêm có giống lỗi thật?"** Có ca thật 20/12/2016, có duyệt mù trên dữ liệu thật, có nhân chứng độc lập.
- **"Dùng thời tiết tương lai có phải nhìn trộm?"** Số chính chỉ dùng dữ liệu ≤ t, gồm cả trạm gác. Bản có thời tiết tương lai chỉ là đối chứng, ghi rõ "giả định", hoặc dùng dự báo thật đã lưu.
- **"Sao không dùng deep learning?"** Có thử MLP cho trạm ảo, kết quả trong decision note.

---

## 11. Phân công gợi ý (3 người, điền tên)

- **Người A:** H1 phần trạm ảo, bộ phát hiện, kho (dbt), API, trang Quality và trang Phát lại. Thêm H4a nếu kịp.
- **Người B:** H2, H3, H3b, trang Cảnh báo. Thêm H4b nếu kịp.
- **Người C:**
  - bộ tiêm lỗi và đánh giá dùng chung (`src/quality/inject.py`, `evaluate.py`);
  - H3a (lấy dữ liệu trạm gác, làm đặc trưng, chạy ablation cùng người B);
  - duyệt mù (cùng một người khác);
  - bootstrap CI;
  - H5;
  - slide, kịch bản 5 phút, tập dượt.

**Mốc:**
1. **Mốc 1:** H1 lõi + tiêm lỗi + H2 có số + dữ liệu trạm gác đã tải.
2. **Mốc 2:** kho, API, web cho H1 và H2; H3 có số (có và không có trạm gác).
3. **Mốc 3:** H3b; H4/H5 nếu kịp; slide; tập dượt hai lần, bấm giờ đúng 5 phút.

---

## 12. Định nghĩa "xong"

- `pytest tests/unit -q` pass.
- `dbt build` pass, cả test cũ lẫn mới.
- `scripts/run_all.py` vẫn chạy được. Các bước mới thêm theo cờ tùy chọn, ví dụ `--with-quality`, `--with-regional`, `--with-v3`.
- README có mục "Bản cải tiến v3" ghi lệnh chạy từng hạng mục.
- Mỗi hạng mục có `decision_note.md`.
- Không con số nào trên slide mà không có file artifact làm nguồn.

## 13. Không làm

- Không trình bày lại con số F1 nhị phân ở tầm 1/3/6h như cái mới (bản cũ đã có); cái mới là dải 24 giờ, 4 mức, trạm gác, cách học mới. Không lấy "nhiều mô hình" hay F1 tổng làm điểm khoe.
- Không đặt trước con số phải đạt. Không chỉnh theo test hay theo ca 20/12/2016.
- Không dùng dữ liệu sau t trong cờ hay mô hình dùng cho cảnh báo. Không ghi đè PM2.5 gốc.
- Không lấy chế độ "thời tiết thật cộng nhiễu" làm số chính.
- Không mở lại các nhánh đã đóng (PBL ở 1h, median thay IDW) nếu không có lý do mới.
- Không viết câu khẳng định số liệu chính thức bị làm giả.

---

## Phụ lục — Ý tưởng dự phòng (chưa chọn, nhóm quyết định sau)

1. **Máy tự tìm ra ngày "lạ thật"** (APEC 11/2014, duyệt binh 9/2015, pháo hoa Tết): so mức bụi thật với mức "lẽ ra có" theo thời tiết của cả thành phố. Có thể thay H5. Công sức vừa.
2. **Cảnh báo kèm độ chắc chắn có bảo đảm** (conformal prediction, thư viện MAPIE): "Đỏ, chắc 90%" hoặc "Cam hoặc Đỏ". Công sức ít.
3. **Phân cụm các đợt ô nhiễm thành kiểu đợt** (tích tụ chậm mùa đông, bùng nhanh do pháo hoa, kéo dài do gió nam), dùng cho H3b. Công sức ít.
4. **Tìm "ngày giống hôm nay nhất"** bằng k láng giềng gần để giải thích. Công sức ít.
5. **Phát hiện lúc trạm đổi máy hoặc đổi cách đo** (tìm điểm gãy, ví dụ tỉ lệ PM2.5 > PM10 thay đổi quanh 10/2014, cần kiểm lại). Công sức ít đến vừa.
6. **Hoa gió ô nhiễm:** bụi cao đi kèm hướng và tốc độ gió nào, theo từng trạm, đưa vào OLAP. Công sức ít.
7. **Ngưỡng theo người dùng** (trẻ em, người già, người hen; trường học tự chọn chịu bao nhiêu báo nhầm). Công sức ít.
8. **"Khung giờ an toàn" cho ngày mai** từ dải 24 giờ của H3. Công sức ít.
9. **Mang mô hình sang thành phố khác** (Thượng Hải, Quảng Châu, Thành Đô, Thẩm Dương trong UCI #394). Công sức vừa.
