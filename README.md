# ETH Swing Trading Bot ($20 Margin / x5 Leverage)

Bot giao dịch tự động **ETH/USDT Futures** trên Binance, được thiết kế riêng cho mức vốn **$20**, đòn bẩy **x5**, lấy cảm hứng từ cách đi vốn và chốt lời từng phần của **`trader Yy`**.

## 1. Triết lý đi vốn & Chiến lược (Phong cách `trader Yy`)

1. **Giữ đệm an toàn 20% (Không All-in):**
   - Trong tổng ngân sách **$20**, bot chỉ triển khai **80% ($16 margin)** cho mỗi lệnh, giữ lại **$4 (20%)** dự phòng.
   - Với đòn bẩy **x5**, giá trị vị thế (Notional) là **~$80 USDT** (vượt chuẩn tối thiểu `20 USDT` của Binance và rất an toàn trước biến động).
2. **Chốt lời 2 giai đoạn (Partial TP) + Tự động dời SL về Hòa Vốn:**
   - **TP1 (50% khối lượng ~ $40 USDT):** Chốt lời sớm khi giá đi thuận khoảng **1.5% – 2.5%** (tùy biến động ATR).
   - **Auto-Breakeven:** Ngay khi TP1 khớp, bot tự động hủy SL cũ và **dời Stop Loss của 50% còn lại về Giá Vào Lệnh (+0.12% bù phí)** -> biến phần lệnh còn lại thành giao dịch **không rủi ro** để gồng sóng lớn tới **TP2 (3.2% – 5.5%)**.
3. **Kiểm soát Max Drawdown (~11% ngân sách):**
   - Stop Loss ban đầu được đặt trực tiếp lên server Binance (`STOP_MARKET` theo `MARK_PRICE`) ở khoảng **1.8% – 3.2%** biến động giá ETH (tương đương rủi ro tối đa **~$1.5 – $2.5**, tức **~7.5% – 12.5%** tổng vốn $20, rất xa điểm thanh lý ~18.5% của đòn bẩy x5).
4. **Chiến lược Đa Khung Thời Gian (`1H` + `15m`) & 5 Chốt Lọc An Toàn:**
   - **Khung `1H` (Chốt 1):** Lọc xu hướng chính bằng `EMA 20` và `EMA 50` (không đánh ngược sóng lớn).
   - **Khung `15m` (Chốt 2, 3, 4):** Bắt điểm vào khi `EMA 20` cắt `EMA 50` hoặc khi giá hồi về test `EMA 20` rút chân thuận xu hướng, kết hợp bộ lọc `MACD Histogram` và `RSI(14)` chống mua đỉnh/bán đáy.
   - **Chốt 5 — Cầu chì bảo vệ vốn (Volatility & News-Shock Circuit Breaker):** Tự động khóa cả `LONG` lẫn `SHORT` khi phát hiện bão tin tức / sập giật râu bất thường (`ATR` tăng đột biến `> 2.2x` trung bình nền, 1 nến `15m` giật `> 2.8%`, hoặc biên độ 1 giờ giật `> 4.8%`), chờ thị trường ổn định trở lại mới giao dịch tiếp.

---

## 2. Cách sử dụng các lệnh

Mở terminal tại thư mục dự án và dùng Python trong `.venv`:

### Kiểm tra kết nối API, số dư, chỉ số ETH hiện tại & bảng tính vốn
```powershell
.\.venv\Scripts\python.exe bot.py --status
```

### Đặt thử ngay 1 lệnh Demo (kèm SL + TP1 + TP2) để xem trên web `demo.binance.com`
*(Chế độ này có khóa an toàn, chỉ hoạt động khi `DEMO_MODE=true`)*
```powershell
.\.venv\Scripts\python.exe bot.py --test-order long
```
Hoặc đóng nhanh vị thế đang mở và dọn sạch lệnh SL/TP:
```powershell
.\.venv\Scripts\python.exe bot.py --close
```

### Chạy bot tự động liên tục 24/7
```powershell
.\.venv\Scripts\python.exe bot.py
```
*(Nhấn `Ctrl + C` khi muốn dừng bot)*

---

## 3. Khi muốn chuyển từ Demo sang Tiền thật (Mainnet)

Mở file `.env` và chỉnh:
1. Thay `BINANCE_API_KEY` và `BINANCE_API_SECRET` bằng key tạo trên tài khoản thật (đã tích **Enable Futures**, không tích rút tiền).
2. Đổi `DEMO_MODE=false`.
3. Chạy `.\.venv\Scripts\python.exe bot.py --status` để kiểm tra lại lần cuối trước khi chạy chính thức.
