"""
Automation helpers for the Windows WINLUCK application.
Provides utilities to interact with the native desktop app using pywinauto/Win32 APIs.
"""
import logging
import time
from typing import Any, Dict, Optional, Union

try:
    from pywinauto import Application
    from pywinauto.findwindows import ElementNotFoundError, WindowNotFoundError  # type: ignore
    from pywinauto.base_wrapper import BaseWrapper  # type: ignore
    from pywinauto.controls.uia_controls import EditWrapper, ButtonWrapper  # type: ignore
    from pywinauto.keyboard import send_keys  # type: ignore
    # Hit-test UIA tại 1 điểm trên màn hình (nếu khả dụng)
    try:  # type: ignore
        from pywinauto.uia_element_info import UIAElementInfo  # type: ignore
        UIA_HITTEST_AVAILABLE = True
    except Exception:
        UIAElementInfo = None  # type: ignore
        UIA_HITTEST_AVAILABLE = False
    PYWINAUTO_AVAILABLE = True
except ImportError:
    Application = None
    ElementNotFoundError = WindowNotFoundError = BaseWrapper = EditWrapper = ButtonWrapper = None
    send_keys = None
    UIAElementInfo = None  # type: ignore
    UIA_HITTEST_AVAILABLE = False
    PYWINAUTO_AVAILABLE = False
    logging.warning("⚠️ pywinauto chưa được cài đặt. Cài đặt: pip install pywinauto")

try:
    import win32gui  # type: ignore
    import win32con  # type: ignore
    import win32api  # type: ignore
    WIN32_AVAILABLE = True
except ImportError:
    win32gui = None
    win32con = None
    win32api = None
    WIN32_AVAILABLE = False


ControlHint = Union[str, int, Dict[str, Any], None]


class WinluckApp:
    """Wrapper để tương tác với ứng dụng WINLUCK (desktop)."""

    def __init__(self, window_title: Optional[str] = None, process_name: Optional[str] = None, hwnd: Optional[int] = None) -> None:
        self.window_title = window_title or "WINLUCK"
        self.process_name = process_name
        self._app: Optional[Application] = None
        self._window: Optional[BaseWrapper] = None
        self._hwnd: Optional[int] = hwnd  # Cho phép set HWND trực tiếp

    # ------------------------------------------------------------------
    # Connection helpers
    # ------------------------------------------------------------------
    def connect(self) -> bool:
        """Kết nối tới ứng dụng Winluck đang chạy."""
        if self._window and self._window.exists():
            return True

        # Nếu đã có HWND, thử kết nối trực tiếp
        if self._hwnd and WIN32_AVAILABLE:
            try:
                import win32gui
                if win32gui.IsWindow(self._hwnd):
                    # Thử kết nối pywinauto bằng handle
                    if PYWINAUTO_AVAILABLE:
                        try:
                            self._app = Application(backend="uia")  # type: ignore[arg-type]
                            self._window = self._app.connect(handle=self._hwnd).window()
                            self._cache_hwnd()
                            logging.info("✅ Đã kết nối WINLUCK qua HWND")
                            return True
                        except Exception:
                            pass
                    # Nếu pywinauto không được, ít nhất đã có HWND
                    logging.info("✅ Đã có HWND, có thể dùng Win32 API")
                    return True
            except Exception:
                pass

        if PYWINAUTO_AVAILABLE:
            try:
                self._app = Application(backend="uia")  # type: ignore[arg-type]

                # Ưu tiên tìm theo tiêu đề
                try:
                    # Nếu window_title bắt đầu bằng "Mini app", tìm bắt đầu bằng "Mini app"
                    if self.window_title.lower().startswith("mini app"):
                        # Tìm tất cả cửa sổ bắt đầu bằng "Mini app"
                        try:
                            # Kết nối vào bất kỳ process có top window khớp regex
                            self._app.connect(title_re="^Mini app.*")
                            windows = self._app.windows()
                            if windows:
                                # Lọc đúng cửa sổ có title bắt đầu bằng "Mini app"
                                mini_windows = []
                                for w in windows:
                                    try:
                                        t = w.window_text()
                                    except Exception:
                                        t = ""
                                    if t and t.lower().startswith("mini app"):
                                        mini_windows.append((w, t))
                                # Ưu tiên cửa sổ có "winluck" trong title
                                for w, t in mini_windows:
                                    if 'winluck' in t.lower():
                                        self._window = w
                                        self.window_title = t
                                        self._cache_hwnd()
                                        logging.info(f"✅ Đã kết nối WINLUCK qua title (bắt đầu bằng 'Mini app'): {t}")
                                        return True
                                # Nếu có cửa sổ 'Mini app' nhưng không chứa 'winluck', lấy cái đầu tiên
                                if mini_windows:
                                    self._window, t = mini_windows[0]
                                    self.window_title = t
                                    self._cache_hwnd()
                                    logging.info(f"✅ Đã kết nối Mini app qua title: {t}")
                                    return True
                                # Không có cửa sổ top-level 'Mini app' trong process → thử Win32 API quét toàn cục
                                logging.debug("Không thấy top-level 'Mini app' trong process, thử Win32 API")
                                if WIN32_AVAILABLE and self._find_window_by_win32():
                                    return True
                        except Exception as e:
                            logging.debug(f"Không tìm được bằng regex: {e}")
                    
                    # Nếu yêu cầu 'Mini app', tránh fallback lỏng lẻo có thể bám vào Telegram
                    if not self.window_title.lower().startswith("mini app"):
                        # Thử tìm theo title (regex tự do do người dùng truyền vào)
                        self._app.connect(title_re=self.window_title)
                        self._window = self._app.top_window()
                        self._cache_hwnd()
                        logging.info("✅ Đã kết nối WINLUCK qua title")
                        return True
                except (ElementNotFoundError, WindowNotFoundError):
                    pass

                # Thử tìm theo tên process
                if self.process_name:
                    try:
                        self._app.connect(path=self.process_name)
                        self._window = self._app.top_window()
                        self._cache_hwnd()
                        logging.info("✅ Đã kết nối WINLUCK qua process")
                        return True
                    except (ElementNotFoundError, WindowNotFoundError):
                        pass
            except Exception as exc:  # pragma: no cover - defensive logging
                logging.error(f"❌ Lỗi kết nối pywinauto: {exc}")

        # Fallback: tìm window qua Win32 API
        if WIN32_AVAILABLE and self._find_window_by_win32():
            logging.info("✅ Đã tìm thấy WINLUCK bằng Win32")
            return True

        logging.error("❌ Không tìm thấy ứng dụng WINLUCK đang chạy")
        return False

    def _find_window_by_win32(self) -> bool:
        if not WIN32_AVAILABLE:
            return False

        results = []

        def _enum_handler(hwnd: int, _extra: Any) -> None:
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if title:
                    # Nếu window_title bắt đầu bằng "Mini app", tìm cửa sổ bắt đầu bằng "Mini app"
                    if self.window_title.lower().startswith("mini app"):
                        if title.lower().startswith("mini app"):
                            results.append((hwnd, title))
                    # Hoặc tìm theo title chính xác/nằm trong
                    elif self.window_title.lower() in title.lower():
                        results.append((hwnd, title))

        win32gui.EnumWindows(_enum_handler, None)
        if results:
            # Ưu tiên cửa sổ có "winluck" trong title (nếu có)
            for hwnd, title in results:
                if 'winluck' in title.lower():
                    self._hwnd = hwnd
                    self.window_title = title  # Cập nhật title chính xác
                    logging.info(f"✅ Tìm thấy cửa sổ WINLUCK: {title}")
                    return True
            
            # Nếu không có winluck, lấy cửa sổ đầu tiên
            self._hwnd = results[0][0]
            self.window_title = results[0][1]  # Cập nhật title chính xác
            logging.info(f"✅ Tìm thấy cửa sổ Mini app: {self.window_title}")
            return True
        return False

    def _cache_hwnd(self) -> None:
        if self._window is not None:
            try:
                self._hwnd = self._window.handle  # type: ignore[attr-defined]
            except Exception:
                self._hwnd = None

    # ------------------------------------------------------------------
    # Window helpers
    # ------------------------------------------------------------------
    def refresh_window(self) -> None:
        if self._app is None:
            return
        try:
            # Ưu tiên làm mới theo handle đã cache để không bị nhảy sang cửa sổ khác
            if self._hwnd and PYWINAUTO_AVAILABLE:
                try:
                    self._window = self._app.window(handle=self._hwnd)  # type: ignore[attr-defined]
                    return
                except Exception:
                    pass
            # Fallback: top_window (ít ưu tiên vì có thể là console/cửa sổ khác)
            self._window = self._app.top_window()
        except Exception:
            pass

    def focus_window(self) -> bool:
        """Đưa window Winluck ra foreground."""
        try:
            if self._window is not None:
                self._window.set_focus()
                return True
        except Exception:
            pass

        if self._hwnd and WIN32_AVAILABLE:
            try:
                win32gui.ShowWindow(self._hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(self._hwnd)
                return True
            except Exception:
                return False
        return False

    # ------------------------------------------------------------------
    # Control helpers
    # ------------------------------------------------------------------
    def click_button(self, hint: ControlHint, fallback_text: Optional[str] = None) -> bool:
        """Click button dựa trên hint hoặc fallback text."""
        ctrl = self._resolve_control(hint, "Button") or self._resolve_control(fallback_text, "Button")
        if not ctrl:
            logging.warning(f"⚠️ Không tìm thấy button: {hint or fallback_text}")
            return False
        try:
            ctrl.click_input()
            return True
        except Exception as exc:
            logging.error(f"❌ Lỗi click button {hint or fallback_text}: {exc}")
            return False

    def click_at_coordinates(self, x: int, y: int, relative_to_window: bool = True) -> bool:
        """
        Click vào tọa độ cụ thể trong cửa sổ.
        Sử dụng click vật lý nhanh: di chuyển chuột, click, rồi trả về vị trí cũ ngay lập tức.
        
        Args:
            x: Tọa độ X (pixel)
            y: Tọa độ Y (pixel)
            relative_to_window: True nếu x, y là tọa độ tương đối trong cửa sổ, 
                               False nếu là tọa độ tuyệt đối màn hình
        
        Returns:
            True nếu click thành công, False nếu lỗi
        """
        if not WIN32_AVAILABLE:
            logging.warning("⚠️ Win32 API không khả dụng, không thể click tại tọa độ")
            return False
        
        try:
            hwnd = None
            if self._hwnd:
                hwnd = self._hwnd
            elif self._window:
                try:
                    hwnd = self._window.handle
                except:
                    pass
            
            if not hwnd:
                logging.warning("⚠️ Không có HWND để click tại tọa độ")
                return False
            
            # Focus window trước
            try:
                win32gui.SetForegroundWindow(hwnd)
                time.sleep(0.1)
            except:
                pass
            
            # Lấy tọa độ màn hình
            if relative_to_window:
                screen_point = win32gui.ClientToScreen(hwnd, (x, y))
                screen_x, screen_y = screen_point
            else:
                screen_x, screen_y = x, y
            
            # Lưu vị trí chuột hiện tại
            try:
                old_pos = win32api.GetCursorPos()
            except:
                old_pos = None
            
            # Di chuyển đến vị trí và click
            win32api.SetCursorPos((screen_x, screen_y))
            time.sleep(0.001)  # Đợi rất ngắn
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            time.sleep(0.01)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            
            # Trả về vị trí cũ ngay lập tức
            if old_pos:
                try:
                    win32api.SetCursorPos(old_pos)
                except:
                    pass
            
            # logging.info(f"✅ Đã click tại tọa độ ({x}, {y}) trong cửa sổ (screen: {screen_x}, {screen_y}) - đã trả về vị trí chuột cũ")
            return True
                
        except Exception as exc:
            logging.error(f"❌ Lỗi khi click tại tọa độ ({x}, {y}): {exc}")
            import traceback
            logging.debug(traceback.format_exc())
            return False
    

    def list_buttons_with_text(self, search_text: str = None, case_sensitive: bool = False) -> list:
        """
        Liệt kê tất cả buttons/controls có text (hoặc chứa search_text nếu có).
        
        Args:
            search_text: Text cần tìm (None để liệt kê tất cả)
            case_sensitive: True nếu phân biệt hoa thường, False nếu không
        
        Returns:
            List of dict với keys: 'text', 'coordinates', 'control_type'
        """
        if self._window is None:
            return []
        
        try:
            self.refresh_window()
        except Exception:
            pass
        
        buttons_list = []
        
        try:
            all_controls = self._window.descendants()
            
            for ctrl in all_controls:
                try:
                    ctrl_text = ctrl.window_text()
                    if ctrl_text and ctrl_text.strip():
                        # Nếu có search_text, kiểm tra xem có khớp không
                        if search_text:
                            if case_sensitive:
                                match = search_text in ctrl_text
                            else:
                                match = search_text.lower() in ctrl_text.lower()
                            if not match:
                                continue
                        
                        # Lấy tọa độ
                        try:
                            rect = ctrl.rectangle()
                            center_x = (rect.left + rect.right) // 2
                            center_y = (rect.top + rect.bottom) // 2
                            
                            window_rect = self._window.rectangle()
                            rel_x = center_x - window_rect.left
                            rel_y = center_y - window_rect.top
                            
                            # Lấy control type
                            try:
                                ctrl_type = ctrl.element_info.control_type
                            except:
                                ctrl_type = "Unknown"
                            
                            # Lấy automation_id
                            automation_id = None
                            try:
                                automation_id = ctrl.element_info.automation_id
                                if not automation_id or automation_id.strip() == '':
                                    automation_id = None
                            except:
                                pass
                            
                            buttons_list.append({
                                'text': ctrl_text,
                                'coordinates': (rel_x, rel_y),
                                'control_type': ctrl_type,
                                'automation_id': automation_id
                            })
                        except Exception:
                            continue
                except Exception:
                    continue
            
        except Exception as exc:
            logging.error(f"❌ Lỗi khi liệt kê buttons: {exc}")
        
        return buttons_list

    def get_control_at_coordinates(self, x: int, y: int, relative_to_window: bool = True) -> Optional[dict]:
        """
        Lấy thông tin control tại tọa độ cụ thể.
        
        Args:
            x: Tọa độ X
            y: Tọa độ Y
            relative_to_window: True nếu tọa độ là tương đối trong cửa sổ, False nếu là tọa độ màn hình
        
        Returns:
            Dict với thông tin control: 'text', 'control_type', 'coordinates', 'rectangle', 'control'
            hoặc None nếu không tìm thấy control tại tọa độ đó
        """
        if self._window is None:
            return None
        
        # Giữ nguyên cửa sổ gốc để hệ tọa độ nhất quán với nơi đã liệt kê buttons
        base_window = self._window
        if base_window is None:
            return None
        
        try:
            # Chuyển đổi tọa độ nếu cần
            if relative_to_window:
                window_rect = base_window.rectangle()
                screen_x = window_rect.left + x
                screen_y = window_rect.top + y
            else:
                screen_x = x
                screen_y = y
                window_rect = base_window.rectangle()
            
            # Lấy tất cả controls
            all_controls = base_window.descendants()
            
            # Tìm control có chứa tọa độ này (ưu tiên control nhỏ nhất/z-order cao nhất)
            matching_controls = []
            
            # Cho phép sai số nhỏ do làm tròn DPI/scale
            MARGIN = 10
            for ctrl in all_controls:
                try:
                    rect = ctrl.rectangle()
                    # Kiểm tra xem tọa độ có nằm trong rectangle (nới biên MARGIN)
                    if (rect.left - MARGIN) <= screen_x <= (rect.right + MARGIN) and \
                       (rect.top - MARGIN) <= screen_y <= (rect.bottom + MARGIN):
                        # Tính diện tích của control (ưu tiên control nhỏ hơn)
                        area = (rect.right - rect.left) * (rect.bottom - rect.top)
                        matching_controls.append((ctrl, rect, area))
                except Exception:
                    continue
            
            # Sắp xếp theo diện tích (control nhỏ nhất trước - thường là control trên cùng)
            if matching_controls:
                matching_controls.sort(key=lambda x: x[2])  # Sort by area
                
                # Lấy control đầu tiên (nhỏ nhất)
                ctrl, rect, area = matching_controls[0]
                
                try:
                    # Lấy text
                    ctrl_text = ctrl.window_text()
                    if ctrl_text is None:
                        ctrl_text = ""
                    
                    # Lấy control type
                    try:
                        ctrl_type = ctrl.element_info.control_type
                    except:
                        ctrl_type = "Unknown"
                    
                    # Lấy automation_id
                    automation_id = None
                    try:
                        automation_id = ctrl.element_info.automation_id
                        if not automation_id or automation_id.strip() == '':
                            automation_id = None
                    except:
                        pass
                    
                    # Tính tọa độ tương đối trong cửa sổ
                    rel_x = rect.left - window_rect.left
                    rel_y = rect.top - window_rect.top
                    center_x = (rect.left + rect.right) // 2 - window_rect.left
                    center_y = (rect.top + rect.bottom) // 2 - window_rect.top
                    
                    # Lấy thông tin rectangle (relative)
                    rel_rect = {
                        'left': rel_x,
                        'top': rel_y,
                        'right': rect.right - window_rect.left,
                        'bottom': rect.bottom - window_rect.top,
                        'width': rect.right - rect.left,
                        'height': rect.bottom - rect.top
                    }
                    
                    result = {
                        'text': ctrl_text,
                        'control_type': ctrl_type,
                        'automation_id': automation_id,
                        'coordinates': (center_x, center_y),  # Center coordinates
                        'click_coordinates': (x, y),  # Tọa độ click
                        'rectangle': rel_rect,
                        'area': area,
                        'num_overlapping': len(matching_controls)  # Số controls chồng lên nhau
                    }
                    
                    # logging.info(f"✅ Tìm thấy control tại ({x}, {y}): '{ctrl_text}' ({ctrl_type})")
                    return result
                    
                except Exception as e:
                    logging.debug(f"Không thể lấy thông tin control: {e}")
                    return None
            
            # Không tìm thấy control nào bằng duyệt descendants -> thử UIA hit-test tại điểm màn hình
            try:
                if UIA_HITTEST_AVAILABLE:
                    elem = UIAElementInfo.from_point((screen_x, screen_y))  # type: ignore[attr-defined]
                    if elem is not None:
                        # Lấy bounding rectangle từ UIA element
                        try:
                            erect = elem.rectangle
                            if erect is not None:
                                rel_rect = {
                                    'left': max(0, erect.left - window_rect.left),
                                    'top': max(0, erect.top - window_rect.top),
                                    'right': max(0, erect.right - window_rect.left),
                                    'bottom': max(0, erect.bottom - window_rect.top),
                                    'width': max(0, erect.right - erect.left),
                                    'height': max(0, erect.bottom - erect.top),
                                }
                                center_x = (erect.left + erect.right) // 2 - window_rect.left
                                center_y = (erect.top + erect.bottom) // 2 - window_rect.top
                            else:
                                # Fallback nếu không có rect
                                rel_rect = {
                                    'left': 0,
                                    'top': 0,
                                    'right': 0,
                                    'bottom': 0,
                                    'width': 0,
                                    'height': 0,
                                }
                                center_x = x
                                center_y = y
                        except Exception:
                            rel_rect = {
                                'left': 0,
                                'top': 0,
                                'right': 0,
                                'bottom': 0,
                                'width': 0,
                                'height': 0,
                            }
                            center_x = x
                            center_y = y

                        # Lấy thông tin khác từ element
                        try:
                            ctrl_type = str(getattr(elem, 'control_type', '') or 'Unknown')
                        except Exception:
                            ctrl_type = 'Unknown'
                        try:
                            automation_id = getattr(elem, 'automation_id', None)
                            if not automation_id or str(automation_id).strip() == '':
                                automation_id = None
                        except Exception:
                            automation_id = None
                        try:
                            name = getattr(elem, 'name', '') or ''
                        except Exception:
                            name = ''

                        result = {
                            'text': name,
                            'control_type': ctrl_type,
                            'automation_id': automation_id,
                            'coordinates': (center_x, center_y),
                            'click_coordinates': (x, y),
                            'rectangle': rel_rect,
                            'area': rel_rect['width'] * rel_rect['height'] if rel_rect['width'] and rel_rect['height'] else 0,
                            'num_overlapping': 1,
                        }
                        logging.info("✅ UIA hit-test đã trả về phần tử tại điểm được chỉ định")
                        return result
            except Exception:
                pass

            # Nếu vẫn không có, thử nới lỏng: tìm control gần nhất (theo khoảng cách đến center rect)
            try:
                if all_controls:
                    def _dist_to_rect(px: int, py: int, r) -> int:
                        try:
                            cx = (r.left + r.right) // 2
                            cy = (r.top + r.bottom) // 2
                            return abs(px - cx) + abs(py - cy)
                        except Exception:
                            return 10**9

                    nearest = []
                    for ctrl in all_controls:
                        try:
                            r = ctrl.rectangle()
                            d = _dist_to_rect(screen_x, screen_y, r)
                            nearest.append((d, ctrl, r))
                        except Exception:
                            continue
                    if nearest:
                        nearest.sort(key=lambda t: t[0])
                        d, ctrl, rect = nearest[0]
                        if d <= 60:  # nới bán kính để chống lệch DPI/scale
                            rel_rect = {
                                'left': rect.left - window_rect.left,
                                'top': rect.top - window_rect.top,
                                'right': rect.right - window_rect.left,
                                'bottom': rect.bottom - window_rect.top,
                                'width': rect.right - rect.left,
                                'height': rect.bottom - rect.top,
                            }
                            try:
                                ctrl_type = ctrl.element_info.control_type
                            except Exception:
                                ctrl_type = 'Unknown'
                            try:
                                automation_id = ctrl.element_info.automation_id
                                if not automation_id or automation_id.strip() == '':
                                    automation_id = None
                            except Exception:
                                automation_id = None
                            name = ''
                            try:
                                name = ctrl.window_text() or ''
                            except Exception:
                                pass
                            center_x = (rect.left + rect.right) // 2 - window_rect.left
                            center_y = (rect.top + rect.bottom) // 2 - window_rect.top
                            result = {
                                'text': name,
                                'control_type': ctrl_type,
                                'automation_id': automation_id,
                                'coordinates': (center_x, center_y),
                                'click_coordinates': (x, y),
                                'rectangle': rel_rect,
                                'area': rel_rect['width'] * rel_rect['height'],
                                'num_overlapping': 1,
                            }
                            logging.info("✅ Chọn control gần nhất vì không có control bao phủ điểm")
                            return result
            except Exception:
                pass

            logging.warning(f"⚠️ Không tìm thấy control nào tại tọa độ ({x}, {y})")
            return None
            
        except Exception as exc:
            logging.error(f"❌ Lỗi khi lấy thông tin control tại ({x}, {y}): {exc}")
            return None

    def get_button_coordinates(self, text: str, case_sensitive: bool = False, exact_match: bool = True) -> Optional[tuple]:
        """
        Tìm tọa độ của button/control theo text.
        
        Args:
            text: Text của button cần tìm (ví dụ: "Lớn", "Nhỏ", "0")
            case_sensitive: True nếu phân biệt hoa thường, False nếu không
            exact_match: True để tìm text chính xác (không chỉ chứa text), False để tìm text chứa trong
        
        Returns:
            Tuple (x, y) là tọa độ tương đối trong cửa sổ, hoặc None nếu không tìm thấy
        """
        if self._window is None:
            return None
        
        try:
            self.refresh_window()
        except Exception:
            pass
        
        try:
            # Tìm trong tất cả controls
            all_controls = self._window.descendants()
            
            # Ưu tiên: tìm exact match trước
            exact_matches = []
            partial_matches = []
            
            for ctrl in all_controls:
                try:
                    ctrl_text = ctrl.window_text()
                    if ctrl_text and ctrl_text.strip():
                        # Loại bỏ button "Thu nhỏ", "Phóng đại", "Đóng" khi tìm "Nhỏ"
                        if not case_sensitive and text.lower() == "nhỏ":
                            if "thu nhỏ" in ctrl_text.lower() or "phóng đại" in ctrl_text.lower() or "đóng" in ctrl_text.lower():
                                continue
                        
                        # So sánh text
                        if case_sensitive:
                            exact = text == ctrl_text
                            partial = text in ctrl_text
                        else:
                            exact = text.lower() == ctrl_text.lower().strip()
                            partial = text.lower() in ctrl_text.lower()
                        
                        if exact:
                            exact_matches.append((ctrl, ctrl_text))
                        elif partial and not exact_match:
                            partial_matches.append((ctrl, ctrl_text))
                        
                except Exception:
                    continue
            
            # Ưu tiên exact match
            for ctrl, ctrl_text in exact_matches:
                try:
                    rect = ctrl.rectangle()
                    center_x = (rect.left + rect.right) // 2
                    center_y = (rect.top + rect.bottom) // 2
                    
                    window_rect = self._window.rectangle()
                    rel_x = center_x - window_rect.left
                    rel_y = center_y - window_rect.top
                    
                    logging.info(f"✅ Tìm thấy button chính xác '{ctrl_text}' tại tọa độ ({rel_x}, {rel_y})")
                    return (rel_x, rel_y)
                except Exception as e:
                    logging.debug(f"Không thể lấy tọa độ của control '{ctrl_text}': {e}")
                    continue
            
            # Nếu không có exact match và cho phép partial match
            if not exact_match:
                for ctrl, ctrl_text in partial_matches:
                    try:
                        rect = ctrl.rectangle()
                        center_x = (rect.left + rect.right) // 2
                        center_y = (rect.top + rect.bottom) // 2
                        
                        window_rect = self._window.rectangle()
                        rel_x = center_x - window_rect.left
                        rel_y = center_y - window_rect.top
                        
                        logging.info(f"✅ Tìm thấy button '{ctrl_text}' (chứa '{text}') tại tọa độ ({rel_x}, {rel_y})")
                        return (rel_x, rel_y)
                    except Exception as e:
                        logging.debug(f"Không thể lấy tọa độ của control '{ctrl_text}': {e}")
                        continue
            
            # Nếu không tìm thấy, liệt kê các buttons có text chứa từ khóa
            if exact_match:
                logging.warning(f"⚠️ Không tìm thấy button có text chính xác '{text}'")
                # Liệt kê các buttons có text chứa từ khóa để debug
                similar = []
                for ctrl in all_controls:
                    try:
                        ctrl_text = ctrl.window_text()
                        if ctrl_text and text.lower() in ctrl_text.lower():
                            similar.append(ctrl_text)
                    except:
                        pass
                if similar:
                    logging.info(f"💡 Tìm thấy {len(similar)} buttons có text chứa '{text}': {similar[:5]}...")
            else:
                logging.warning(f"⚠️ Không tìm thấy button có text chứa '{text}'")
            
            return None
            
        except Exception as exc:
            logging.error(f"❌ Lỗi khi tìm tọa độ button '{text}': {exc}")
            return None

    def click_button_by_text(self, text: str, case_sensitive: bool = False) -> bool:
        """
        Tìm và click button/control theo text hiển thị.
        Tìm trong tất cả controls (Button, Text, CustomControl, etc.) vì Mini app có thể dùng webview.
        
        Args:
            text: Text của button cần tìm (ví dụ: "Lớn", "LỚN", "Nhỏ", "NHỎ")
            case_sensitive: True nếu phân biệt hoa thường, False nếu không
        
        Returns:
            True nếu click thành công, False nếu không tìm thấy hoặc lỗi
        """
        if self._window is None:
            logging.warning("⚠️ Window chưa được kết nối")
            return False
        
        try:
            self.refresh_window()
        except Exception:
            pass
        
        try:
            # Bước 1: Tìm trong tất cả buttons trước (ưu tiên)
            buttons = self._window.descendants(control_type="Button")
            logging.info(f"🔍 Tìm thấy {len(buttons)} button controls")
            
            # Tìm button có text khớp
            for btn in buttons:
                try:
                    btn_text = btn.window_text()
                    if btn_text:
                        # Loại bỏ button "Thu nhỏ" khi tìm "Nhỏ"
                        if not case_sensitive and text.lower() == "nhỏ":
                            if "thu nhỏ" in btn_text.lower() or "phóng đại" in btn_text.lower() or "đóng" in btn_text.lower():
                                continue
                        
                        # So sánh text
                        if case_sensitive:
                            match = text in btn_text
                        else:
                            match = text.lower() in btn_text.lower()
                        
                        if match:
                            logging.info(f"✅ Tìm thấy button: '{btn_text}' (khớp với '{text}')")
                            # Ưu tiên click bằng tọa độ (click nhanh)
                            try:
                                rect = btn.rectangle()
                                center_x = (rect.left + rect.right) // 2
                                center_y = (rect.top + rect.bottom) // 2
                                # Lấy tọa độ tương đối trong cửa sổ
                                window_rect = self._window.rectangle()
                                rel_x = center_x - window_rect.left
                                rel_y = center_y - window_rect.top
                                # Click bằng tọa độ (click nhanh)
                                if self.click_at_coordinates(rel_x, rel_y, relative_to_window=True):
                                    logging.info(f"✅ Đã click button bằng tọa độ (click nhanh): '{btn_text}' tại ({rel_x}, {rel_y})")
                                    return True
                            except Exception as e_coord:
                                logging.debug(f"Không thể click bằng tọa độ: {e_coord}")
                            
                            # Fallback: thử click_input (có thể di chuyển chuột)
                            try:
                                btn.click_input()
                                logging.info(f"✅ Đã click button: '{btn_text}'")
                                return True
                            except Exception as e:
                                logging.warning(f"⚠️ Không thể click button '{btn_text}': {e}")
                                # Thử cách khác: dùng invoke
                                try:
                                    btn.invoke()
                                    logging.info(f"✅ Đã click button bằng invoke: '{btn_text}'")
                                    return True
                                except Exception as e2:
                                    logging.error(f"❌ Lỗi click button '{btn_text}': {e2}")
                                    continue
                except Exception:
                    continue
            
            # Bước 2: Nếu không tìm thấy trong buttons, tìm trong TẤT CẢ controls
            # (vì Mini app có thể dùng webview với các control type khác)
            logging.info("🔍 Không tìm thấy trong buttons, tìm trong tất cả controls...")
            all_controls = self._window.descendants()
            logging.info(f"🔍 Tìm thấy tổng cộng {len(all_controls)} controls")
            
            # Tìm control có text khớp (có thể là Text, CustomControl, etc.)
            for ctrl in all_controls:
                try:
                    ctrl_text = ctrl.window_text()
                    if ctrl_text:
                        # Loại bỏ button "Thu nhỏ", "Phóng đại", "Đóng" khi tìm "Nhỏ"
                        if not case_sensitive and text.lower() == "nhỏ":
                            if "thu nhỏ" in ctrl_text.lower() or "phóng đại" in ctrl_text.lower() or "đóng" in ctrl_text.lower():
                                continue
                        
                        # So sánh text
                        if case_sensitive:
                            match = text in ctrl_text
                        else:
                            match = text.lower() in ctrl_text.lower()
                        
                        if match:
                            logging.info(f"✅ Tìm thấy control: '{ctrl_text}' (khớp với '{text}')")
                            # Thử click vào control này
                            try:
                                ctrl.click_input()
                                logging.info(f"✅ Đã click control: '{ctrl_text}'")
                                return True
                            except Exception as e:
                                logging.warning(f"⚠️ Không thể click control '{ctrl_text}': {e}")
                                # Thử click vào parent nếu control này không clickable
                                try:
                                    parent = ctrl.parent()
                                    if parent:
                                        # Click vào vị trí của control trong parent
                                        rect = ctrl.rectangle()
                                        center_x = (rect.left + rect.right) // 2
                                        center_y = (rect.top + rect.bottom) // 2
                                        parent.click_input(coords=(center_x, center_y))
                                        logging.info(f"✅ Đã click vào parent tại vị trí control: '{ctrl_text}'")
                                        return True
                                except Exception as e2:
                                    logging.warning(f"⚠️ Không thể click parent: {e2}")
                                    continue
                except Exception:
                    continue
            
            # Bước 3: Tìm bằng name/automation_id trong tất cả controls
            for ctrl in all_controls:
                try:
                    name = ctrl.element_info.name
                    if name:
                        # Loại bỏ button "Thu nhỏ", "Phóng đại", "Đóng" khi tìm "Nhỏ"
                        if not case_sensitive and text.lower() == "nhỏ":
                            if "thu nhỏ" in name.lower() or "phóng đại" in name.lower() or "đóng" in name.lower():
                                continue
                        
                        if case_sensitive:
                            match = text in name
                        else:
                            match = text.lower() in name.lower()
                        
                        if match:
                            logging.info(f"✅ Tìm thấy control bằng name: '{name}'")
                            try:
                                ctrl.click_input()
                                logging.info(f"✅ Đã click control: '{name}'")
                                return True
                            except Exception as e:
                                logging.warning(f"⚠️ Không thể click control '{name}': {e}")
                                continue
                except Exception:
                    continue
            
            logging.warning(f"⚠️ Không tìm thấy control có text/name chứa '{text}'")
            logging.info("💡 Gợi ý: Có thể control nằm trong webview, cần dùng screen coordinates")
            return False
            
        except Exception as exc:
            logging.error(f"❌ Lỗi khi tìm/click control theo text '{text}': {exc}")
            import traceback
            logging.debug(traceback.format_exc())
            return False

    def set_edit_text(self, hint: ControlHint, text: Any) -> bool:
        """Nhập text vào Edit control."""
        ctrl = self._resolve_control(hint, "Edit")
        if ctrl is None:
            ctrl = self._resolve_control(None, "Edit")  # fallback: edit đầu tiên
        if ctrl is None:
            logging.warning("⚠️ Không tìm thấy ô nhập số tiền trong ứng dụng")
            return False

        try:
            ctrl.set_focus()
        except Exception:
            pass

        text_str = str(text)
        try:
            # UIA backend hỗ trợ set_edit_text
            ctrl.set_edit_text(text_str)  # type: ignore[attr-defined]
        except Exception:
            try:
                ctrl.type_keys("^a{BACKSPACE}")  # type: ignore[attr-defined]
                time.sleep(0.05)
                ctrl.type_keys(text_str, with_spaces=True)  # type: ignore[attr-defined]
            except Exception:
                if send_keys is not None:
                    send_keys("^a{BACKSPACE}")
                    send_keys(text_str)
                else:
                    logging.error("❌ Không thể nhập text vào ô số tiền")
                    return False
        return True

    def _resolve_control(self, hint: ControlHint, control_type: str) -> Optional[BaseWrapper]:
        if self._window is None:
            return None

        try:
            self.refresh_window()
        except Exception:
            pass

        if hint is None:
            # Lấy control đầu tiên theo loại
            try:
                return self._window.descendants(control_type=control_type)[0]
            except Exception:
                return None

        if isinstance(hint, int):
            try:
                elems = self._window.descendants(control_type=control_type)
                if 0 <= hint < len(elems):
                    return elems[hint]
            except Exception:
                return None

        if isinstance(hint, dict):
            search_kwargs = {"control_type": control_type}
            if "automation_id" in hint:
                search_kwargs["automation_id"] = hint["automation_id"]
            if "title" in hint:
                search_kwargs["title"] = hint["title"]
            if "name" in hint:
                search_kwargs["best_match"] = hint["name"]
            if "found_index" in hint:
                search_kwargs["found_index"] = hint["found_index"]

            try:
                return self._window.child_window(**search_kwargs)  # type: ignore[arg-type]
            except Exception:
                # Fallback sang tìm kiếm rộng
                hint_value = hint.get("title") or hint.get("name") or hint.get("automation_id")
                return self._search_by_text(hint_value, control_type)

        if isinstance(hint, str):
            return self._search_by_text(hint, control_type)

        return None

    # ------------------------------------------------------------------
    # Advanced queries for scanning tools
    # ------------------------------------------------------------------
    def list_controls_near(self, x: int, y: int, *, relative_to_window: bool = True, radius: int = 80, limit: int = 5) -> list:
        """Liệt kê các control gần một tọa độ nhất.

        Trả về danh sách dict gồm: text, control_type, automation_id, rectangle (relative),
        coordinates (center, relative), distance.
        """
        if self._window is None:
            return []

        base_window = self._window
        try:
            window_rect = base_window.rectangle()
        except Exception:
            return []

        # Tọa độ màn hình tương ứng điểm vào
        if relative_to_window:
            screen_x = window_rect.left + x
            screen_y = window_rect.top + y
        else:
            screen_x = x
            screen_y = y

        try:
            controls = base_window.descendants()
        except Exception:
            return []

        out = []
        for ctrl in controls:
            try:
                r = ctrl.rectangle()
                cx = (r.left + r.right) // 2
                cy = (r.top + r.bottom) // 2
                # Euclid approx (no sqrt) for speed
                dist = (cx - screen_x) * (cx - screen_x) + (cy - screen_y) * (cy - screen_y)
                # Quick radius filter (compare squared distances)
                if radius is not None and radius > 0:
                    r2 = radius * radius
                    if dist > r2:
                        continue

                try:
                    ctrl_type = ctrl.element_info.control_type
                except Exception:
                    ctrl_type = "Unknown"
                try:
                    auto_id = ctrl.element_info.automation_id
                    if not auto_id or str(auto_id).strip() == "":
                        auto_id = None
                except Exception:
                    auto_id = None
                try:
                    text = ctrl.window_text() or ""
                except Exception:
                    text = ""

                item = {
                    "text": text,
                    "control_type": ctrl_type,
                    "automation_id": auto_id,
                    "rectangle": {
                        "left": r.left - window_rect.left,
                        "top": r.top - window_rect.top,
                        "right": r.right - window_rect.left,
                        "bottom": r.bottom - window_rect.top,
                        "width": r.right - r.left,
                        "height": r.bottom - r.top,
                    },
                    "coordinates": (cx - window_rect.left, cy - window_rect.top),
                    "distance": dist,
                }
                out.append(item)
            except Exception:
                continue

        out.sort(key=lambda d: d.get("distance", 10**12))
        if limit and limit > 0:
            out = out[:limit]
        return out

    def find_controls_by_text(self, text: str, *, case_sensitive: bool = False, exact: bool = False, limit: int = 20) -> list:
        """Tìm control theo text (exact hoặc contains)."""
        if self._window is None:
            return []
        base_window = self._window
        try:
            window_rect = base_window.rectangle()
            controls = base_window.descendants()
        except Exception:
            return []

        q = text if case_sensitive else text.lower()
        res = []
        for ctrl in controls:
            try:
                t = ctrl.window_text() or ""
                c = t if case_sensitive else t.lower()
                ok = (c == q) if exact else (q in c)
                if not ok:
                    continue
                r = ctrl.rectangle()
                cx = (r.left + r.right) // 2 - window_rect.left
                cy = (r.top + r.bottom) // 2 - window_rect.top
                try:
                    ctrl_type = ctrl.element_info.control_type
                except Exception:
                    ctrl_type = "Unknown"
                try:
                    auto_id = ctrl.element_info.automation_id
                    if not auto_id or str(auto_id).strip() == "":
                        auto_id = None
                except Exception:
                    auto_id = None
                res.append({
                    "text": t,
                    "control_type": ctrl_type,
                    "automation_id": auto_id,
                    "coordinates": (cx, cy),
                    "rectangle": {
                        "left": r.left - window_rect.left,
                        "top": r.top - window_rect.top,
                        "right": r.right - window_rect.left,
                        "bottom": r.bottom - window_rect.top,
                        "width": r.right - r.left,
                        "height": r.bottom - r.top,
                    },
                })
                if len(res) >= limit:
                    break
            except Exception:
                continue
        return res

    def find_controls_by_automation_id(self, automation_id: str, *, limit: int = 20) -> list:
        """Tìm control theo Automation ID."""
        if self._window is None:
            return []
        base_window = self._window
        try:
            window_rect = base_window.rectangle()
            controls = base_window.descendants()
        except Exception:
            return []

        res = []
        for ctrl in controls:
            try:
                aid = None
                try:
                    aid = ctrl.element_info.automation_id
                except Exception:
                    pass
                if not aid or str(aid).strip() == "":
                    continue
                if str(aid) != automation_id:
                    continue
                r = ctrl.rectangle()
                cx = (r.left + r.right) // 2 - window_rect.left
                cy = (r.top + r.bottom) // 2 - window_rect.top
                try:
                    ctrl_type = ctrl.element_info.control_type
                except Exception:
                    ctrl_type = "Unknown"
                t = ""
                try:
                    t = ctrl.window_text() or ""
                except Exception:
                    pass
                res.append({
                    "text": t,
                    "control_type": ctrl_type,
                    "automation_id": aid,
                    "coordinates": (cx, cy),
                    "rectangle": {
                        "left": r.left - window_rect.left,
                        "top": r.top - window_rect.top,
                        "right": r.right - window_rect.left,
                        "bottom": r.bottom - window_rect.top,
                        "width": r.right - r.left,
                        "height": r.bottom - r.top,
                    },
                })
                if len(res) >= limit:
                    break
            except Exception:
                continue
        return res

    def _search_by_text(self, text: Optional[str], control_type: str) -> Optional[BaseWrapper]:
        if not text:
            return None
        try:
            lowered = text.lower()
            for ctrl in self._window.descendants(control_type=control_type):
                try:
                    ctrl_text = ctrl.window_text().lower()
                    if lowered in ctrl_text:
                        return ctrl
                except Exception:
                    pass

                try:
                    name = ctrl.element_info.name
                    if name and lowered in name.lower():
                        return ctrl
                except Exception:
                    pass
        except Exception:
            return None
        return None


# ----------------------------------------------------------------------
# Singleton helpers
# ----------------------------------------------------------------------

_APP_INSTANCE: Optional[WinluckApp] = None


def get_app_instance(window_title: Optional[str] = None, process_name: Optional[str] = None, hwnd: Optional[int] = None) -> Optional[WinluckApp]:
    """Lấy instance singleton cho WinluckApp."""
    global _APP_INSTANCE

    if not PYWINAUTO_AVAILABLE and not WIN32_AVAILABLE:
        logging.error("❌ Không có thư viện nào để tự động hóa ứng dụng Windows")
        return None

    if _APP_INSTANCE is None:
        _APP_INSTANCE = WinluckApp(window_title=window_title, process_name=process_name, hwnd=hwnd)
        if not _APP_INSTANCE.connect():
            _APP_INSTANCE = None
            return None
    else:
        # Đảm bảo window vẫn còn tồn tại
        if not _APP_INSTANCE.connect():
            return None

    return _APP_INSTANCE


def reset_app_instance() -> None:
    """Reset singleton (khi app đóng hoặc thay đổi cấu hình)."""
    global _APP_INSTANCE
    _APP_INSTANCE = None
