"""查詢執行緒的取消與有限重試；不關閉 HTTPS 憑證驗證。"""
from contextlib import contextmanager
from contextvars import ContextVar
import time
import urllib.parse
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


# 聯絡信箱只提供給要求查詢者識別的服務；其他主機（iTunes、封面圖片主機、Discogs 等）只看到程式名稱與版本。
CONTACT_HOSTS = ('musicbrainz.org', 'gnudb.org')


def contact_allowed(url):
    host = (urllib.parse.urlsplit(str(url)).hostname or '').lower()
    return any(host == allowed or host.endswith('.' + allowed) for allowed in CONTACT_HOSTS)


def user_agent(url=''):
    contact = (load_settings().get('metadata_contact') or UA_CONTACT) if contact_allowed(url) else ''
    return f'{UA_APP}/{UA_VER}' + (f' ({contact})' if contact else '')


def get(url, **kwargs):
    kwargs.setdefault('headers', {'User-Agent': user_agent(url)})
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
