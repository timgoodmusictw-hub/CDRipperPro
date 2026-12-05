"""Discogs 曲風查詢：以官方 API 搜尋專輯，取得大類（Genre）與細分風格（Style）。

- Discogs 的搜尋必須驗證，使用者需提供個人 token（discogs.com › 設定 › 開發者）。
- token 只放在 Authorization 標頭，不會出現在網址或日誌中。
- 每次查詢最多 3 次請求，並與其他查詢一樣可取消、有逾時；每秒最多 1 次，遠低於官方每分鐘 60 次的限制。
- 結果僅作為曲風建議，畫面上註明資料來源為 Discogs。
"""
import difflib
import re
import threading
import time
import unicodedata
import urllib.parse

from config import UA_APP, UA_VER
from networking import check_cancelled, get as http_get, wait as cancellable_wait
from secret_store import protect, unprotect
from utils import load_settings, save_settings

API_ROOT = 'https://api.discogs.com'
WEB_ROOT = 'https://www.discogs.com'
TOKEN_PAGE = 'https://www.discogs.com/settings/developers'
GENRE_MODES = {'style': '風格優先（例：Shoegaze）', 'genre': '只用大類（例：Rock）', 'both': '大類＋風格（例：Rock; Shoegaze）'}
VARIOUS = {'various', 'various artists', 'va', 'v a', 'v.a.', '群星', '合輯', 'オムニバス'}
MATCH_THRESHOLD = 0.72


class DiscogsError(Exception):
    pass


def normalize(text):
    """比對用：全形轉半形、去除括號內註記與標點、轉小寫。"""
    text = unicodedata.normalize('NFKC', str(text or '')).casefold()
    text = re.sub(r'\s*[\(\[][^)\]]*(edition|remaster|deluxe|bonus|版|盤)[^)\]]*[\)\]]', '', text)
    text = re.sub(r'\s*\(\d+\)$', '', text)  # Discogs 同名演出者編號，例如「Cure (2)」
    return re.sub(r'[\W_]+', ' ', text).strip()


def discogs_artist(artist):
    """合輯在 Discogs 一律標為「Various」。"""
    artist = str(artist or '').strip()
    if normalize(artist) in {normalize(v) for v in VARIOUS}:
        return 'Various'
    return '' if artist in ('Unknown', 'Unknown Artist') else artist


def similarity(left, right):
    left, right = normalize(left), normalize(right)
    if not left or not right: return 0.0
    if left == right: return 1.0
    return difflib.SequenceMatcher(None, left, right).ratio()


def split_title(title):
    """搜尋結果的 title 是「演出者 - 專輯」。"""
    artist, separator, album = str(title or '').partition(' - ')
    return (artist, album) if separator else ('', artist)


def release_url(item):
    """只產生 https://www.discogs.com/ 底下的網址；API 回傳異常的路徑時改用版本編號。"""
    uri = str(item.get('uri') or '')
    if re.fullmatch(r'/[A-Za-z0-9/_.%~-]{1,300}', uri) and '//' not in uri and '..' not in uri:
        return WEB_ROOT + uri
    release_id = item.get('id')
    return f'{WEB_ROOT}/release/{release_id}' if isinstance(release_id, int) and release_id > 0 else WEB_ROOT


def is_discogs_url(url):
    parts = urllib.parse.urlsplit(str(url))
    return parts.scheme == 'https' and parts.hostname == 'www.discogs.com' and not parts.username and not parts.password


def format_genre(genres, styles, mode='style'):
    genres, styles = list(genres or []), list(styles or [])
    if mode == 'genre':
        return genres[0] if genres else (styles[0] if styles else '')
    if mode == 'both':
        return '; '.join(dict.fromkeys(genres[:1] + styles[:1]))
    return styles[0] if styles else (genres[0] if genres else '')


class DiscogsClient:
    _lock = threading.Lock()
    _next_slot = 0.0
    TIMEOUT = (5, 12)

    def __init__(self, token, contact=''):
        token = str(token or '').strip()
        if not token: raise DiscogsError('尚未設定 Discogs 個人 token')
        self._token = token
        # 聯絡信箱只提供給 MusicBrainz／GnuDB；Discogs 只看到程式名稱與版本（contact 參數保留相容，不再使用）。
        self.user_agent = f'{UA_APP}/{UA_VER}'

    def __repr__(self):  # 避免 token 出現在除錯輸出
        return '<DiscogsClient>'

    @classmethod
    def _throttle(cls):
        with cls._lock:
            now = time.monotonic()
            slot = max(now, cls._next_slot)
            cls._next_slot = slot + 1.0
        cancellable_wait(slot - now)

    def _get(self, path, params=None):
        check_cancelled()
        self._throttle()
        headers = {'User-Agent': self.user_agent, 'Authorization': f'Discogs token={self._token}',
                   'Accept': 'application/vnd.discogs.v2.discogs+json'}
        response = http_get(f'{API_ROOT}{path}', params=params or {}, headers=headers, timeout=self.TIMEOUT)
        try:
            if response.status_code == 401:
                raise DiscogsError('Discogs 拒絕這個 token（401），請到「工具 › Discogs 設定…」重新輸入')
            if response.status_code == 429:
                raise DiscogsError('Discogs 查詢次數暫時達到上限，請稍候一分鐘再試')
            if response.status_code >= 400:
                raise DiscogsError(f'Discogs 回應錯誤（HTTP {response.status_code}）')
            return response.json()
        finally:
            response.close()

    def identity(self):
        """測試 token：回傳 Discogs 使用者名稱。"""
        return self._get('/oauth/identity').get('username', '')

    def search(self, artist='', album='', catno='', barcode='', year=''):
        """依條碼、目錄號、演出者＋專輯名稱依序搜尋，回傳依相似度排序的版本清單。"""
        artist, album = discogs_artist(artist), str(album or '').strip()
        if album in ('Unknown', 'Unknown Album'): album = ''
        if not (album or catno or barcode):
            raise DiscogsError('需要專輯名稱、目錄號或條碼才能查詢 Discogs')
        queries = []
        if barcode: queries.append(dict(barcode=barcode))
        if catno: queries.append(dict(catno=catno.split(',')[0].strip()))
        if album: queries.append(dict(release_title=album, **({'artist': artist} if artist else {})))
        if album and artist: queries.append(dict(q=f'{artist} {album}'))
        found = {}
        for query in queries[:3]:
            data = self._get('/database/search', dict(type='release', per_page=25, **query))
            for item in data.get('results', []):
                match = self._match(item, artist, album, catno, barcode, year)
                if match['id'] not in found or found[match['id']]['score'] < match['score']:
                    found[match['id']] = match
            if any(m['score'] >= .9 for m in found.values()):
                break  # 已有非常吻合的版本，不再多查
        return sorted(found.values(), key=lambda m: m['score'], reverse=True)

    @staticmethod
    def _match(item, artist, album, catno, barcode, year):
        item_artist, item_album = split_title(item.get('title'))
        score = .65 * similarity(album, item_album) if album else 0
        if artist:
            score += .25 * (1.0 if artist == 'Various' and normalize(item_artist) == 'various' else similarity(artist, item_artist))
        else:
            score += .1
        if catno and normalize(catno.split(',')[0]) == normalize(item.get('catno')):
            score += .35
        if barcode and any(re.sub(r'\D', '', str(b)) == re.sub(r'\D', '', barcode) for b in item.get('barcode', [])):
            score += .5
        formats = [str(f) for f in item.get('format', [])]
        if 'CD' in formats: score += .05
        if year and str(item.get('year', '')) == str(year)[:4]: score += .05
        return dict(id=item.get('id'), artist=item_artist, album=item_album, year=str(item.get('year') or ''),
                    country=item.get('country', ''), catno=item.get('catno', ''), formats=formats,
                    label=', '.join(item.get('label', [])[:2]), genres=list(item.get('genre', [])),
                    styles=list(item.get('style', [])), url=release_url(item),
                    score=round(min(score, 1.0), 3))

    def lookup(self, artist='', album='', catno='', barcode='', year='', mode='style'):
        """回傳 dict(best, matches, suggestions)；找不到吻合版本時 best 為 None。"""
        matches = self.search(artist, album, catno, barcode, year)
        good = [m for m in matches if m['score'] >= MATCH_THRESHOLD and (m['genres'] or m['styles'])]
        return dict(best=good[0] if good else None, matches=matches[:10], suggestions=suggestions(good, mode))


def suggestions(matches, mode='style'):
    """依吻合度加權彙整多個版本的曲風；第一個是依設定格式組好的建議值。"""
    weights = {}
    for match in matches:
        for rank, value in enumerate(match['styles'] + match['genres']):
            weights[value] = weights.get(value, 0) + match['score'] / (1 + rank * .2)
    ordered = sorted(weights, key=weights.get, reverse=True)
    if not matches: return []
    first = format_genre(matches[0]['genres'], matches[0]['styles'], mode)
    both = format_genre(matches[0]['genres'], matches[0]['styles'], 'both')
    return list(dict.fromkeys(v for v in [first, both] + ordered if v))


def discogs_settings():
    """讀取 Discogs 設定；token 以 DPAPI 加密保存在設定檔。"""
    settings = load_settings()
    mode = settings.get('discogs_genre_mode')
    return dict(token=unprotect(settings.get('discogs_token')), mode=mode if mode in GENRE_MODES else 'style',
                auto_fill=settings.get('discogs_auto_fill') is not False, contact=settings.get('metadata_contact') or '')


def save_discogs_settings(token, mode='style', auto_fill=True):
    save_settings(dict(discogs_token=protect(str(token or '').strip()),
                       discogs_genre_mode=mode if mode in GENRE_MODES else 'style', discogs_auto_fill=bool(auto_fill)))


def client_from_settings():
    """已設定 token 時回傳 DiscogsClient，否則回傳 None。"""
    values = discogs_settings()
    return DiscogsClient(values['token'], values['contact']) if values['token'] else None
