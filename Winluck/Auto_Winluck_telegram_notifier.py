import logging
import threading
import queue
import time
from typing import Optional, Optional as _Optional

try:
    from telegram_notifier import telegram_notifier
except Exception as e:
    logging.warning(f"Telegram notifier not available: {e}")
    telegram_notifier = None  # type: ignore

# Cache readiness to avoid re-testing every send
_READY = False
_TESTED = False

# Background sender state
_MSG_Q: "queue.Queue[str]" = queue.Queue(maxsize=100)
_WORKER: _Optional[threading.Thread] = None
_STOP = False


def _worker_loop() -> None:
    global _STOP
    while not _STOP:
        try:
            try:
                msg = _MSG_Q.get(timeout=0.5)
            except queue.Empty:
                continue
            if telegram_notifier is None:
                continue
            try:
                telegram_notifier.send_message(msg)
            except Exception as e:
                logging.debug(f"Telegram async send failed: {e}")
            finally:
                # tiny pause to avoid burst
                time.sleep(0.05)
        except Exception:
            # never crash the worker
            time.sleep(0.2)


def _ensure_worker_started() -> None:
    global _WORKER
    if _WORKER is not None and _WORKER.is_alive():
        return
    t = threading.Thread(target=_worker_loop, name="tele-notify-worker", daemon=True)
    _WORKER = t
    t.start()


def ensure_ready() -> bool:
    """Ensure telegram is enabled and connection tested once."""
    global _READY, _TESTED
    if telegram_notifier is None:
        return False
    if _READY:
        return True
    try:
        # Chỉ kiểm tra cấu hình cục bộ, KHÔNG gọi API test kết nối để tránh chậm
        config = getattr(telegram_notifier, "config", {}) or {}
        enabled = bool(config.get("enabled", False))
        if not enabled:
            return False
        bot_token = config.get("bot_token")
        chat_id = config.get("chat_id")
        if (
            not bot_token
            or not chat_id
            or bot_token == "YOUR_BOT_TOKEN_HERE"
            or chat_id == "YOUR_CHAT_ID_HERE"
        ):
            return False
        # Đánh dấu sẵn sàng mà không test mạng
        _READY = True
        _TESTED = True
        _ensure_worker_started()
        return True
    except Exception as e:
        logging.debug(f"ensure_ready() failed: {e}")
        return False


def _config() -> dict:
    try:
        return dict(getattr(telegram_notifier, "config", {}) or {})
    except Exception:
        return {}


def _flag(name: str, default: bool = True) -> bool:
    cfg = _config()
    try:
        return bool(cfg.get(name, default))
    except Exception:
        return default


def send_async(text: str) -> None:
    """Queue a message to send in background (non-blocking)."""
    try:
        if telegram_notifier is None:
            return
        if not ensure_ready():
            return
        _ensure_worker_started()
        try:
            _MSG_Q.put_nowait(text)
        except queue.Full:
            # Drop oldest to make room, then enqueue
            try:
                _ = _MSG_Q.get_nowait()
            except Exception:
                pass
            try:
                _MSG_Q.put_nowait(text)
            except Exception:
                pass
    except Exception as e:
        logging.debug(f"Skip telegram enqueue (reason: {e})")


def _send(text: str) -> None:
    """Internal helper: use async queue to avoid blocking UI."""
    send_async(text)


def shutdown_background() -> None:
    """Signal the async worker to stop (optional)."""
    global _STOP
    _STOP = True
    # best-effort drain; thread is daemon so no hard join required


def format_amount(amount: Optional[int]) -> str:
    if amount is None:
        return "0"
    return f"{amount:,d}"


def notify_bot_started(current_balance: Optional[int]) -> None:
    if not _flag("notify_on_start", True):
        return
    lines = [
        "🤖 BOT WINLUCK KHỞI ĐỘNG",
    ]
    if current_balance is not None:
        lines.append(f"💰 Số tiền hiện tại: {format_amount(current_balance)} VND")
    _send("\n".join(lines))


def notify_bet_action(action: str, bet_amount: int, period_number: Optional[str] = None) -> None:
    # action: "LON" or "NHO"
    if not _flag("notify_bet_changes", True):
        return
    emoji = "⬆️" if action == "LON" else "⬇️"
    text_action = "LỚN" if action == "LON" else "NHỎ"
    lines = [
        f"{emoji} Đánh {text_action} ({format_amount(bet_amount)})",
    ]
    if period_number:
        lines.append(f"kỳ sổ ({period_number})")
    _send("\n".join(lines))


def notify_method_start(method_name: str, majority: str) -> None:
    # majority: 'L' or 'N'
    if not _flag("notify_bet_changes", True):
        return
    lines = [
        f"🔄 Bắt đầu phương pháp: {method_name} (majority: {majority})",
    ]
    _send("\n".join(lines))


def notify_result_win(balance: Optional[int], profit: Optional[int], reset_amount: int = 1000) -> None:
    if not _flag("notify_on_win", True):
        return
    lines = [
        "🟢 Kết quả: THẮNG",
    ]
    if balance is not None:
        lines.append(f"💳 Số dư: {format_amount(balance)} VND")
    if profit is not None:
        lines.append(f"💰 Lợi nhuận: {profit:+,d} VND")
    lines.append(f"🔄 Reset hệ số về: {format_amount(reset_amount)} VND")
    _send("\n".join(lines))


def notify_result_lose(balance: Optional[int], profit: Optional[int]) -> None:
    if not _flag("notify_on_lose", True):
        return
    lines = [
        "🔴 Kết quả: THUA",
    ]
    if balance is not None:
        lines.append(f"💳 Số dư: {format_amount(balance)} VND")
    if profit is not None:
        lines.append(f"💰 Lợi nhuận: {profit:+,d} VND")
    _send("\n".join(lines))


def notify_bot_stopped(final_profit: Optional[int]) -> None:
    if not _flag("notify_on_stop", True):
        return
    lines = [
        "🤖 BOT WINLUCK ĐÃ DỪNG",
    ]
    if final_profit is not None:
        lines.append(f"📈 Lợi nhuận cuối cùng: {final_profit:+,d} VND")
    _send("\n".join(lines))
