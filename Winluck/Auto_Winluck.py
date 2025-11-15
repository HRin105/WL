"""
Chu trình tự động cược cho Mini app Winluck
Sử dụng: python auto_bet.py
"""
import logging
import io
import sys
import time
import random
from datetime import datetime
from collections import deque
import os
import json
import threading
import subprocess
from typing import Optional, List

# Cấu hình logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)

# Đảm bảo luồng console dùng UTF-8 để in emoji/ký tự Unicode trên Windows
try:
    # Python 3.7+ hỗ trợ reconfigure
    # Bật line_buffering để log ra GUI không bị trễ khi chạy dưới dạng subprocess
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
except Exception:
    try:
        # Fallback: thiết lập biến môi trường cho tiến trình hiện tại
        os.environ["PYTHONIOENCODING"] = "utf-8"
    except Exception:
        pass

try:
    from winluck_app_automation import get_app_instance, reset_app_instance, PYWINAUTO_AVAILABLE
    import pyautogui
    APP_AUTOMATION_AVAILABLE = True
except ImportError as e:
    APP_AUTOMATION_AVAILABLE = False
    PYWINAUTO_AVAILABLE = False
    print(f"❌ Không thể import các thư viện cần thiết: {e}")
    print("💡 Hãy đảm bảo đã cài đặt: pip install pywin32 pywinauto pyautogui")
    sys.exit(1)

# Kiểm tra pywinauto có thực sự available không
if not PYWINAUTO_AVAILABLE:
    print("\n" + "="*80)
    print("❌ LỖI: pywinauto chưa được cài đặt hoặc không thể import")
    print("="*80)
    print("\n💡 Cách khắc phục:")
    print("   1. Đảm bảo bạn dùng Python 3.10 cài từ Microsoft Store (đã kèm pip).")
    print("   2. Cài đặt thư viện: py -3.10 -m pip install pywinauto")
    print("   3. Chạy lại: python Auto_Winluck.py")
    print("\n" + "="*80)
    sys.exit(1)

# Điều tiết thao tác refresh để tránh Ctrl+R liên tục
_LAST_REFRESH_TS = 0.0
def Lam_Moi_An_Toan(min_interval: float = 1.5):
    global _LAST_REFRESH_TS
    now = time.time()
    if now - _LAST_REFRESH_TS >= min_interval:
        try:
            pyautogui.hotkey('ctrl', 'r')
        except Exception:
            pass
        _LAST_REFRESH_TS = now
        return True
    return False

# -------------------------
# Lọc console: ẩn bớt log rườm rà ở worker
# -------------------------
def _should_emit_console(line: str) -> bool:
    line = (line or "").strip()
    if not line:
        return False
    # Chỉ ghi những dòng quan trọng
    prefixes = (
        "💰 Số tiền hiện tại:",
        "⬆️ Đánh ",
        "⬇️ Đánh ",
        "kỳ số (",
        "kỳ sổ (",
        "🔄 Bắt đầu phương pháp:",
        "🟢 Kết quả:",
        "🔴 Kết quả:",
        "💳 Số dư:",
        "💰 Lợi nhuận:",
        "📈 Lợi nhuận cuối cùng:",
        "🟡 Trạng thái:",
        "⏹ Trạng thái:",
        "⛔ Trạng thái:",
        "🚀 Bắt đầu bot",
    )
    # Luôn cho qua lỗi/cảnh báo
    important_contains = ("❌", "⚠️", "ERROR", "Traceback", "Exception")
    return line.startswith(prefixes) or any(x in line for x in important_contains)

class _FilteredWriter(io.TextIOBase):
    def __init__(self, base, predicate, logfile_handle=None):
        self._base = base
        self._buf = ""
        self._pred = predicate
        self._fh = logfile_handle
    def writable(self):
        return True
    def write(self, s):
        if not isinstance(s, str):
            s = str(s)
        self._buf += s
        out_count = 0
        while True:
            if "\n" not in self._buf:
                break
            line, sep, rest = self._buf.partition("\n")
            self._buf = rest
            emit_console = self._pred(line)
            if emit_console:
                out_count += self._base.write(line + "\n")
            # Ghi vào file log nếu có (tối giản)
            try:
                if self._fh is not None and emit_console:
                    self._fh.write(line + "\n")
                    self._fh.flush()
            except Exception:
                pass
        return out_count
    def flush(self):
        # Flush phần còn lại nếu phù hợp
        if self._buf:
            emit_console = self._pred(self._buf)
            if emit_console:
                self._base.write(self._buf)
            try:
                if self._fh is not None and emit_console:
                    self._fh.write(self._buf)
                    self._fh.flush()
            except Exception:
                pass
            self._buf = ""
        try:
            self._base.flush()
        except Exception:
            pass

# Telegram notifier (tích hợp lại)
try:
    # Dùng phiên bản notifier tối ưu gửi nền để không cản trở thao tác UI
    from Auto_Winluck_telegram_notifier import (
        ensure_ready as tele_ensure_ready,
        notify_bot_started,
        notify_bet_action,
        notify_method_start,
        notify_result_win,
        notify_result_lose,
        notify_bot_stopped,
    )
except Exception:
    tele_ensure_ready = None
    def notify_bot_started(*args, **kwargs): pass
    def notify_bet_action(*args, **kwargs): pass
    def notify_method_start(*args, **kwargs): pass
    def notify_result_win(*args, **kwargs): pass
    def notify_result_lose(*args, **kwargs): pass
    def notify_bot_stopped(*args, **kwargs): pass

# Dãy hệ số cược
BET_LEVELS = [1000, 2000, 4000, 8000, 17000, 34000]  # Max 6 levels
DEFAULT_CONFIG = "config.json"

# Tải BET_LEVELS từ config.json (nếu có)
try:
    if os.path.exists(DEFAULT_CONFIG):
        with open(DEFAULT_CONFIG, "r", encoding="utf-8") as f:
            _cfg = json.load(f)
            if isinstance(_cfg, dict) and "BET_LEVELS" in _cfg:
                _levels = [int(x) for x in _cfg["BET_LEVELS"]]
                if _levels:
                    BET_LEVELS = _levels
except Exception:
    pass

# Tọa độ quét 10 kết quả ban đầu (Y tăng dần 31 pixels)
INITIAL_RESULT_COORDINATES = [
    (243, 799),   # Kết quả 1
    (243, 830),   # Kết quả 2
    (243, 861),   # Kết quả 3
    (243, 892),   # Kết quả 4
    (243, 923),   # Kết quả 5
    (243, 954),   # Kết quả 6
    (243, 985),   # Kết quả 7
    (243, 1016),  # Kết quả 8
    (243, 1047),  # Kết quả 9
    (243, 1078),  # Kết quả 10
]

# Một số máy hiển thị dãy 10 kết quả bằng Text/Custom chứ không phải ListItem
VALID_RESULT_CONTROL_TYPES = ("ListItem", "Text", "Custom", "Pane", "Group")

# Tọa độ cược
BET_LON_POS = (155, 617)   # Tọa độ cược Lớn
BET_NHO_POS = (332, 617)   # Tọa độ cược Nhỏ

# Tọa độ các nút và vùng quét
HISTORY_10KQ_POS = (82, 694)        # Lịch sử 10 KQ (để quét 10 kết quả gần nhất)
HISTORY_MY_POS = (369, 694)         # Lịch sử của tôi (để kiểm tra đã cược và thắng/thua)
AMOUNT_POS = (402, 107)              # Tọa độ quét số tiền
PERIOD_POS = (347, 305)              # Tọa độ quét kỳ số

# Lưu 10 kết quả gần nhất
last_10_results = deque(maxlen=10)  # 'L' hoặc 'N'

# Lưu kết quả công bố mới nhất sau mỗi lần kiểm tra (để xử lý tie)
last_announced_result = None  # 'L' hoặc 'N'

# Lưu số tiền ban đầu để tính lợi nhuận
initial_amount = None
FIRST_AMOUNT_LOGGED = False

# Chỉ refresh (Bước 2) 1 lần duy nhất ở lần đầu
INITIAL_REFRESH_DONE = False

def Kiem_Tra_Control_Hop_Le(control_type: Optional[str]) -> bool:
    """
    Kiểm tra control type có thuộc nhóm lịch sử kết quả hay không.
    Một số bản Winluck render lịch sử bằng Text/Custom nên cần nới lỏng điều kiện.
    """
    if not control_type:
        return False
    return control_type in VALID_RESULT_CONTROL_TYPES

def Phan_Tich_So_Tien_Tu_Chu(text: str) -> int:
    """
    Parse text để lấy số tiền
    Ví dụ: "2154880" -> 2154880
           "2,154,880" -> 2154880
    
    Args:
        text: Text chứa số tiền
    
    Returns:
        int: Số tiền (VND) hoặc None nếu không parse được
    """
    if not text:
        return None
    
    # Loại bỏ khoảng trắng và ký tự không phải số
    cleaned = text.strip().replace(',', '').replace('.', '').replace(' ', '')
    
    # Chỉ lấy các chữ số
    digits = ''.join(ch for ch in cleaned if ch.isdigit())
    
    if not digits:
        return None
    
    try:
        amount = int(digits)
        # Giới hạn số tiền hợp lý (từ 0 đến 99,999,999 VND)
        if 0 <= amount <= 99999999:
            return amount
    except ValueError:
        pass
    
    return None

def Dinh_Dang_So_Tien(amount: int) -> str:
    """
    Format số tiền cho đẹp mắt: 2154880 -> "2,154,880"
    
    Args:
        amount: Số tiền (int)
    
    Returns:
        str: Số tiền đã format
    """
    if amount is None:
        return "0"
    return f"{amount:,d}"

def Quet_Tien_Va_Ky_So(app):
    """
    Quét số tiền và kỳ số từ tọa độ định sẵn
    Cải thiện: Thử nhiều lần với refresh và logging chi tiết
    
    Args:
        app: WinluckApp instance
    
    Returns:
        Tuple (amount: int, period: str) - Số tiền và kỳ số, hoặc (None, None) nếu không quét được
    """
    # Quét số tiền tại (402, 107) - thử nhiều lần
    amount = None
    for attempt in range(1, 4):
        amount_text = Lay_Chu_Tai_Toa_Do(app, AMOUNT_POS[0], AMOUNT_POS[1], relative_to_window=True)
        if amount_text:
            print(f"      🔍 Lần {attempt}: Text số tiền tại ({AMOUNT_POS[0]}, {AMOUNT_POS[1]}): '{amount_text}'")
        amount = Phan_Tich_So_Tien_Tu_Chu(amount_text)
        if amount is not None:
            break
        if attempt < 3:
            time.sleep(0.5)
    
    # Quét kỳ số tại (347, 305) - thử nhiều lần
    period = None
    for attempt in range(1, 4):
        period_text = Lay_Chu_Tai_Toa_Do(app, PERIOD_POS[0], PERIOD_POS[1], relative_to_window=True)
        if period_text:
            print(f"      🔍 Lần {attempt}: Text kỳ số tại ({PERIOD_POS[0]}, {PERIOD_POS[1]}): '{period_text}'")
        period = period_text.strip() if period_text else None
        if period and period.strip().isdigit():
            break
        if attempt < 3:
            time.sleep(0.5)
    
    return amount, period

def Phan_Tich_Ket_Qua_Tu_Chu(text: str) -> str:
    """
    Parse text để lấy kết quả Lớn/Nhỏ
    Ví dụ: "2025111106231Nhỏ" -> "N"
           "2025111106229Lớn" -> "L"
    
    Args:
        text: Text chứa kỳ số và kết quả
    
    Returns:
        'L' nếu là Lớn, 'N' nếu là Nhỏ, None nếu không parse được
    """
    if not text:
        return None
    
    text_upper = text.upper().strip()
    
    # Tìm "LỚN" hoặc "LON" ở cuối text
    if "LỚN" in text_upper or "LON" in text_upper:
        # Kiểm tra xem "LỚN" có ở cuối không (sau số)
        if text_upper.endswith("LỚN") or text_upper.endswith("LON"):
            return 'L'
        # Hoặc tìm từ "LỚN" hoặc "LON" trong text
        lon_index = max(
            text_upper.rfind("LỚN"),
            text_upper.rfind("LON")
        )
        if lon_index != -1:
            # Kiểm tra xem có phải là "NHỎ" không (tránh nhầm)
            nho_index = max(
                text_upper.rfind("NHỎ"),
                text_upper.rfind("NHO")
            )
            if nho_index == -1 or lon_index > nho_index:
                return 'L'
    
    # Tìm "NHỎ" hoặc "NHO" ở cuối text
    if "NHỎ" in text_upper or "NHO" in text_upper:
        # Kiểm tra xem "NHỎ" có ở cuối không (sau số)
        if text_upper.endswith("NHỎ") or text_upper.endswith("NHO"):
            return 'N'
        # Hoặc tìm từ "NHỎ" hoặc "NHO" trong text
        nho_index = max(
            text_upper.rfind("NHỎ"),
            text_upper.rfind("NHO")
        )
        if nho_index != -1:
            return 'N'
    
    return None

def Quet_10_Ket_Qua_Dau_Tien(app) -> list:
    """
    Quét 10 kết quả ban đầu từ các tọa độ định sẵn
    
    Args:
        app: WinluckApp instance
    
    Returns:
        List 10 kết quả: ['L', 'N', 'L', ...] hoặc None nếu không quét được
    """
    print("\n" + "="*60)
    print("🔍 QUÉT 10 KẾT QUẢ BAN ĐẦU")
    print("="*60)
    
    results = []
    
    # Click LỊCH SỬ 10 KQ trước khi quét (kèm refresh + retry nhẹ để panel kịp render)
    # print("\n   📍 Click LỊCH SỬ 10 KQ (82, 694)...")
    # app.click_at_coordinates(HISTORY_10KQ_POS[0], HISTORY_10KQ_POS[1], relative_to_window=True)
    # time.sleep(0.8)
    try:
        Lam_Moi_An_Toan(min_interval=3)
        time.sleep(1.2)
    except Exception:
        time.sleep(0.5)
    # app.click_at_coordinates(HISTORY_10KQ_POS[0], HISTORY_10KQ_POS[1], relative_to_window=True)
    # time.sleep(0.8)
    
    # Quét từng tọa độ
    for idx, (x, y) in enumerate(INITIAL_RESULT_COORDINATES, 1):
        print(f"\n   🔍 Quét kết quả {idx}/10 tại ({x}, {y})...")
        
        control_info = Lay_Thong_Tin_Control_Tai_Toa_Do(app, x, y, relative_to_window=True)
        
        if not control_info:
            print(f"      ⚠️ Không tìm thấy control tại ({x}, {y})")
            continue
        
        control_type = control_info.get('control_type', '')
        text = control_info.get('text', '')
        
        print(f"      Control Type: '{control_type}'")
        print(f"      Text: '{text}'")
        
        # Kiểm tra control type có thuộc nhóm hợp lệ không
        if not Kiem_Tra_Control_Hop_Le(control_type):
            print(f"      ⚠️ Control Type '{control_type}' không nằm trong nhóm lịch sử ({VALID_RESULT_CONTROL_TYPES}), bỏ qua")
            continue
        
        # Parse kết quả từ text
        result = Phan_Tich_Ket_Qua_Tu_Chu(text)
        
        if result:
            results.append(result)
            print(f"      ✅ Kết quả: {result} ({'Lớn' if result == 'L' else 'Nhỏ'})")
        else:
            print(f"      ⚠️ Không parse được kết quả từ text: '{text}'")
    
    if len(results) < 10:
        print(f"\n   ⚠️ Chỉ quét được {len(results)}/10 kết quả")
        # Thử retry click panel lần nữa trước khi fallback
        for retry_panel in range(2):
            print(f"   🔄 Thử mở lại LỊCH SỬ 10 KQ (lần {retry_panel+1})...")
            app.click_at_coordinates(HISTORY_10KQ_POS[0], HISTORY_10KQ_POS[1], relative_to_window=True)
            time.sleep(0.8)
            # Thử quét lại nhanh 3 dòng đầu
            quick = []
            for x, y in INITIAL_RESULT_COORDINATES[:3]:
                ci = Lay_Thong_Tin_Control_Tai_Toa_Do(app, x, y, relative_to_window=True)
                if ci and ci.get('control_type',''):
                    r = Phan_Tich_Ket_Qua_Tu_Chu(ci.get('text','') or '')
                    if r:
                        quick.append(r)
            if len(quick) >= 2:
                print("   ✅ Panel hiển thị: sẽ fallback danh sách control")
                break
        
        try:
            if hasattr(app, 'list_buttons_with_text'):
                print("   🔄 Fallback: quét theo control có text (ListItem/Text/Custom)...")
                all_ctrls = app.list_buttons_with_text()  # list of dicts: text, coordinates, control_type
                print(f"   🧭 Tổng control có text: {len(all_ctrls)}")
                # Thu thập control phù hợp
                candidates = []
                for c in all_ctrls:
                    try:
                        ctrl_type = c.get('control_type', '')
                        text = (c.get('text', '') or '').strip()
                        if not text:
                            continue
                        t_up = text.upper()
                        if any(k in t_up for k in ["LỚN","LON","NHỎ","NHO"]):
                            if Kiem_Tra_Control_Hop_Le(ctrl_type):
                                candidates.append(c)
                    except Exception:
                        continue
                print(f"   🧭 Control ứng viên: {len(candidates)}")
                # Sắp xếp theo Y tăng dần (coords là tâm control)
                candidates.sort(key=lambda c: (c.get('coordinates', (0,0))[1], c.get('coordinates', (0,0))[0]))
                # Lấy tối đa 10 hàng đầu
                picked = candidates[:10]
                sample = [ (ci.get('control_type',''), (ci.get('text','') or '')[:30]) for ci in picked[:5] ]
                if sample:
                    print(f"   📝 Mẫu control: {sample}")
                fallback_results = []
                for c in picked:
                    r = Phan_Tich_Ket_Qua_Tu_Chu(c.get('text', '') or '')
                    if r:
                        fallback_results.append(r)
                if len(fallback_results) >= 3:  # chấp nhận nếu >=3 kết quả hợp lệ
                    results = fallback_results
                    print(f"   ✅ Fallback: lấy được {len(results)} kết quả")
                else:
                    print("   ⚠️ Fallback: không đủ kết quả hợp lệ từ controls")
        except Exception as e:
            print(f"   ⚠️ Fallback lỗi: {e}")
    else:
        print(f"\n   ✅ Đã quét đủ 10 kết quả!")
    
    # Lưu vào last_10_results
    last_10_results.clear()
    last_10_results.extend(results)
    
    results_str = ''.join(results)
    print(f"\n   📊 10 kết quả ban đầu: {results_str}")
    
    return results if len(results) >= 3 else None

def Xac_Dinh_Ben_It_Hon(results_list: list, fallback_result: Optional[str] = None) -> str:
    """
    Chọn bên ít xuất hiện hơn trong danh sách kết quả (L/N).
    Nếu bằng nhau, ưu tiên kết quả công bố gần nhất (fallback), rồi đến phần tử cuối.
    """
    count_l = results_list.count('L')
    count_n = results_list.count('N')

    if count_l == count_n:
        if fallback_result in ('L', 'N'):
            return fallback_result
        if results_list:
            return results_list[-1]
        return 'L'
    return 'L' if count_l < count_n else 'N'

def Tao_Mau_Cuoc_Chi_Tiet(preferred_side: str, pattern_type: str, results_list: list = None, fallback_result: Optional[str] = None) -> list:
    """
    Tạo pattern cược cho các phương pháp nhỏ
    Logic: 
    - Các phương pháp 3-3, 4-2, 5-1: Cược bên ít hơn (preferred_side) trước, sau đó cược ngược lại bên nhiều hơn (opposite)
    - Phương pháp bệt_lớn/nhỏ: Cược theo xu hướng (bên nhiều hơn), nếu bằng nhau thì cược theo kết quả gần nhất
    
    Args:
        preferred_side: 'L' hoặc 'N' (bên ít xuất hiện hơn)
        pattern_type: '3-3', '4-2', '5-1', 'bệt_lớn/nhỏ'
        results_list: Danh sách kết quả để kiểm tra bằng nhau (cho bệt_lớn/nhỏ)
        fallback_result: Kết quả gần nhất (cho bệt_lớn/nhỏ khi bằng nhau)
    
    Returns:
        List pattern: ['N', 'N', 'N', 'L', 'L', 'L'] (nếu preferred_side='N', pattern='3-3')
    """
    opposite = 'N' if preferred_side == 'L' else 'L'
    specs = {
        '3-3': (3, 3),
        '4-2': (4, 2),
        '5-1': (5, 1),
    }
    if pattern_type == 'bệt_lớn/nhỏ':
        # Logic bệt: Cược theo xu hướng (bên nhiều hơn)
        # Nếu bằng nhau thì cược theo kết quả gần nhất
        if results_list:
            count_l = results_list.count('L')
            count_n = results_list.count('N')
            if count_l == count_n:
                # Bằng nhau: cược theo kết quả gần nhất
                if fallback_result in ('L', 'N'):
                    return [fallback_result]
                # Nếu không có fallback, dùng phần tử cuối
                if results_list:
                    return [results_list[-1]]
                return [preferred_side]  # Fallback cuối cùng
        # Không bằng nhau: cược theo bên nhiều hơn (opposite của preferred_side)
        return [opposite]
    first, second = specs.get(pattern_type, (0, 0))
    if first == 0 and second == 0:
        return []
    # Cược bên ít hơn (preferred_side) trước, sau đó cược bên nhiều hơn (opposite)
    return [preferred_side] * first + [opposite] * second

def Tao_Chuoi_Phuong_Phap(preferred_side: str) -> list:
    """
    Tạo chuỗi phương pháp: [3-3, bệt, 4-2, bệt, 5-1, bệt] dựa trên bên ít hơn.
    Random các phương pháp chính nhưng giữ vị trí bệt xen kẽ.
    """
    # Phương pháp cơ bản (không có bệt)
    basic_methods = ['3-3', '4-2', '5-1']
    
    # Random xáo trộn
    random.shuffle(basic_methods)
    
    # Tạo chuỗi với bệt xen kẽ
    sequence = []
    for i, method in enumerate(basic_methods):
        sequence.append(method)
        sequence.append('bệt_lớn/nhỏ')
    
    return sequence

def Lay_Luot_Cuoc_Tiep_Theo(pattern_list: list, pattern_index: int) -> str:
    """
    Lấy bet tiếp theo từ pattern
    
    Args:
        pattern_list: List pattern đầy đủ (đã lặp đủ số lần)
        pattern_index: Index hiện tại trong pattern
    
    Returns:
        'L' hoặc 'N' để cược, hoặc None nếu hết pattern
    """
    if pattern_index >= len(pattern_list):
        return None
    return pattern_list[pattern_index]

def Lay_Chu_Tai_Toa_Do(app, x: int, y: int, relative_to_window: bool = True) -> str:
    """
    Lấy text tại tọa độ cụ thể
    
    Args:
        app: WinluckApp instance
        x: Tọa độ X
        y: Tọa độ Y
        relative_to_window: True nếu tọa độ là tương đối trong cửa sổ
    
    Returns:
        Text tại tọa độ đó, hoặc "" nếu không tìm thấy
    """
    if not app or not hasattr(app, 'get_control_at_coordinates'):
        return ""
    
    control_info = app.get_control_at_coordinates(x, y, relative_to_window)
    if control_info:
        return control_info.get('text', '')
    return ""

def Lay_Thong_Tin_Control_Tai_Toa_Do(app, x: int, y: int, relative_to_window: bool = True) -> dict:
    """
    Lấy thông tin control tại tọa độ cụ thể (bao gồm control_type)
    
    Args:
        app: WinluckApp instance
        x: Tọa độ X
        y: Tọa độ Y
        relative_to_window: True nếu tọa độ là tương đối trong cửa sổ
    
    Returns:
        Dict với thông tin control, hoặc None nếu không tìm thấy
    """
    if not app or not hasattr(app, 'get_control_at_coordinates'):
        return None
    
    control_info = app.get_control_at_coordinates(x, y, relative_to_window)
    return control_info

def Thay_Doi_Kich_Thuoc_Cua_So(app, x: int, y: int, width: int, height: int) -> bool:
    """
    Thay đổi kích thước và vị trí của cửa sổ Mini app
    
    Args:
        app: WinluckApp instance
        x: Tọa độ X (Left)
        y: Tọa độ Y (Top)
        width: Chiều rộng
        height: Chiều cao
    
    Returns:
        True nếu thành công, False nếu có lỗi
    """
    if not app:
        return False
    
    try:
        # Thử dùng pywinauto
        if hasattr(app, '_window') and app._window:
            try:
                app._window.move_window(x, y, width, height)
                # logging.info(f"✅ Đã resize cửa sổ bằng pywinauto: ({x}, {y}, {width}, {height})")
                return True
            except Exception as e:
                logging.debug(f"Không thể resize bằng pywinauto: {e}")
        
        # Thử dùng Win32 API
        if hasattr(app, '_hwnd') and app._hwnd:
            try:
                import win32gui
                import win32con
                
                # SetWindowPos(hWnd, hWndInsertAfter, X, Y, cx, cy, uFlags)
                # SWP_NOZORDER = 0x0004: Giữ nguyên z-order
                # SWP_SHOWWINDOW = 0x0040: Hiển thị cửa sổ
                win32gui.SetWindowPos(
                    app._hwnd,
                    win32con.HWND_TOP,
                    x, y, width, height,
                    win32con.SWP_SHOWWINDOW
                )
                # logging.info(f"✅ Đã resize cửa sổ bằng Win32 API: ({x}, {y}, {width}, {height})")
                return True
            except Exception as e:
                logging.error(f"Không thể resize bằng Win32 API: {e}")
                return False
        
        return False
    except Exception as e:
        logging.error(f"Lỗi khi resize cửa sổ: {e}")
        return False

def Chinh_Cua_So_Ve_Mac_Dinh(app) -> bool:
    """
    Resize cửa sổ về kích thước mặc định: (-8, 0, 502, 1222)
    
    Args:
        app: WinluckApp instance
    
    Returns:
        True nếu thành công, False nếu có lỗi
    """
    default_x = -8
    default_y = 0
    default_width = 502
    default_height = 1222
    
    # print("\n" + "="*60)
    # print("🔄 THAY ĐỔI KÍCH THƯỚC CỬA SỔ")
    # print("="*60)
    # print(f"\n   📐 Đang resize cửa sổ về kích thước mặc định:")
    # print(f"      - X (Left): {default_x} pixels")
    # print(f"      - Y (Top): {default_y} pixels")
    # print(f"      - Width: {default_width} pixels")
    # print(f"      - Height: {default_height} pixels")
    
    if Thay_Doi_Kich_Thuoc_Cua_So(app, default_x, default_y, default_width, default_height):
        # print("      ✅ Đã resize cửa sổ thành công!")
        return True
    else:
        # print("      ⚠️ Không thể resize cửa sổ")
        return False

def Thuc_Hien_Chu_Trinh_Cuoc(app, bet_amount: int = 1000, bet_type: str = "Lớn"):
    """
    Thực hiện chu trình cược:
    click kỳ số -> Ctrl+r -> quét số tiền và kỳ số (lưu) -> cược L/N -> nhập hệ số -> click Gửi -> ESC -> click Lịch sử của tôi
    
    Args:
        app: WinluckApp instance
        bet_amount: Số tiền cược (mặc định 1000)
        bet_type: "Lớn" hoặc "Nhỏ" (mặc định "Lớn")
    
    Returns:
        Tuple (success: bool, bet_type: str, amount: int, period: str) - success là True nếu thành công, bet_type, số tiền và kỳ số
    """
    global initial_amount
    
    print("\n" + "="*60)
    print(f"🎰 THỰC HIỆN CHU TRÌNH CƯỢC - {bet_type}")
    print("="*60)
    
    try:
        # Thông báo trạng thái cho GUI
        try:
            print("🟡 Trạng thái: Đang đặt cược")
        except Exception:
            pass
        # Đảm bảo cửa sổ được focus
        app.focus_window()
        time.sleep(0.3)
        
        # Bước 1: Click kỳ số (và refresh lần đầu nếu cần)
        print("\n   📍 Bước 1: Click tại kỳ số (347, 305)...")
        if app.click_at_coordinates(PERIOD_POS[0], PERIOD_POS[1], relative_to_window=True):
            print("      ✅ Đã click tại kỳ số!")
            time.sleep(0.3)
        else:
            print("      ⚠️ Không thể click tại kỳ số")
            return (False, None, None, None)
        
        # Bước 2: Quét số tiền và kỳ số (lưu, chưa hiển thị)
        print("\n   📍 Bước 2: Quét số tiền và kỳ số...")

        amount = None
        period = None

        # Tăng số lần retry từ 3 lên 5
        for attempt in range(1, 6):
            amount_tmp, period_tmp = Quet_Tien_Va_Ky_So(app)

            amount = amount_tmp if amount_tmp is not None else None
            period = period_tmp.strip() if period_tmp and period_tmp.strip().isdigit() else None

            if amount is not None and period is not None:
                print(f"      ✅ Quét thành công ở lần {attempt}")
                break

            if attempt < 5:
                print(f"      ⚠️ Quét chưa hợp lệ (lần {attempt}/5) → thử refresh nhẹ")
                Lam_Moi_An_Toan(min_interval=1.5)
                time.sleep(2)
            else:
                print(f"      ⚠️ Quét chưa hợp lệ sau {attempt} lần thử")

        # Lưu số tiền ban đầu nếu chưa có
        if initial_amount is None and amount is not None:
            initial_amount = amount

        if amount is not None:
            print(f"      ✅ Số tiền: {Dinh_Dang_So_Tien(amount)} VND (đã lưu)")
            # Dòng nhật ký tối giản cho GUI: chỉ hiển thị 1 lần đầu tiên
            try:
                global FIRST_AMOUNT_LOGGED
                if not FIRST_AMOUNT_LOGGED:
                    print(f"💰 Số tiền hiện tại: {Dinh_Dang_So_Tien(amount)} VND")
                    FIRST_AMOUNT_LOGGED = True
            except Exception:
                pass
        else:
            print(f"      ⚠️ Không quét được số tiền hợp lệ sau 5 lần")
            print(f"      📝 Debug: Tọa độ số tiền: {AMOUNT_POS}, thử kiểm tra lại UI")

        if period:
            print(f"      ✅ Kỳ số: {period} (đã lưu)")
        else:
            print(f"      ⚠️ Không quét được kỳ số hợp lệ sau 5 lần")
            print(f"      📝 Debug: Tọa độ kỳ số: {PERIOD_POS}, thử kiểm tra lại UI")
        
        # Bước 3: Click cược Lớn hoặc Nhỏ
        if bet_type == "Lớn":
            bet_pos = BET_LON_POS
            print(f"\n   📍 Bước 3: Click cược Lớn {bet_pos}...")
        else:
            bet_pos = BET_NHO_POS
            print(f"\n   📍 Bước 3: Click cược Nhỏ {bet_pos}...")
        
        # Thông báo hành động cược (nếu có kỳ số)
        try:
            action = "LON" if bet_type == "Lớn" else "NHO"
            notify_bet_action(action, bet_amount, period)
        except Exception:
            pass
        
        # Dòng nhật ký tối giản (hành động cược) – gộp period trên cùng một dòng
        try:
            arrow = "⬆️" if bet_type == "Lớn" else "⬇️"
            label = "LỚN" if bet_type == "Lớn" else "NHỎ"
            if period:
                print(f"{arrow} Đánh {label} ({bet_amount:,d}) - {period}")
            else:
                print(f"{arrow} Đánh {label} ({bet_amount:,d})")
        except Exception:
            pass

        if app.click_at_coordinates(bet_pos[0], bet_pos[1], relative_to_window=True):
            print(f"      ✅ Đã click cược {bet_type}!")
            time.sleep(1)  # Delay 1s
        else:
            print(f"      ⚠️ Không thể click cược {bet_type}")
            return (False, None, None, None)
        
        # Bước 4: Click ô số 0 (288, 952)
        print("\n   📍 Bước 4: Click ô số 0 (288, 952)...")
        if app.click_at_coordinates(288, 952, relative_to_window=True):
            print("      ✅ Đã click ô số 0!")
            time.sleep(0.2)  # Đợi một chút để input field focus
        else:
            print("      ⚠️ Không thể click ô số 0")
            return (False, None, None, None)
        
        # Bước 5: Nhập số theo bet_amount
        print(f"\n   📍 Bước 5: Nhập số {bet_amount}...")
        pyautogui.hotkey('ctrl', 'a')  # Select all
        time.sleep(0.1)
        pyautogui.typewrite(str(bet_amount), interval=0.05)
        print(f"      ✅ Đã nhập {bet_amount}!")
        time.sleep(0.5)  # Delay 0.5s
        
        # Bước 6: Click Gửi (251, 1107)
        print("\n   📍 Bước 6: Click Gửi (251, 1107)...")
        if app.click_at_coordinates(251, 1107, relative_to_window=True):
            print("      ✅ Đã click Gửi!")
            time.sleep(1.5)  # Delay 1s
        else:
            print("      ⚠️ Không thể click Gửi")
            return (False, None, None, None)
        
        # Bước 7: Nhấn Esc
        print("\n   📍 Bước 7: Nhấn Esc...")
        pyautogui.press('esc')
        print("      ✅ Đã nhấn Esc!")
        time.sleep(0.5)  # Delay 0.5s
        
        # # Bước 8: Click LỊCH SỬ CỦA TÔI (369, 694)
        # print("\n   📍 Bước 8: Click LỊCH SỬ CỦA TÔI (369, 694)...")
        # if app.click_at_coordinates(HISTORY_MY_POS[0], HISTORY_MY_POS[1], relative_to_window=True):
        #     print("      ✅ Đã click LỊCH SỬ CỦA TÔI!")
        #     time.sleep(0.5)
        # else:
        #     print("      ⚠️ Không thể click LỊCH SỬ CỦA TÔI")
        #     return (False, None, None, None)
        
        # Thông báo cược với kỳ số
        if period:
            print(f"\n   📋 Thông báo cược: {bet_type} ({bet_amount}) - {period}")
        else:
            print(f"\n   📋 Thông báo cược: {bet_type} ({bet_amount})")
        
        print("\n   🎉 Hoàn thành chu trình cược!")
        return (True, bet_type, amount, period)
        
    except Exception as e:
        print(f"      ❌ Lỗi trong chu trình cược: {e}")
        import traceback
        traceback.print_exc()
        return (False, None, None, None)

def Doi_Phut_Chuyen_Giao():
    """
    Đợi đến phút tiếp theo (ví dụ 21:59 -> 22:00, 22:59 -> 23:00)
    """
    # Cập nhật trạng thái cho GUI
    try:
        print("🟡 Trạng thái: Đang đợi phút chuyển giao")
    except Exception:
        pass
    now = datetime.now()
    current_minute = now.minute
    current_second = now.second
    
    # Tính số giây còn lại đến phút tiếp theo
    seconds_until_next_minute = 60 - current_second
    
    # Log thời gian hiện tại
    current_time_str = now.strftime("%H:%M:%S")
    next_minute = (now.minute + 1) % 60
    next_hour = now.hour if next_minute > 0 else (now.hour + 1) % 24
    next_time_str = f"{next_hour:02d}:{next_minute:02d}:00"
    
    print(f"\n   ⏰ Hiện tại: {current_time_str}, đợi đến {next_time_str} ({seconds_until_next_minute}s)")
    
    # Đếm ngược từng giây (không in log để tránh spam)
    for _ in range(seconds_until_next_minute, 0, -1):
        time.sleep(1)
    
    # Đợi thêm để đảm bảo đã qua phút mới (kiểm tra lại thời gian thực tế)
    time.sleep(0.5)  # Tăng từ 0.1s lên 0.5s để đảm bảo đã qua phút mới
    
    # Kiểm tra lại thời gian để đảm bảo đã qua phút mới (tối đa 3 giây)
    now_check = datetime.now()
    max_wait_seconds = 3
    wait_count = 0
    while now_check.second < 2 and wait_count < max_wait_seconds * 10:  # Đợi đến khi giây >= 2 (tối đa 3s)
        time.sleep(0.1)
        now_check = datetime.now()
        wait_count += 1
    
    # Log "Đã đến phút mới"
    final_time = datetime.now().strftime("%H:%M:%S")
    print(f"\n   ✅ Đã đến phút mới: {final_time}")

def Quet_Ket_Qua_Moi(app) -> str:
    """
    Quét kết quả mới nhất từ tọa độ (243, 799) và cập nhật last_10_results
    
    Args:
        app: WinluckApp instance
    
    Returns:
        'L' hoặc 'N' nếu quét được, None nếu không quét được
    """
    
    try:
        Lam_Moi_An_Toan(min_interval=1.5)
        time.sleep(0.8)
    except Exception:
        time.sleep(0.4)
    
    # Click LỊCH SỬ 10 KQ trước khi quét (kèm refresh nhẹ)
    app.click_at_coordinates(HISTORY_10KQ_POS[0], HISTORY_10KQ_POS[1], relative_to_window=True)
    time.sleep(0.6)
    
    # Quét kết quả mới nhất tại (243, 799)
    control_info = Lay_Thong_Tin_Control_Tai_Toa_Do(app, 243, 799, relative_to_window=True)
    
    if not control_info:
        # Fallback: tìm control kết quả gần nhất theo trục Y nhỏ nhất sau khi click lịch sử
        try:
            if hasattr(app, 'list_buttons_with_text'):
                all_ctrls = app.list_buttons_with_text()
                candidates = []
                for c in all_ctrls:
                    try:
                        ct = c.get('control_type', '')
                        tx = (c.get('text') or '').strip()
                        if not tx:
                            continue
                        if Kiem_Tra_Control_Hop_Le(ct):
                            t_up = tx.upper()
                            if any(k in t_up for k in ["LỚN","LON","NHỎ","NHO"]):
                                candidates.append(c)
                    except Exception:
                        continue
                if candidates:
                    candidates.sort(key=lambda c: (c.get('coordinates', (0,0))[1], c.get('coordinates', (0,0))[0]))
                    c0 = candidates[0]
                    r = Phan_Tich_Ket_Qua_Tu_Chu(c0.get('text', '') or '')
                    if r:
                        last_10_results.append(r)
                        print(f"   ✅ (Fallback) Quét kết quả mới: {r} ({'Lớn' if r == 'L' else 'Nhỏ'})")
                        return r
        except Exception:
            pass
        return None
    
    control_type = control_info.get('control_type', '')
    text = control_info.get('text', '')
    
    # Kiểm tra control type hợp lệ
    if not Kiem_Tra_Control_Hop_Le(control_type):
        # Fallback: thử parse trực tiếp text control hiện có
        print(f"   ⚠️ Control Type '{control_type}' không thuộc nhóm lịch sử ({VALID_RESULT_CONTROL_TYPES})")
        r = Phan_Tich_Ket_Qua_Tu_Chu(text)
        if r:
            last_10_results.append(r)
            print(f"   ✅ (Fallback) Quét kết quả mới: {r} ({'Lớn' if r == 'L' else 'Nhỏ'})")
            return r
        return None
    
    # Parse kết quả từ text
    result = Phan_Tich_Ket_Qua_Tu_Chu(text)
    
    if result:
        # Thêm vào last_10_results (deque tự động giới hạn 10 phần tử)
        last_10_results.append(result)
        print(f"   ✅ Quét kết quả mới: {result} ({'Lớn' if result == 'L' else 'Nhỏ'})")
        return result
    
    return None

def Kiem_Tra_Ket_Qua_Tro_Choi(app, bet_type: str):
    """
    Kiểm tra kết quả game sau khi đã cược thành công và đợi đến phút mới.
    - Quét kết quả mới và cập nhật last_10_results
    - Nếu text chứa "Thành công" → kết quả giống loại cược (thắng)
    - Nếu text chứa "Thất bại" → kết quả ngược lại loại cược (thua)
    
    Args:
        app: WinluckApp instance
        bet_type: Loại cược ban đầu ("Lớn" hoặc "Nhỏ")
    
    Returns:
        Tuple (is_win: bool, actual_result: str) - True nếu thắng, False nếu thua, actual_result là 'L' hoặc 'N'
    """
    print("\n" + "="*60)
    print("🎯 KIỂM TRA KẾT QUẢ GAME")
    print("="*60)
    try:
        print("🟡 Trạng thái: Đang kiểm tra kết quả")
    except Exception:
        pass
    
    # Đảm bảo cửa sổ được focus
    app.focus_window()
    time.sleep(0.3)

    actual_result_char = None
    # Tăng số lần thử và thời gian chờ
    attempt_delays = [8, 5, 5, 5, 5]
    for idx, wait_seconds in enumerate(attempt_delays, 1):
        print(f"\n   🔄 Kiểm tra kết quả (lần {idx}/{len(attempt_delays)}) — chờ {wait_seconds}s sau refresh")
        try:
            Lam_Moi_An_Toan(min_interval=1.5)
        except Exception:
            pass
        time.sleep(wait_seconds)
        print("   🔍 Quét kết quả mới từ Lịch sử 10 KQ...")
        new_result = Quet_Ket_Qua_Moi(app)
        if new_result:
            actual_result_char = new_result
            print(f"   ✅ Tìm thấy kết quả: {new_result} ({'Lớn' if new_result == 'L' else 'Nhỏ'})")
            break
        print(f"   ⚠️ Chưa nhận được kết quả (lần {idx}), sẽ thử lại...")

    if actual_result_char is None:
        print("\n   🔁 Fallback: Click LỊCH SỬ CỦA TÔI và kiểm tra 'Thành công'/'Thất bại'")
        # Thử nhiều tọa độ fallback
        fallback_coords = [
            (380, 755),  # Tọa độ mặc định
            (380, 740),  # Thử lên trên một chút
            (380, 770),  # Thử xuống dưới một chút
            (370, 755),  # Thử sang trái
            (390, 755),  # Thử sang phải
        ]
        
        for fb_idx in range(1, 6):
            print(f"   🔁 Fallback lần {fb_idx}/5")
            app.click_at_coordinates(HISTORY_MY_POS[0], HISTORY_MY_POS[1], relative_to_window=True)
            time.sleep(1.5)
            try:
                Lam_Moi_An_Toan(min_interval=1.5)
            except Exception:
                pass
            time.sleep(1.5)  # Tăng thời gian chờ
            
            # Thử từng tọa độ fallback
            found_result = False
            for coord_idx, (x, y) in enumerate(fallback_coords, 1):
                print(f"      🔍 Thử tọa độ ({x}, {y}) - lần {coord_idx}/{len(fallback_coords)}")
                control_info = Lay_Thong_Tin_Control_Tai_Toa_Do(app, x, y, relative_to_window=True)
                if not control_info:
                    print(f"         ⚠️ Không tìm thấy control tại ({x}, {y})")
                    continue
                
                result_text = control_info.get('text', '') or ''
                control_type = control_info.get('control_type', '')
                print(f"         📝 Control Type: '{control_type}', Text: '{result_text[:50]}...'")
                
                result_text_lower = result_text.lower().strip()
                if "thành công" in result_text_lower:
                    is_win = True
                    actual_result_char = 'L' if bet_type == "Lớn" else 'N'
                    actual_result_text = bet_type
                    print(f"\n   🟢 THẮNG! Cược {bet_type} → Kết quả: {actual_result_text} (Thành công tại ({x}, {y}))")
                    last_10_results.append(actual_result_char)
                    return is_win, actual_result_char
                if "thất bại" in result_text_lower:
                    is_win = False
                    actual_result_char = 'N' if bet_type == "Lớn" else 'L'
                    actual_result_text = "Nhỏ" if bet_type == "Lớn" else "Lớn"
                    print(f"\n   🔴 THUA! Cược {bet_type} → Kết quả: {actual_result_text} (Thất bại tại ({x}, {y}))")
                    last_10_results.append(actual_result_char)
                    return is_win, actual_result_char
            
            if not found_result:
                print(f"      ⚠️ Không tìm thấy 'Thành công' hoặc 'Thất bại' ở tất cả tọa độ fallback")
        
        print("\n   ⚠️ Không thể xác định kết quả sau fallback (đã thử 5 lần với nhiều tọa độ)")
        return None, None
    
    # Xác định thắng/thua dựa trên kết quả quét được
    expected_char = 'L' if bet_type == "Lớn" else 'N'
    is_win = (actual_result_char == expected_char)
    actual_result_text = "Lớn" if actual_result_char == 'L' else "Nhỏ"
    
    if is_win:
        print(f"\n   🟢 THẮNG! Cược {bet_type} → Kết quả: {actual_result_text}")
    else:
        print(f"\n   🔴 THUA! Cược {bet_type} → Kết quả: {actual_result_text}")
    
    return is_win, actual_result_char

def Kiem_Tra_Cuoc_Va_Doi_Ket_Qua(app, bet_type: str = "Lớn", bet_amount: int = 1000, max_retries: int = 10):
    """
    Kiểm tra kết quả cược và lặp lại chu trình nếu cần:
    - Kiểm tra tọa độ (380, 755) để xem đã cược hay chưa
    - Điều kiện 1: Control Type phải nằm trong nhóm lịch sử hợp lệ
    - Điều kiện 2: Text phải chứa "LỚN" (nếu cược Lớn) hoặc "NHỎ" (nếu cược Nhỏ)
    - Nếu có chữ "thất bại" hoặc "Thành công" thì lặp lại chu trình (1)
    - Thông báo kỳ số: (347, 305)
    - Thông báo số tiền: (403, 107)
    
    Args:
        app: WinluckApp instance
        bet_type: Loại cược ("Lớn" hoặc "Nhỏ")
        bet_amount: Số tiền cược
        max_retries: Số lần thử tối đa
    
    Returns:
        Tuple (is_win: bool, actual_result: str) - True nếu thắng, False nếu thua, None nếu không xác định được
        actual_result là 'L' hoặc 'N' (kết quả thực tế)
    """
    print("\n" + "="*60)
    print("🔍 KIỂM TRA KẾT QUẢ CƯỢC")
    print("="*60)
    
    retry_count = 0
    
    while retry_count < max_retries:
        print(f"\n📊 Lần kiểm tra: {retry_count + 1}/{max_retries}")
        print("-" * 60)
        
        # Đợi một chút để UI cập nhật
        time.sleep(1.5)

        # Đảm bảo cửa sổ được focus
        app.focus_window()
        time.sleep(0.3)

        # Thử nhấn Esc để đóng các popup còn mở trước khi click
        print("\n   ⎋ Nhấn Esc để đảm bảo đóng các hộp thoại...")
        try:
            pyautogui.press('esc')
            time.sleep(0.4)
        except Exception:
            pass

        
        # Click LỊCH SỬ CỦA TÔI trước khi kiểm tra
        print("\n   📍 Click LỊCH SỬ CỦA TÔI (369, 694)...")
        app.click_at_coordinates(HISTORY_MY_POS[0], HISTORY_MY_POS[1], relative_to_window=True)
        time.sleep(1.5)  # Tăng thời gian chờ
        
        # Thử nhiều tọa độ để tìm kết quả cược
        check_coords = [
            (380, 755),  # Tọa độ mặc định
            (380, 740),  # Thử lên trên
            (380, 770),  # Thử xuống dưới
            (370, 755),  # Thử sang trái
            (390, 755),  # Thử sang phải
            (380, 725),  # Thử lên trên nhiều hơn
            (380, 785),  # Thử xuống dưới nhiều hơn
        ]
        
        control_info = None
        control_type = ""
        result_text = ""
        best_coord = None
        
        print(f"\n   🔍 Kiểm tra kết quả cược tại {len(check_coords)} tọa độ...")
        for coord_idx, (x, y) in enumerate(check_coords, 1):
            print(f"      🔍 Thử tọa độ ({x}, {y}) - {coord_idx}/{len(check_coords)}")
            tmp_info = Lay_Thong_Tin_Control_Tai_Toa_Do(app, x, y, relative_to_window=True)
            if tmp_info:
                tmp_text = tmp_info.get('text', '') or ''
                tmp_type = tmp_info.get('control_type', '')
                print(f"         📝 Control Type: '{tmp_type}', Text: '{tmp_text[:50]}...'")
                
                # Ưu tiên control có text chứa "LỚN" hoặc "NHỎ"
                expected_text = "LỚN" if bet_type == "Lớn" else "NHỎ"
                if expected_text in tmp_text.upper() and Kiem_Tra_Control_Hop_Le(tmp_type):
                    control_info = tmp_info
                    control_type = tmp_type
                    result_text = tmp_text
                    best_coord = (x, y)
                    print(f"         ✅ Tìm thấy kết quả phù hợp tại ({x}, {y})!")
                    break
                elif Kiem_Tra_Control_Hop_Le(tmp_type) and not control_info:
                    # Lưu lại control hợp lệ đầu tiên (fallback)
                    control_info = tmp_info
                    control_type = tmp_type
                    result_text = tmp_text
                    best_coord = (x, y)
            else:
                print(f"         ⚠️ Không tìm thấy control tại ({x}, {y})")
        
        if control_info and best_coord:
            print(f"\n   ✅ Sử dụng kết quả tại {best_coord}")
            print(f"      Control Type: '{control_type}'")
            print(f"      Text: '{result_text[:100]}...'")
        else:
            print(f"\n   ⚠️ Không tìm thấy control hợp lệ tại bất kỳ tọa độ nào")
        
        # Kiểm tra kết quả
        result_text_lower = result_text.lower().strip()

        # Danh sách đen các chuỗi gây lỗi (ví dụ: 'MÀU SẮC')
        meaningless_tokens = ['màu sắc', 'màusắc', 'màusac', 'mausac']
        if any(token in result_text_lower.replace(' ', '') for token in meaningless_tokens):
            print("      ⚠️ Text nằm trong blacklist (MÀU SẮC) → bỏ qua")
            retry_count += 1
            if retry_count < max_retries:
                continue
            else:
                print(f"\n   ❌ Đã đạt số lần thử tối đa ({max_retries})")
                return None, None
 
        # Kiểm tra nếu có "thất bại" hoặc "Thành công" thì lặp lại chu trình
        if "thất bại" in result_text_lower or "thành công" in result_text_lower:
            print(f"\n   ⚠️ Phát hiện '{result_text}' - Cần lặp lại chu trình...")
            retry_count += 1
            
            if retry_count < max_retries:
                print(f"\n   🔄 Lặp lại chu trình cược (lần {retry_count + 1})...")
                success, _, _, _ = Thuc_Hien_Chu_Trinh_Cuoc(app, bet_amount=bet_amount, bet_type=bet_type)
                if not success:
                    print("   ❌ Chu trình cược thất bại, dừng lại")
                    return None, None
            else:
                print(f"\n   ❌ Đã đạt số lần thử tối đa ({max_retries})")
                
                # Lấy thông tin để thông báo cuối cùng
                amount, period = Quet_Tien_Va_Ky_So(app)
                
                print(f"\n   📋 THÔNG BÁO CUỐI CÙNG:")
                if period:
                    print(f"      - Kỳ số: {period}")
                if amount is not None:
                    print(f"      - Số tiền: {Dinh_Dang_So_Tien(amount)} VND")
                print(f"      - Kết quả: {result_text}")
                return None, None
        # Kiểm tra điều kiện 1: Control Type thuộc nhóm lịch sử
        elif Kiem_Tra_Control_Hop_Le(control_type):
            # Kiểm tra điều kiện 2: Text phải chứa đúng chữ mà mình đã cược
            # Nếu cược "Lớn" thì text phải chứa "LỚN"
            # Nếu cược "Nhỏ" thì text phải chứa "NHỎ"
            expected_text = "LỚN" if bet_type == "Lớn" else "NHỎ"
            
            if expected_text in result_text:
                # Cả 2 điều kiện đều thỏa mãn - Đã cược thành công
                print(f"\n   ✅ Điều kiện 1: Control Type thuộc nhóm lịch sử {VALID_RESULT_CONTROL_TYPES} ✓")
                print(f"   ✅ Điều kiện 2: Text chứa '{expected_text}' (đã cược {bet_type}) ✓")
                
                # Lấy thông tin để thông báo
                amount, period = Quet_Tien_Va_Ky_So(app)
                
                print(f"\n   📋 THÔNG BÁO CƯỢC THÀNH CÔNG:")
                if period:
                    print(f"      - Kỳ số: {period}")
                if amount is not None:
                    print(f"      - Số tiền: {Dinh_Dang_So_Tien(amount)} VND")
                print(f"      - Loại cược: {bet_type}")
                print("\n   🎉 Đã cược thành công!")
                
                # Sau khi cược thành công, đợi đến phút mới và kiểm tra kết quả
                print("\n" + "="*60)
                print("⏰ ĐỢI ĐẾN PHÚT CHUYỂN GIAO")
                print("="*60)
                Doi_Phut_Chuyen_Giao()
                # pyautogui.hotkey('ctrl', 'r')
                # time.sleep(1.5)
                # Click LỊCH SỬ CỦA TÔI trước khi kiểm tra kết quả
                # print("\n   📍 Click LỊCH SỬ CỦA TÔI (369, 694)...")
                # app.click_at_coordinates(HISTORY_MY_POS[0], HISTORY_MY_POS[1], relative_to_window=True)
                # time.sleep(1)
                
                # Sau khi chuyển phút, quét lại để kiểm tra kết quả game
                is_win, actual_result = Kiem_Tra_Ket_Qua_Tro_Choi(app, bet_type)
                
                if is_win is not None:
                    # Quét số tiền hiện tại để tính lợi nhuận
                    current_amount, current_period = Quet_Tien_Va_Ky_So(app)
                    
                    # Tính lợi nhuận
                    global initial_amount
                    profit = None
                    if initial_amount is not None and current_amount is not None:
                        profit = current_amount - initial_amount
                    
                    print(f"\n   📋 THÔNG BÁO CUỐI CÙNG:")
                    if current_period:
                        print(f"      - Kỳ số: {current_period}")
                    if current_amount is not None:
                        if profit is not None:
                            profit_sign = "+" if profit >= 0 else ""
                            print(f"      - 💰 Money: {Dinh_Dang_So_Tien(current_amount)} VND — Lợi Nhuận: {profit_sign}{Dinh_Dang_So_Tien(profit)} VND")
                        else:
                            print(f"      - 💰 Money: {Dinh_Dang_So_Tien(current_amount)} VND")
                    print(f"      - Loại cược: {bet_type}")
                    if is_win:
                        print(f"      - Kết quả: 🟢 THẮNG")
                    else:
                        print(f"      - Kết quả: 🔴 THUA")

                    # Các dòng nhật ký tối giản theo mẫu yêu cầu để hiển thị trên GUI
                    try:
                        if is_win:
                            print("🟢 Kết quả: THẮNG")
                        else:
                            print("🔴 Kết quả: THUA")
                        # Không in 'Số dư' nữa; chỉ in lợi nhuận dựa trên Số tiền hiện tại ban đầu
                        if profit is not None:
                            p_sign = "+" if profit >= 0 else ""
                            print(f"💰 Lợi nhuận: {p_sign}{Dinh_Dang_So_Tien(profit)} VND")
                        if is_win:
                            try:
                                print(f"🔄 Reset hệ số về: {BET_LEVELS[0]:,d} VND")
                            except Exception:
                                pass
                    except Exception:
                        pass
                
                # Gửi thông báo kết quả với số dư/lợi nhuận
                try:
                    if is_win is not None:
                        if is_win:
                            notify_result_win(current_amount, profit, reset_amount=BET_LEVELS[0])
                        else:
                            notify_result_lose(current_amount, profit)
                except Exception:
                    pass
                
                # Trả về tuple (is_win, actual_result) để Chay_Bot_Chinh() có thể xử lý tiếp
                if is_win is not None:
                    return is_win, actual_result
                else:
                    return None, None
            else:
                # Điều kiện 1 thỏa mãn nhưng điều kiện 2 không thỏa mãn
                print(f"\n   ⚠️ Điều kiện 1: Control Type thuộc nhóm lịch sử ✓")
                print(f"   ❌ Điều kiện 2: Text không chứa '{expected_text}' (đã cược {bet_type})")
                print(f"      Text hiện tại: '{result_text}'")
                print(f"\n   ⚠️ Chưa tìm thấy kết quả cược phù hợp, tiếp tục kiểm tra...")
                retry_count += 1
                if retry_count < max_retries:
                    continue
                else:
                    print(f"\n   ❌ Đã đạt số lần thử tối đa ({max_retries})")
                    return None, None
        else:
            # Control Type không thuộc nhóm kết quả - tiếp tục kiểm tra
            print(f"\n   ⚠️ Control Type = '{control_type}' (không nằm trong {VALID_RESULT_CONTROL_TYPES})")
            print(f"      Text: '{result_text}'")
            print(f"\n   ⚠️ Chưa tìm thấy kết quả cược phù hợp, tiếp tục kiểm tra...")
            retry_count += 1
            if retry_count < max_retries:
                continue
            else:
                print(f"\n   ❌ Đã đạt số lần thử tối đa ({max_retries})")
                return None, None
    
    print(f"\n   ⚠️ Đã đạt số lần thử tối đa ({max_retries})")
    return None, None

def Chay_Bot_Chinh():
    """Hàm chính"""
    global last_announced_result
    print("="*80)
    print("🎰 CHU TRÌNH TỰ ĐỘNG CƯỢC - MINI APP WINLUCK")
    print("="*80)
    
    # Khởi tạo Telegram (nếu có cấu hình)
    tele_ready = False
    try:
        tele_ready = tele_ensure_ready() if tele_ensure_ready else False
    except Exception:
        tele_ready = False
    
    if not APP_AUTOMATION_AVAILABLE:
        print("\n❌ Không thể sử dụng vì thiếu thư viện")
        return
    
    # Kết nối với Mini app
    print("\n🔌 Đang kết nối với Mini app...")
    reset_app_instance()
    app = get_app_instance(window_title="Mini app", process_name=None)
    
    if app is None:
        print("\n❌ KHÔNG THỂ KẾT NỐI VỚI MINI APP")
        print("\n💡 Các nguyên nhân có thể:")
        print("   1. Mini app chưa được mở trong Telegram")
        print("   2. Thiếu thư viện pywinauto hoặc pywin32")
        print("\n📝 Cách kiểm tra:")
        print("   - Mở Telegram Desktop")
        print("   - Mở Mini app trong Telegram")
        print("   - Chạy lại script này")
        return
    
    # Focus window
    if app.focus_window():
        time.sleep(0.5)
    
    # Hiển thị kích thước cửa sổ hiện tại
    # display_window_size(app)
    
    # Tự động resize cửa sổ về kích thước mặc định
    Chinh_Cua_So_Ve_Mac_Dinh(app)
    
    # Hiển thị lại kích thước sau khi resize
    # display_window_size(app)
    
    # Thông báo Telegram khi khởi động
    try:
        amount, _ = Quet_Tien_Va_Ky_So(app)
    except Exception:
        amount = None
    try:
        notify_bot_started(amount)
    except Exception:
        pass

    print("\n🚀 Bắt đầu bot")
    
    # Lấy số lần thử tối đa từ argument (nếu có)
    max_retries = 6
    if len(sys.argv) > 1:
        try:
            max_retries = int(sys.argv[1])
            print(f"\n📊 Số lần thử tối đa: {max_retries}")
        except ValueError:
            print(f"\n⚠️ Argument không hợp lệ, dùng mặc định: {max_retries}")
    
    # ============================================
    # BƯỚC 1: QUÉT 10 KẾT QUẢ BAN ĐẦU
    # ============================================
    initial_results = Quet_10_Ket_Qua_Dau_Tien(app)
    if not initial_results or len(initial_results) < 10:
        print("\n❌ KHÔNG THỂ QUÉT ĐỦ 10 KẾT QUẢ BAN ĐẦU")
        return
    
    # ============================================
    # BƯỚC 2: SO SÁNH VÀ XÁC ĐỊNH BET_TYPE ĐẦU TIÊN
    # ============================================
    preferred_side = Xac_Dinh_Ben_It_Hon(list(last_10_results), fallback_result=last_announced_result)
    initial_bet_type = "Lớn" if preferred_side == 'L' else "Nhỏ"
    preferred_text = "Lớn" if preferred_side == 'L' else "Nhỏ"
    print(f"\n📊 Phân tích 10 kết quả: {preferred_text} ít hơn → Cược {initial_bet_type}")
    
    # ============================================
    # KHỞI TẠO BIẾN QUẢN LÝ
    # ============================================
    bet_index = 0  # Bắt đầu từ hệ số đầu tiên (1000)
    in_small_methods = False  # Chưa vào phương pháp nhỏ
    method_sequence = None  # Chuỗi phương pháp
    method_index = 0  # Index phương pháp hiện tại
    current_pattern = None  # Pattern hiện tại
    pattern_index = 0  # Index trong pattern hiện tại
    current_method = None  # Phương pháp hiện tại
    
    # Thực hiện chu trình cược lặp lại
    print("\n" + "="*80)
    print("🚀 BẮT ĐẦU CHU TRÌNH CƯỢC TỰ ĐỘNG")
    print("="*80)
    
    while True:  # Lặp lại quy trình cược
        # Lấy hệ số hiện tại
        current_bet_amount = BET_LEVELS[min(bet_index, len(BET_LEVELS) - 1)]
        print(f"\n📊 Hệ số hiện tại: {current_bet_amount:,d} VND (Level {bet_index + 1}/{len(BET_LEVELS)})")
        
        # ============================================
        # XÁC ĐỊNH BET_TYPE (Logic chính hoặc Phương pháp nhỏ)
        # ============================================
        if in_small_methods:
            # Phương pháp nhỏ: Kiểm tra pattern hiện tại
            if current_pattern is None or pattern_index >= len(current_pattern):
                # Pattern đã hết → quét 10 KQ và chuyển phương pháp tiếp theo
                print(f"\n📊 Pattern đã hết, quét 10 kết quả gần nhất...")
                
                # Click LỊCH SỬ 10 KQ và quét lại 10 kết quả
                app.click_at_coordinates(HISTORY_10KQ_POS[0], HISTORY_10KQ_POS[1], relative_to_window=True)
                time.sleep(1)
                
                # Quét lại 10 kết quả gần nhất
                new_results = []
                for idx, (x, y) in enumerate(INITIAL_RESULT_COORDINATES, 1):
                    control_info = Lay_Thong_Tin_Control_Tai_Toa_Do(app, x, y, relative_to_window=True)
                    if control_info and Kiem_Tra_Control_Hop_Le(control_info.get('control_type')):
                        text = control_info.get('text', '')
                        result = Phan_Tich_Ket_Qua_Tu_Chu(text)
                        if result:
                            new_results.append(result)
                
                # Cập nhật last_10_results với 10 kết quả mới
                if len(new_results) >= 10:
                    last_10_results.clear()
                    last_10_results.extend(new_results[:10])
                    print(f"   ✅ Đã quét lại 10 kết quả: {''.join(new_results[:10])}")
                else:
                    print(f"   ⚠️ Chỉ quét được {len(new_results)} kết quả")
                
                # Kiểm tra nếu đã hết chuỗi phương pháp
                if method_sequence is None or method_index >= len(method_sequence):
                    preferred_side = Xac_Dinh_Ben_It_Hon(list(last_10_results), fallback_result=last_announced_result)
                    method_sequence = Tao_Chuoi_Phuong_Phap(preferred_side)
                    method_index = 0
                    pref_text = "Lớn" if preferred_side == 'L' else "Nhỏ"
                    print(f"\n🔄 Tạo chuỗi phương pháp mới (bên ít hơn: {pref_text}): {method_sequence}")
                
                # Lấy phương pháp tiếp theo
                current_method = method_sequence[method_index]
                method_index += 1
                
                preferred_side = Xac_Dinh_Ben_It_Hon(list(last_10_results), fallback_result=last_announced_result)
                pref_text = "Lớn" if preferred_side == 'L' else "Nhỏ"
                print(f"\n📊 Phân tích lại 10 kết quả gần nhất: {pref_text} là bên ít hơn")
                
                # Tạo pattern dựa trên phương pháp và preferred side
                # Với bệt_lớn/nhỏ, cần truyền thêm results_list và fallback_result để xử lý logic cược theo xu hướng
                if current_method == 'bệt_lớn/nhỏ':
                    base_pattern = Tao_Mau_Cuoc_Chi_Tiet(preferred_side, current_method, results_list=list(last_10_results), fallback_result=last_announced_result)
                else:
                    base_pattern = Tao_Mau_Cuoc_Chi_Tiet(preferred_side, current_method)
                
                # Xác định số lần lặp
                if current_method == 'bệt_lớn/nhỏ':
                    repeat_count = 10
                else:
                    repeat_count = 2
                
                # Lặp pattern
                current_pattern = base_pattern * repeat_count
                pattern_index = 0
                
                # print(f"\n🔄 Bắt đầu phương pháp: {current_method} (lặp {repeat_count} lần, majority: {majority})")
                # Dòng nhật ký tối giản cho GUI
                try:
                    print(f"🔄 Bắt đầu phương pháp: {current_method} (bên ít hơn: {pref_text})")
                except Exception:
                    pass
                print(f"   Pattern: {current_pattern}")
                try:
                    notify_method_start(current_method, preferred_side)
                except Exception:
                    pass
            
            # Lấy bet tiếp theo từ pattern
            bet_char = Lay_Luot_Cuoc_Tiep_Theo(current_pattern, pattern_index)
            if bet_char:
                bet_type = "Lớn" if bet_char == 'L' else "Nhỏ"
                print(f"\n🎯 Đánh theo pattern: {bet_type} (pattern index: {pattern_index + 1}/{len(current_pattern)})")
            else:
                # Hết pattern, quay lại để tạo pattern mới
                current_pattern = None
                pattern_index = 0
                continue
        else:
            # Logic chính: Dùng bet_type từ lần đầu (không quét lại 10 KQ)
            # Chỉ dùng 1 lần duy nhất khi mới bắt đầu
            if initial_bet_type:
                bet_type = initial_bet_type
                print(f"\n📊 Logic chính: Cược {bet_type} (từ lần đầu)")
            else:
                # Fallback: So sánh 10 kết quả gần nhất
                preferred_side = Xac_Dinh_Ben_It_Hon(list(last_10_results), fallback_result=last_announced_result)
                bet_type = "Lớn" if preferred_side == 'L' else "Nhỏ"
                pref_text = "Lớn" if preferred_side == 'L' else "Nhỏ"
                print(f"\n📊 Logic chính: {pref_text} ít hơn → Cược {bet_type}")
        
        # ============================================
        # THỰC HIỆN CƯỢC
        # ============================================
        success, bet_type_result, amount, period = Thuc_Hien_Chu_Trinh_Cuoc(app, bet_amount=current_bet_amount, bet_type=bet_type)
        
        if not success:
            print("\n❌ Không thể thực hiện chu trình cược")
            try:
                print("⏹ Trạng thái: Bot dừng")
            except Exception:
                pass
            break
        
        # Kiểm tra kết quả và nhận kết quả thắng/thua
        is_win, actual_result = Kiem_Tra_Cuoc_Va_Doi_Ket_Qua(app, bet_type=bet_type, bet_amount=current_bet_amount, max_retries=max_retries)
        
        if is_win is None:
            print("\n⚠️ Không thể xác định kết quả, reset về hệ số 1 và tiếp tục vòng sau")
            bet_index = 0
            try:
                print("⏹ Trạng thái: Bot tiếp tục (reset hệ số)")
            except Exception:
                pass
            continue
        
        if actual_result in ('L', 'N'):
            last_announced_result = actual_result
        
        # ============================================
        # XỬ LÝ KẾT QUẢ VÀ CẬP NHẬT HỆ SỐ
        # ============================================
        if is_win:
            # THẮNG → Reset về hệ số 1
            bet_index = 0
            print(f"\n🟢 THẮNG → Reset về hệ số 1 ({BET_LEVELS[0]:,d})")
            
            # Tăng pattern_index nếu đang ở phương pháp nhỏ
            if in_small_methods and current_pattern is not None:
                pattern_index += 1
                print(f"\n📊 Pattern index tăng lên: {pattern_index}/{len(current_pattern)}")
            
            # KHÔNG reset về logic chính - tiếp tục pattern hoặc logic chính hiện tại
            # Quy trình chính: Tiếp tục cược cùng hướng
            # Phương pháp nhỏ: Tiếp tục pattern
        else:
            # THUA → Tăng hệ số lên +1
            if bet_index < len(BET_LEVELS) - 1:
                bet_index += 1
                next_bet_amount = BET_LEVELS[bet_index]
                print(f"\n🔴 THUA → Tăng hệ số lên {next_bet_amount:,d} VND (Level {bet_index + 1}/{len(BET_LEVELS)})")
            else:
                # Đã ở hệ số cuối, reset về 1
                bet_index = 0
                print(f"\n🔴 THUA ở hệ số cuối → Reset về hệ số 1 ({BET_LEVELS[0]:,d})")
            
            # Chuyển sang phương pháp nhỏ nếu chưa (chỉ khi ở quy trình chính)
            if not in_small_methods:
                in_small_methods = True
                method_sequence = None
                method_index = 0
                current_pattern = None
                pattern_index = 0
                print(f"\n🔄 Thua → Chuyển sang phương pháp nhỏ")
            else:
                # Đã ở phương pháp nhỏ → chỉ tăng pattern_index (KHÔNG đổi phương pháp)
                if current_pattern is not None:
                    pattern_index += 1
                    print(f"\n📊 Pattern index tăng lên: {pattern_index}/{len(current_pattern)}")
                    print(f"   ⚠️ Tiếp tục phương pháp hiện tại: {current_method}")
        
        # Kiểm tra nếu đã đạt max hệ số (sau khi xử lý kết quả)
        # Nếu vừa thua ở hệ số tối đa (bet_amount hiện tại = max), reset về 1
        if not is_win and current_bet_amount >= BET_LEVELS[-1]:
            bet_index = 0
            print(f"\n🔄 Đã thua tại hệ số max ({BET_LEVELS[-1]:,d}) → Reset về hệ số 1 ({BET_LEVELS[0]:,d})")
        
        # Hiển thị 10 kết quả gần nhất
        results_str = ''.join(list(last_10_results))
        print(f"\n📊 10 kết quả gần nhất: {results_str}")
        
        # Lặp lại quy trình cược với hệ số mới
        print("\n" + "="*80)
        print("🔄 LẶP LẠI QUY TRÌNH CƯỢC")
        print("="*80)
    # Kết thúc vòng lặp
    try:
        print("⏹ Trạng thái: Bot dừng")
    except Exception:
        pass
    # Thông báo Telegram khi dừng bot (kèm lợi nhuận nếu có)
    try:
        current_amount, _ = Quet_Tien_Va_Ky_So(app)
    except Exception:
        current_amount = None
    try:
        final_profit = None
        if initial_amount is not None and current_amount is not None:
            final_profit = current_amount - initial_amount
        notify_bot_stopped(final_profit)
    except Exception:
        pass

#############################
# GUI đơn giản cho auto_bet #
#############################

def Chay_Giao_Dien_Chinh():
    try:
        import tkinter as tk
        import customtkinter as ctk
    except Exception as e:
        print(f"⚠️ Không thể khởi tạo GUI: {e}")
        print("Chạy chế độ CLI...")
        Chay_Bot_Chinh()
        return

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("dark-blue")

    root = ctk.CTk()
    root.title("Auto Bot - Winluck")
    root.geometry("420x780")
    root.resizable(True, True)

    status_var = ctk.StringVar(value="⏸ Chưa chạy")
    bet_var = ctk.StringVar(value=f"🎯 Hệ số: {BET_LEVELS[0]:,d} VND (1/{len(BET_LEVELS)})" if BET_LEVELS else "🎯 Hệ số: 0 VND")
    profit_var = ctk.StringVar(value="💰 Lợi nhuận: +0 VND")
    stats_var = ctk.StringVar(value="📈 Chưa có dữ liệu")

    history: List[int] = []
    HISTORY_MAX = 100

    proc_lock = threading.Lock()
    bot_proc: Optional[subprocess.Popen] = None
    bot_running = False

    def Ve_Bieu_Do_Nho(canvas: 'tk.Canvas'):
        canvas.delete("all")
        canvas.update_idletasks()
        w = canvas.winfo_width()
        h = canvas.winfo_height()
        if w <= 1 or h <= 1 or len(history) <= 1:
            return
        def y_map(v: int) -> int:
            return int(h*0.5) if v == -1 else (int(h*0.8) if v == 0 else int(h*0.2))
        step = max(1, w // (HISTORY_MAX-1))
        points = []
        x = w - step*(len(history)-1)
        for i, v in enumerate(history):
            points.append((x + i*step, y_map(v)))
        canvas.create_line(0, h*0.5, w, h*0.5, fill="#777", dash=(2,2))
        for i in range(len(points)-1):
            x1, y1 = points[i]
            x2, y2 = points[i+1]
            color = "#4CAF50" if history[i+1] == 1 else ("#F44336" if history[i+1] == 0 else "#2196F3")
            canvas.create_line(x1, y1, x2, y2, fill=color, width=2)

    def Them_Lich_Su_Thang_Thua(v: int):
        history.append(v)
        if len(history) > HISTORY_MAX:
            history.pop(0)
        Ve_Bieu_Do_Nho(spark_canvas)
        win = len([x for x in history if x == 1])
        lose = len([x for x in history if x == 0])
        total = len(history)
        if total > 0:
            win_rate = (win/total)*100
            stats_var.set(f"📈 Thắng: {win} |📉 Thua: {lose} |📊  Tỷ lệ: {win_rate:.1f}%")
        else:
            stats_var.set("📈 Chưa có dữ liệu")

    main_container = ctk.CTkFrame(root, fg_color="#181a1b")
    main_container.pack(fill="both", expand=True, padx=8, pady=8)

    tabview = ctk.CTkTabview(main_container, fg_color="#232323", border_width=2, border_color="#393e46")
    tabview.pack(fill="both", expand=True, padx=0, pady=0)

    tab_status = tabview.add("📊 Trạng thái")

    status_frame = ctk.CTkFrame(tab_status, fg_color="#181a1b", corner_radius=8, border_width=1, border_color="#1aafff")
    status_frame.pack(fill='x', padx=12, pady=(10,8))
    # Hàng hiển thị một dòng: "Trạng thái bot: <nội dung>"
    row_status = ctk.CTkFrame(status_frame, fg_color="transparent")
    row_status.pack(fill='x', padx=12, pady=(10,6))
    ctk.CTkLabel(row_status, text="🟢 Trạng thái bot:", anchor="w", font=("Arial", 13, "bold"), text_color="#1aafff").pack(anchor="w")
    ctk.CTkLabel(row_status, textvariable=status_var, font=("Arial", 12), text_color="#40cfff").pack(anchor="w", pady=(2,0))
    ctk.CTkLabel(status_frame, textvariable=bet_var, font=("Arial", 12), text_color="#1aafff").pack(anchor="w", padx=12, pady=(0,5))
    ctk.CTkLabel(status_frame, textvariable=profit_var, font=("Arial", 12, "bold"), text_color="#FFD54F").pack(anchor="w", padx=12, pady=(0,10))

    dashboard_frame = ctk.CTkFrame(tab_status, fg_color="#181a1b", corner_radius=8, border_width=1, border_color="#1aafff")
    dashboard_frame.pack(fill='x', padx=12, pady=(0,8))
    ctk.CTkLabel(dashboard_frame, text="📊 Dashboard (100 gần nhất)", font=('Arial', 11, 'bold'), text_color="#1aafff").pack(anchor='w', pady=(10,8), padx=12)

    stats_container = ctk.CTkFrame(dashboard_frame, fg_color="transparent")
    stats_container.pack(fill='x', padx=12, pady=(0,6))
    ctk.CTkLabel(stats_container, textvariable=stats_var, font=("Arial", 10), text_color="#d3d7de",
                 fg_color="transparent", anchor="w", justify="left").pack(anchor="w")

    spark_container = ctk.CTkFrame(dashboard_frame, fg_color="#181a1b", height=50, corner_radius=4)
    spark_container.pack(fill='x', padx=12, pady=(0,8))
    spark_container.pack_propagate(False)
    import tkinter as tk  # local import for type
    spark_canvas = tk.Canvas(spark_container, height=50, bg="#181a1b", highlightthickness=0)
    spark_canvas.pack(fill="both", expand=True)

    ctk.CTkLabel(tab_status, text="🧾 Nhật ký", font=('Arial', 11, 'bold'), text_color="#1aafff").pack(anchor='w', pady=(0,4), padx=12)
    log_frame = ctk.CTkFrame(tab_status, fg_color="#181a1b", corner_radius=8, border_width=1, border_color="#1aafff")
    log_frame.pack(fill="both", expand=True, padx=12, pady=(0,8))

    log_scrollbar = tk.Scrollbar(log_frame, orient=tk.VERTICAL)
    log_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
    log_box = tk.Text(log_frame, height=10, bg="#181a1b", fg="#d3d7de", font=("Consolas", 9),
                      wrap=tk.WORD, relief=tk.FLAT, borderwidth=0, padx=8, pady=8,
                      insertbackground="#d3d7de", yscrollcommand=log_scrollbar.set)
    log_box.pack(side=tk.LEFT, fill="both", expand=True)
    log_scrollbar.config(command=log_box.yview)

    # Màu sắc đẹp cho từng loại nhật ký
    try:
        log_box.tag_config("money", foreground="#4CAF50")
        log_box.tag_config("balance", foreground="#40cfff")
        log_box.tag_config("bet_up", foreground="#ffb300")
        log_box.tag_config("bet_down", foreground="#03A9F4")
        log_box.tag_config("method", foreground="#9C27B0")
        log_box.tag_config("win", foreground="#00E676")
        log_box.tag_config("lose", foreground="#FF5252")
        log_box.tag_config("profit", foreground="#FFD54F")
        log_box.tag_config("final", foreground="#FFD54F")
        log_box.tag_config("normal", foreground="#d3d7de")      # mặc định
        log_box.tag_config("warn", foreground="#FFA726")        # cam cảnh báo
        log_box.tag_config("error", foreground="#EF5350")       # đỏ lỗi
    except Exception:
        pass

    ctrl_frame = ctk.CTkFrame(tab_status, fg_color="transparent")
    ctrl_frame.pack(fill='x', padx=12, pady=(8,8))
    ctrl_frame.grid_columnconfigure(0, weight=1)
    ctrl_frame.grid_columnconfigure(1, weight=1)
    ctrl_frame.grid_columnconfigure(2, weight=1)
    BTN_WIDTH = 80
    BTN_FONT = ("Arial", 10)

    # Helpers: update UI from background threads safely
    def _ui_set(var, value: str):
        try:
            root.after(0, lambda: var.set(value))
        except Exception:
            pass

    def _ui_append(msg: str, tag: str = None):
        def _do():
            try:
                t = tag or _tag_for_line(msg)
                log_box.insert("end", msg + "\n", t)
                log_box.see("end")
            except Exception:
                pass
        try:
            root.after(0, _do)
        except Exception:
            pass

    def _tag_for_line(msg: str) -> str:
        s = (msg or "").strip()
        if s.startswith("💰 Số tiền hiện tại:"):
            return "money"
        if s.startswith("💰 Lợi nhuận:"):
            return "profit"
        if s.startswith("💳 Số dư:"):
            return "balance"
        if s.startswith("⬆️ "):
            return "bet_up"
        if s.startswith("⬇️ "):
            return "bet_down"
        if s.startswith("🔄 Bắt đầu phương pháp:"):
            return "method"
        if s.startswith("🟢 Kết quả:"):
            return "win"
        if s.startswith("🔴 Kết quả:"):
            return "lose"
        if s.startswith("📈 Lợi nhuận cuối cùng:"):
            return "final"
        if "⚠️" in s:
            return "warn"
        if "❌" in s or "ERROR" in s or "Exception" in s:
            return "error"
        return "normal"

    def Them_Nhat_Ky(msg: str):
        _ui_append(msg)

    def Mo_Thu_Muc_Log():
        folder_path = os.path.abspath("logs")
        try:
            if os.name == "nt":
                os.startfile(folder_path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder_path])
            else:
                subprocess.Popen(["xdg-open", folder_path])
        except Exception as e:
            Them_Nhat_Ky(f"⚠️ Không mở được thư mục log: {e}")

    def Phan_Tich_Log_Va_Cap_Nhat_GUI(line: str):
        low = line.lower()
        # Cập nhật trạng thái bot theo dòng trạng thái từ worker
        sline = line.strip()
        if sline.startswith("🟡 Trạng thái:"):
            try:
                status_text = sline.split(":", 1)[1].strip()
                _ui_set(status_var, f"🟡 {status_text}")
            except Exception:
                pass
        elif sline.startswith("⏹ Trạng thái:"):
            try:
                status_text = sline.split(":", 1)[1].strip()
                _ui_set(status_var, f"⏹ {status_text}")
            except Exception:
                pass
        elif sline.startswith("⛔ Trạng thái:"):
            try:
                status_text = sline.split(":", 1)[1].strip()
                _ui_set(status_var, f"⛔ {status_text}")
            except Exception:
                pass
        # Cập nhật hệ số - nhiều mẫu
        if "hệ số hiện tại:" in low:
            try:
                # Tách an toàn không phụ thuộc hoa/thường
                marker = "hệ số hiện tại:"
                idx = low.rfind(marker)
                part = line[idx + len(marker):].strip() if idx >= 0 else line
                amount_txt = part.split("VND")[0].strip()
                level_part = part.split("VND")[-1].strip().strip("()").replace("Level", "").strip()
                _ui_set(bet_var, f"🎯 Hệ số: {amount_txt} VND {f'({level_part})' if level_part else ''}")
            except Exception:
                pass
        # Mẫu: "🎯 Lớn (1000) - 2025..." hoặc "🎯 Nhỏ (2000) - ..."
        if "🎯" in line and "(" in line and ")" in line:
            try:
                amt = line.split("(", 1)[1].split(")", 1)[0].strip()
                if amt:
                    _ui_set(bet_var, f"🎯 Hệ số: {amt} VND")
            except Exception:
                pass
        # Mẫu: "Tăng hệ số lên 34,000 VND (Level 6/6)"
        if "tăng hệ số lên" in low and "vnd" in low:
            try:
                part = line.split("tăng hệ số lên")[-1]
                amount_txt = part.split("VND")[0].strip(": ").strip()
                level_part = ""
                if "(" in part and ")" in part:
                    level_part = part.split("(", 1)[1].split(")", 1)[0].replace("Level", "").strip()
                _ui_set(bet_var, f"🎯 Hệ số: {amount_txt} VND {f'({level_part})' if level_part else ''}")
            except Exception:
                pass
        # Mẫu: "Reset về hệ số 1 (1,000)"
        if "reset về hệ số" in low:
            try:
                if "(" in line and ")" in line:
                    amt = line.split("(", 1)[1].split(")", 1)[0].strip()
                    _ui_set(bet_var, f"🎯 Hệ số: {amt} VND")
            except Exception:
                pass

        # Cập nhật lợi nhuận
        if "💰 money:" in low and "lợi nhuận:" in low:
            try:
                profit_txt = line.split("Lợi Nhuận:")[-1].strip()
                _ui_set(profit_var, f"💰 Lợi nhuận: {profit_txt}")
            except Exception:
                pass
        # Hỗ trợ mẫu tối giản: "💰 Lợi nhuận: +xxx VND"
        if line.strip().startswith("💰 Lợi nhuận:"):
            try:
                val = line.split(":",1)[1].strip()
                if val:
                    _ui_set(profit_var, f"💰 Lợi nhuận: {val}")
            except Exception:
                pass

        # Cập nhật dashboard thắng/thua - chấp nhận cả thường/hoa
        if ("🟢" in line and ("thắng" in low or "thắng!" in low)) or ("kết quả:" in low and "thắng" in low):
            Them_Lich_Su_Thang_Thua(1)
        elif ("🔴" in line and ("thua" in low or "thua!" in low)) or ("kết quả:" in low and "thua" in low):
            Them_Lich_Su_Thang_Thua(0)

    # Chỉ hiển thị các dòng cần thiết trong nhật ký GUI
    def _should_show_in_log(line: str) -> bool:
        line = (line or "").strip()
        if not line:
            return False
        prefixes = (
            "💰 Số tiền hiện tại:",
            "⬆️ Đánh ",
            "⬇️ Đánh ",
            "kỳ số (",
            "kỳ sổ (",
            "🔄 Bắt đầu phương pháp:",
            "🟢 Kết quả:",
            "🔴 Kết quả:",
            "💳 Số dư:",
            "💰 Lợi nhuận:",
            "📈 Lợi nhuận cuối cùng:",
        )
        return line.startswith(prefixes)

    def Luong_Doc_Log(proc: subprocess.Popen):
        nonlocal bot_running, bot_proc
        try:
            for raw in iter(proc.stdout.readline, ""):
                if not raw:
                    break
                line = raw.rstrip()
                # Cập nhật UI theo nội dung
                Phan_Tich_Log_Va_Cap_Nhat_GUI(line)
                # Chỉ ghi vào hộp nhật ký các dòng quan trọng
                if _should_show_in_log(line):
                    Them_Nhat_Ky(line)
        except Exception as e:
            Them_Nhat_Ky(f"⚠️ Lỗi đọc log: {e}")
            _ui_set(status_var, "⛔ Bot dừng (lỗi)")
        finally:
            with proc_lock:
                bot_running = False
                try:
                    if bot_proc is proc:
                        bot_proc = None
                except Exception:
                    pass
            _ui_set(status_var, "⏹ Bot dừng")

    def Bat_Dau_Bot():
        nonlocal bot_proc, bot_running
        with proc_lock:
            if bot_running:
                return
            try:
                # Chạy ở chế độ unbuffered để đảm bảo log hiện ngay lập tức
                cmd = [sys.executable, "-u", os.path.abspath(__file__), "--worker"]
                bot_proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    bufsize=1,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=dict(os.environ, PYTHONUNBUFFERED="1"),
                )
                bot_running = True
                _ui_set(status_var, "▶️ Đang chạy")
                Them_Nhat_Ky("🚀 Bắt đầu bot ")
                t = threading.Thread(target=Luong_Doc_Log, args=(bot_proc,), daemon=True)
                t.start()
            except Exception as e:
                Them_Nhat_Ky(f"❌ Không thể khởi động bot: {e}")
                status_var.set("❌ Lỗi khởi động")

    def Dung_Bot():
        nonlocal bot_proc, bot_running
        with proc_lock:
            if not bot_running or bot_proc is None:
                return
            try:
                bot_proc.terminate()
            except Exception:
                try:
                    bot_proc.kill()
                except Exception:
                    pass
            # Đợi tiến trình dừng hẳn để tránh treo nền
            try:
                bot_proc.wait(timeout=5)
            except Exception:
                try:
                    bot_proc.kill()
                except Exception:
                    pass
            Them_Nhat_Ky("⏹ Yêu cầu dừng bot")
            bot_running = False
            bot_proc = None
            status_var.set("⏹ Đã dừng")

    btn_start = ctk.CTkButton(ctrl_frame, text="⏵ Start", width=BTN_WIDTH, font=BTN_FONT, command=Bat_Dau_Bot)
    btn_pause = ctk.CTkButton(ctrl_frame, text="⏸ Pause", width=BTN_WIDTH, font=BTN_FONT, state="disabled")
    btn_resume = ctk.CTkButton(ctrl_frame, text="⏵ Resume", width=BTN_WIDTH, font=BTN_FONT, state="disabled")
    btn_stop = ctk.CTkButton(ctrl_frame, text="⏹ Stop", width=BTN_WIDTH, font=BTN_FONT, command=Dung_Bot)
    btn_log = ctk.CTkButton(ctrl_frame, text="📂 Log", width=BTN_WIDTH, font=BTN_FONT, command=Mo_Thu_Muc_Log)
    def Dong_Chuong_Trinh_An_Toan():
        nonlocal bot_proc, bot_running
        # Thử dừng bot nếu đang chạy
        try:
            with proc_lock:
                proc = bot_proc
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
                # Chờ tối đa 5 giây cho tiến trình kết thúc
                try:
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            with proc_lock:
                bot_running = False
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    btn_exit = ctk.CTkButton(ctrl_frame, text="✘ Thoát", width=BTN_WIDTH, font=BTN_FONT, fg_color="#b22222", hover_color="#d33", command=Dong_Chuong_Trinh_An_Toan)

    btn_start.grid(row=0, column=0, padx=2, pady=3, sticky="ew")
    btn_pause.grid(row=0, column=1, padx=2, pady=3, sticky="ew")
    btn_resume.grid(row=0, column=2, padx=2, pady=3, sticky="ew")
    btn_stop.grid(row=1, column=0, padx=2, pady=3, sticky="ew")
    btn_log.grid(row=1, column=1, padx=2, pady=3, sticky="ew")
    btn_exit.grid(row=1, column=2, padx=2, pady=3, sticky="ew")

    # Đảm bảo đóng cửa sổ cũng dừng subprocess
    try:
        root.protocol("WM_DELETE_WINDOW", Dong_Chuong_Trinh_An_Toan)
    except Exception:
        pass

    # Tab 2: Cài đặt
    tab_settings = tabview.add("🫠 Cài đặt")

    # Ô cấu hình nâng cao: đổi viền giống các khối khác
    section_advanced = ctk.CTkFrame(tab_settings, fg_color="#181a1b", corner_radius=6, border_width=1, border_color="#1aafff")
    section_advanced.pack(fill='x', padx=12, pady=(12,8))
    ctk.CTkLabel(section_advanced, text="🫠 Cấu hình", font=("Arial", 11, "bold"), text_color="#1aafff").pack(anchor='w', pady=(8,4), padx=12)

    ctk.CTkLabel(section_advanced, text="Dãy hệ số cược (phân cách phẩy):", font=("Arial", 11), text_color="#d3d7de").pack(anchor='w', pady=(2,1), padx=12)
    entry_levels = ctk.CTkEntry(section_advanced, font=("Arial",11), fg_color="#181a1b", text_color="#d3d7de", border_color="#1aafff", border_width=1)
    entry_levels.insert(0, ",".join(map(str, BET_LEVELS)))
    entry_levels.pack(fill='x', padx=12, pady=(0,8))

    # Telegram (hiển thị, auto-save)
    section_tele = ctk.CTkFrame(tab_settings, fg_color="#181a1b", corner_radius=6, border_width=1, border_color="#1aafff")
    section_tele.pack(fill='x', padx=12, pady=(0,8))
    ctk.CTkLabel(section_tele, text="📱 Thông báo Telegram", font=("Arial", 11, "bold"), text_color="#1aafff").pack(anchor='w', pady=(8,8), padx=12)

    tele_cfg_path = "telegram_config.json"
    tele_cfg = {}
    try:
        if os.path.exists(tele_cfg_path):
            with open(tele_cfg_path, "r", encoding="utf-8") as f:
                tele_cfg = json.load(f) or {}
    except Exception:
        tele_cfg = {}

    # Định nghĩa trước để dùng làm callback cho các widget bên dưới
    def Tu_Dong_Luu_Cau_Hinh_Telegram(*_):
        try:
            new_cfg = {
                "bot_token": entry_token.get().strip(),
                "chat_id": entry_chat.get().strip(),
                "enabled": bool(tele_enabled_var.get()),
                "notify_on_start": bool(var_on_start.get()),
                "notify_on_stop": bool(var_on_stop.get()),
                "notify_on_win": bool(var_on_win.get()),
                "notify_on_lose": bool(var_on_lose.get()),
                "notify_on_error": bool(var_on_error.get()),
                "notify_balance_updates": bool(var_on_balance.get()),
                "notify_bet_changes": bool(var_on_betchg.get()),
            }
            with open(tele_cfg_path, "w", encoding="utf-8") as f:
                json.dump(new_cfg, f, ensure_ascii=False, indent=4)
            Them_Nhat_Ky("💾 Đã tự động lưu Telegram config")
        except Exception as e:
            Them_Nhat_Ky(f"⚠️ Không thể lưu Telegram config: {e}")

    # Bật/tắt và các tùy chọn
    opts_row1 = ctk.CTkFrame(section_tele, fg_color="transparent"); opts_row1.pack(fill='x', padx=12, pady=(0,4))
    import tkinter as tk  # ensure available
    tele_enabled_var = tk.BooleanVar(value=bool(tele_cfg.get("enabled", False)))
    sw_enabled = ctk.CTkSwitch(opts_row1, text="Bật thông báo", variable=tele_enabled_var, onvalue=True, offvalue=False, command=Tu_Dong_Luu_Cau_Hinh_Telegram)
    sw_enabled.pack(side="left")

    # Tuỳ chọn chi tiết (mỗi mục xuống dòng)
    var_on_start = tk.BooleanVar(value=bool(tele_cfg.get("notify_on_start", True)))
    var_on_stop = tk.BooleanVar(value=bool(tele_cfg.get("notify_on_stop", True)))
    var_on_win = tk.BooleanVar(value=bool(tele_cfg.get("notify_on_win", True)))
    var_on_lose = tk.BooleanVar(value=bool(tele_cfg.get("notify_on_lose", True)))
    var_on_error = tk.BooleanVar(value=bool(tele_cfg.get("notify_on_error", True)))
    var_on_balance = tk.BooleanVar(value=bool(tele_cfg.get("notify_balance_updates", True)))
    var_on_betchg = tk.BooleanVar(value=bool(tele_cfg.get("notify_bet_changes", True)))

    opts_col = ctk.CTkFrame(section_tele, fg_color="transparent"); opts_col.pack(fill='x', padx=12, pady=(2,8))
    ctk.CTkCheckBox(opts_col, text="Khởi động", variable=var_on_start, command=Tu_Dong_Luu_Cau_Hinh_Telegram).pack(anchor='w', pady=2)
    ctk.CTkCheckBox(opts_col, text="Dừng", variable=var_on_stop, command=Tu_Dong_Luu_Cau_Hinh_Telegram).pack(anchor='w', pady=2)
    ctk.CTkCheckBox(opts_col, text="Thắng", variable=var_on_win, command=Tu_Dong_Luu_Cau_Hinh_Telegram).pack(anchor='w', pady=2)
    ctk.CTkCheckBox(opts_col, text="Thua", variable=var_on_lose, command=Tu_Dong_Luu_Cau_Hinh_Telegram).pack(anchor='w', pady=2)
    ctk.CTkCheckBox(opts_col, text="Lỗi", variable=var_on_error, command=Tu_Dong_Luu_Cau_Hinh_Telegram).pack(anchor='w', pady=2)
    ctk.CTkCheckBox(opts_col, text="Cập nhật số dư", variable=var_on_balance, command=Tu_Dong_Luu_Cau_Hinh_Telegram).pack(anchor='w', pady=2)
    ctk.CTkCheckBox(opts_col, text="Thay đổi hệ số", variable=var_on_betchg, command=Tu_Dong_Luu_Cau_Hinh_Telegram).pack(anchor='w', pady=2)

    row_token = ctk.CTkFrame(section_tele, fg_color="transparent"); row_token.pack(fill='x', padx=12, pady=(0,4))
    ctk.CTkLabel(row_token, text="Bot Token:", width=100, anchor="w", font=("Arial", 12), text_color="#d3d7de").pack(side="left")
    entry_token = ctk.CTkEntry(row_token, width=260, font=("Arial",12), fg_color="#181a1b", text_color="#d3d7de", border_color="#1aafff", border_width=2, show="*")
    entry_token.insert(0, tele_cfg.get("bot_token", ""))
    entry_token.pack(side="left", padx=(8,0))

    row_chat = ctk.CTkFrame(section_tele, fg_color="transparent"); row_chat.pack(fill='x', padx=12, pady=(0,6))
    ctk.CTkLabel(row_chat, text="Chat ID:", width=100, anchor="w", font=("Arial", 12), text_color="#d3d7de").pack(side="left")
    entry_chat = ctk.CTkEntry(row_chat, width=260, font=("Arial",12), fg_color="#181a1b", text_color="#d3d7de", border_color="#1aafff", border_width=2)
    entry_chat.insert(0, tele_cfg.get("chat_id", ""))
    entry_chat.pack(side="left", padx=(8,0))

    def Tu_Dong_Luu_Day_He_So(*_):
        s = entry_levels.get().strip()
        try:
            levels = [int(x.strip()) for x in s.split(',') if x.strip()]
            if levels:
                data = {}
                if os.path.exists(DEFAULT_CONFIG):
                    try:
                        with open(DEFAULT_CONFIG, "r", encoding="utf-8") as f:
                            data = json.load(f) or {}
                    except Exception:
                        data = {}
                data["BET_LEVELS"] = levels
                with open(DEFAULT_CONFIG, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=4)
                Them_Nhat_Ky("💾 Đã lưu dãy hệ số vào config.json")
        except Exception as e:
            Them_Nhat_Ky(f"⚠️ Không thể lưu dãy hệ số: {e}")

    entry_levels.bind("<KeyRelease>", Tu_Dong_Luu_Day_He_So)
    entry_levels.bind("<FocusOut>", Tu_Dong_Luu_Day_He_So)

    # (định nghĩa Tu_Dong_Luu_Cau_Hinh_Telegram đã được dời lên trên)

    entry_token.bind("<KeyRelease>", Tu_Dong_Luu_Cau_Hinh_Telegram)
    entry_token.bind("<FocusOut>", Tu_Dong_Luu_Cau_Hinh_Telegram)
    entry_chat.bind("<KeyRelease>", Tu_Dong_Luu_Cau_Hinh_Telegram)
    entry_chat.bind("<FocusOut>", Tu_Dong_Luu_Cau_Hinh_Telegram)

    def Kiem_Tra_Ket_Noi_Telegram():
        bot_token = entry_token.get().strip()
        chat_id = entry_chat.get().strip()
        if not bot_token or not chat_id:
            Them_Nhat_Ky("⚠️ Nhập Bot Token và Chat ID trước khi test")
            return
        Them_Nhat_Ky("🧪 Test Telegram (đơn giản)...")
        def _t():
            import requests
            try:
                url = f"https://api.telegram.org/bot{bot_token}/getMe"
                r = requests.get(url, timeout=15)
                ok = r.ok and (r.json().get("ok") is True)
                Them_Nhat_Ky("✅ Test Telegram thành công" if ok else "❌ Test Telegram thất bại")
            except Exception as e:
                Them_Nhat_Ky(f"❌ Test Telegram lỗi: {e}")
        threading.Thread(target=_t, daemon=True).start()

    tele_btns = ctk.CTkFrame(section_tele, fg_color="transparent"); tele_btns.pack(pady=4)
    btn_test_tele = ctk.CTkButton(tele_btns, text="🧪 Test Telegram", width=120, font=("Arial", 12), fg_color="#0066cc", hover_color="#0052a3", command=Kiem_Tra_Ket_Noi_Telegram)
    btn_test_tele.pack(side="left", padx=5)

    root.mainloop()

if __name__ == "__main__":
    if "--worker" in sys.argv:
        try:
            # Ẩn bớt log rườm rà trên console trong worker (trừ khi --debug)
            if "--debug" not in sys.argv:
                try:
                    # Chuẩn bị file log theo ngày
                    os.makedirs("logs", exist_ok=True)
                    _logfile_path = os.path.join(
                        "logs", f"winluck_bot_{datetime.now().strftime('%Y%m%d')}.log"
                    )
                    _fh = open(_logfile_path, "a", encoding="utf-8", errors="replace")
                except Exception:
                    _fh = None
                try:
                    sys.stdout = _FilteredWriter(sys.stdout, _should_emit_console, logfile_handle=_fh)
                    sys.stderr = _FilteredWriter(sys.stderr, _should_emit_console, logfile_handle=_fh)
                except Exception:
                    pass
            Chay_Bot_Chinh()
        except KeyboardInterrupt:
            print("\n\n⚠️ Người dùng đã dừng chương trình")
            try:
                print("⏹ Trạng thái: Bot dừng")
            except Exception:
                pass
        except Exception as e:
            print(f"\n❌ Lỗi không mong muốn: {e}")
            import traceback
            traceback.print_exc()
            try:
                print("⛔ Trạng thái: Bot dừng (lỗi)")
            except Exception:
                pass
    else:
        Chay_Giao_Dien_Chinh()
