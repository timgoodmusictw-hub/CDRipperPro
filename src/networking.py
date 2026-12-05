"""查詢執行緒的取消與有限重試；不關閉 HTTPS 憑證驗證。"""
from contextlib import contextmanager
from contextvars import ContextVar
import time
import requests
from config import UA_APP, UA_VER, UA_CONTACT
from utils import load_settings

_cancelled = ContextVar('metadata_cancelled', default=None)


def check_cancelled():
    event = _cancelled.get()
    if event is not None and event.is_set(): raise InterruptedError('已取消資訊查詢')


def wait(seconds):
    """可被「停止」中斷的等待；在查詢執行緒外則一般休眠。"""
    if seconds <= 0: return
    event = _cancelled.get()
    if event is None: time.sleep(seconds)
    elif event.wait(seconds): check_cancelled()


@contextmanager
def query_context(event):
    token = _cancelled.set(event)
    try:
        check_cancelled()
        yield
        check_cancelled()
    finally:
        _cancelled.reset(token)


def get(url, **kwargs):
    contact = load_settings().get('metadata_contact') or UA_CONTACT
    kwargs.setdefault('headers', {'User-Agent': f'{UA_APP}/{UA_VER}' + (f' ({contact})' if contact else '')})
    event = _cancelled.get()
    for attempt in range(2 if event is not None else 1):
        check_cancelled()
        try:
            response = requests.get(url, **kwargs)
        except requests.exceptions.SSLError:
            raise
        except (requests.Timeout, requests.ConnectionError):
            if attempt or event is None: raise
            if event.wait(0.5): check_cancelled()
            continue
        try: check_cancelled()
        except InterruptedError:
            response.close()
            raise
        if event is not None and not attempt and response.status_code in (429, 502, 503, 504):
            response.close()
            try: delay = min(max(float(response.headers.get('Retry-After', 1)), 0.5), 5)
            except (ValueError, TypeError): delay = 1
            if event.wait(delay): check_cancelled()
            continue
        return response
