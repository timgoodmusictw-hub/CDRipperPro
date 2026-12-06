"""第一次使用的設定精靈：外觀 → 輸出 → 資料查詢 → Discogs（選用）→ CD 擷取 → 完成。

每一頁只問一件事，預設值即可直接按「下一步」。Discogs token 與讀取偏移都是選用設定，留空或維持原值即可略過。
外觀選擇會即時預覽；略過或關閉時還原外觀，並標記已完成，之後可從「工具 › 設定精靈…」重新執行。
"""
import copy
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from cd_offset import validate_read_offset
from discogs import GENRE_MODES, TOKEN_PAGE, DiscogsClient, DiscogsError, discogs_settings, save_discogs_settings
from encoding import encoding_summary
from theme import THEMES, ZOOMS
from utils import format_track_filename, load_settings, save_filename_template, save_settings, validate_filename_template
from verification import VERIFICATION_SETTINGS_REVISION

FORMATS = (('m4a', 'M4A（Apple Lossless 無損）', 'Apple 裝置、iTunes／音樂 App 首選'),
           ('flac', 'FLAC（無損）', '通用的無損格式，大多數播放器都支援'),
           ('mp3', 'MP3', '相容性最高，檔案較小'),
           ('aac', 'AAC', '檔案小、音質佳，適合手機'),
           ('wav', 'WAV（未壓縮）', '檔案最大，標籤支援有限'))
TEMPLATES = ('{track:02d}. {title}', '{track:02d} - {title}', '{track:02d} - {artist} - {title}', '{disc}-{track:02d} {title}')
SAMPLE = dict(track='3', title='鴿子', artist='演出者', albumartist='專輯演出者', album='專輯名稱', disc='1',
              year='2024', date='2024-05-01', genre='Indie', total_tracks='19', total_discs='1')
PAGES = ('外觀', '輸出', '資料查詢', 'Discogs', 'CD 擷取', '完成')
PAGE_SOURCES, PAGE_DISCOGS, PAGE_CD = 2, 3, 4
SOURCES = (('MusicBrainz', 'MusicBrainz', '開放音樂資料庫，資料最完整'),
           ('GnuDB', 'GnuDB', '傳統 CDDB 光碟資料庫'),
           ('iTunes', 'iTunes', '補充專輯資訊與高解析封面'),
           ('legacy', '舊 FreeDB（HTTP）', '較舊的伺服器，連線未加密，預設關閉'))
OFFSET_LIST = 'http://www.accuraterip.com/driveoffsets.htm'
MODE_SHORT = {'style': '風格優先', 'genre': '只用大類', 'both': '大類＋風格'}


class SetupWizard(tk.Toplevel):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.title('CD Ripper Pro 設定精靈')
        self.transient(parent)
        self.resizable(False, False)
        self.protocol('WM_DELETE_WINDOW', self.skip)
        self.original_appearance = (app.appearance['theme'], app.appearance['zoom'])
        settings = load_settings()
        discogs = discogs_settings()

        self.var_theme = tk.StringVar(value=app.appearance['theme'])
        self.var_zoom = tk.StringVar(value=f"{app.appearance['zoom']:.2f}")
        self.var_output = tk.StringVar(value=app.var_output.get())
        self.var_format = tk.StringVar(value=app.combo_format.get() or 'm4a')
        current_template = app.var_filename_template.get()
        self.templates = TEMPLATES if current_template in TEMPLATES else TEMPLATES + (current_template,)
        self.var_template = tk.StringVar(value=current_template)
        self.source_vars = {key: tk.BooleanVar(value=var.get()) for key, var in app.source_vars.items()}
        self.var_cdtext = tk.BooleanVar(value=app.var_use_cdtext.get())
        self.var_contact = tk.StringVar(value=settings.get('metadata_contact', ''))
        # Discogs（選用）：有 token 才能啟用
        self.var_token = tk.StringVar(value=discogs['token'])
        self.var_show_token = tk.BooleanVar(value=False)
        self.var_discogs = tk.BooleanVar(value=bool(discogs['token']) and bool(
            self.source_vars.get('Discogs') and self.source_vars['Discogs'].get()))
        self.var_mode = tk.StringVar(value=discogs['mode'])
        self.var_auto = tk.BooleanVar(value=discogs['auto_fill'])
        self.var_test = tk.StringVar(value='')
        self._had_token = bool(discogs['token'])  # 已有 token 時尊重原本是否啟用的選擇
        # CD 擷取
        self.var_eject = tk.BooleanVar(value=app.var_auto_eject.get())
        self.var_double = tk.BooleanVar(value=bool(app.verification_settings.get('double_read')))
        self.var_offset = tk.StringVar(value=str(app.verification_settings.get('read_offset_samples', 0)))
        self.page = 0

        header = ttk.Frame(self, style='Header.TFrame', padding=(18, 12))
        header.pack(fill='x')
        ttk.Label(header, text='歡迎使用 CD Ripper Pro', style='HeaderTitle.TLabel').pack(anchor='w')
        ttk.Label(header, text='花一分鐘完成常用設定；標示「選用」的項目可以直接略過，之後都能在主畫面或「工具 › 設定精靈…」修改。',
                  style='HeaderMuted.TLabel').pack(anchor='w', pady=(2, 8))
        steps = ttk.Frame(header, style='Header.TFrame')
        steps.pack(anchor='w')
        self.step_labels = []
        for index, name in enumerate(PAGES):
            if index: ttk.Label(steps, text='›', style='HeaderMuted.TLabel').pack(side='left', padx=2)
            label = ttk.Label(steps, style='Step.TLabel')
            label.pack(side='left')
            self.step_labels.append((label, name))
        ttk.Separator(self).pack(fill='x')

        self.body = ttk.Frame(self, padding=(22, 16))
        self.body.pack(fill='both', expand=True)
        self.pages = [self._appearance_page(), self._output_page(), self._sources_page(), self._discogs_page(),
                      self._cd_page(), self._finish_page()]
        self.var_token.trace_add('write', lambda *_: self._token_changed())
        self._token_changed()
        self.summary.config(text=self.summary_text())
        self._fix_body_size()

        ttk.Separator(self).pack(fill='x')
        actions = ttk.Frame(self, padding=(18, 12))
        actions.pack(fill='x')
        ttk.Button(actions, text='略過精靈', command=self.skip).pack(side='left')
        self.btn_next = ttk.Button(actions, text='下一步', style='Primary.TButton', command=self.next)
        self.btn_next.pack(side='right')
        self.btn_back = ttk.Button(actions, text='上一步', command=self.back)
        self.btn_back.pack(side='right', padx=8)
        self.bind('<Return>', lambda _: self.next())
        self.bind('<Escape>', lambda _: self.skip())
        self.show(0)
        self.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_reqwidth()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_reqheight()) // 3)
        self.geometry(f'+{x}+{y}')
        self._keep_on_screen()
        self.grab_set()
        self.focus_set()

    # ---- 頁面 ----
    def _page(self, title, hint):
        frame = ttk.Frame(self.body)
        ttk.Label(frame, text=title, style='PageTitle.TLabel').pack(anchor='w')
        ttk.Label(frame, text=hint, style='Muted.TLabel', wraplength=560, justify='left').pack(anchor='w', pady=(2, 10))
        return frame

    def _choice(self, parent, text, detail, variable, value, command=None):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=2)
        ttk.Radiobutton(row, text=text, value=value, variable=variable, command=command).pack(side='left')
        if detail: ttk.Label(row, text=detail, style='Muted.TLabel').pack(side='left', padx=(10, 0))
        return row

    def _tutorial(self, parent, title, steps, button_text, url):
        """卡片式的步驟教學，附開啟網頁的按鈕。"""
        card = ttk.Frame(parent, style='Card.TFrame', padding=(12, 8))
        card.pack(fill='x', pady=(0, 10))
        ttk.Label(card, text=title, style='CardSection.TLabel').pack(anchor='w', pady=(0, 4))
        for number, text in enumerate(steps, 1):
            row = ttk.Frame(card, style='Plain.TFrame')
            row.pack(fill='x', pady=1)
            ttk.Label(row, text=f'{number}.', style='Card.TLabel', width=3).pack(side='left', anchor='n')
            ttk.Label(row, text=text, style='Card.TLabel', wraplength=500, justify='left').pack(side='left', anchor='w')
        ttk.Button(card, text=button_text, style='Small.TButton', command=lambda: webbrowser.open(url)).pack(anchor='w', pady=(6, 0))
        return card

    def _appearance_page(self):
        page = self._page('外觀', '選擇顏色與介面大小，選取後會立即預覽。')
        ttk.Label(page, text='顏色').pack(anchor='w')
        details = {'system': '依 Windows 的淺色／深色設定', 'light': '明亮清爽', 'dark': '適合昏暗環境，較不刺眼'}
        for value, label in THEMES.items():
            self._choice(page, label, details[value], self.var_theme, value, self.preview)
        ttk.Label(page, text='介面大小').pack(anchor='w', pady=(14, 0))
        sizes = ttk.Frame(page)
        sizes.pack(anchor='w', pady=2)
        for zoom in ZOOMS:
            ttk.Radiobutton(sizes, text=f'{round(zoom * 100)}%', value=f'{zoom:.2f}', variable=self.var_zoom,
                            command=self.preview).pack(side='left', padx=(0, 16))
        ttk.Label(page, text='文字太小或太大時調整這裡，不影響 Windows 其他程式。', style='Muted.TLabel').pack(anchor='w', pady=(6, 0))
        return page

    def _output_page(self):
        page = self._page('輸出', '轉好的音樂檔放在哪裡、用什麼格式與檔名。')
        ttk.Label(page, text='輸出資料夾').pack(anchor='w')
        folder = ttk.Frame(page)
        folder.pack(fill='x', pady=(2, 12))
        ttk.Entry(folder, textvariable=self.var_output, width=52).pack(side='left', fill='x', expand=True)
        ttk.Button(folder, text='瀏覽…', command=self.browse).pack(side='left', padx=(6, 0))
        ttk.Label(page, text='音樂格式').pack(anchor='w')
        for value, label, detail in FORMATS:
            self._choice(page, label, detail, self.var_format, value)
        ttk.Label(page, text='檔名格式').pack(anchor='w', pady=(12, 0))
        for template in self.templates:
            try: example = format_track_filename(template, SAMPLE, 'm4a')
            except ValueError: example = ''
            self._choice(page, template, f'例：{example}' if example else '', self.var_template, template)
        return page

    def _sources_page(self):
        page = self._page('資料查詢', '搜尋專輯資訊時要查詢哪些來源；可以全部保留，程式會列出結果讓你挑選。Discogs 曲風在下一頁設定。')
        ttk.Checkbutton(page, text='CD-Text（讀取光碟內建的曲名，不需網路）', variable=self.var_cdtext).pack(anchor='w', pady=2)
        for key, label, detail in SOURCES:
            row = ttk.Frame(page)
            row.pack(fill='x', pady=2)
            ttk.Checkbutton(row, text=label, variable=self.source_vars[key]).pack(side='left')
            ttk.Label(row, text=detail, style='Muted.TLabel').pack(side='left', padx=(10, 0))
        ttk.Label(page, text='聯絡信箱（選填）').pack(anchor='w', pady=(14, 0))
        ttk.Entry(page, textvariable=self.var_contact, width=40).pack(anchor='w', pady=2)
        ttk.Label(page, text='MusicBrainz／GnuDB 建議提供聯絡方式以識別查詢程式；留空則匿名查詢，信箱只送給這兩個服務。',
                  style='Muted.TLabel', wraplength=560, justify='left').pack(anchor='w')
        return page

    def _discogs_page(self):
        page = self._page('Discogs 曲風（選用）',
                          'Discogs 能補上資料來源常缺少的細分風格（例如 Shoegaze、City Pop）。不需要的話保持空白、直接按「下一步」即可，'
                          '之後也能在「工具 › Discogs 設定…」設定。')
        self._tutorial(page, '如何取得個人 token（免費，約 1 分鐘）', (
            '按下方按鈕開啟 Discogs 的開發者設定頁。尚未登入會先要求登入；沒有帳號可在登入頁免費註冊。',
            '在「Personal access token」區塊按「Generate new token」。',
            '複製畫面上出現的一串英數字（這就是 token），貼到下方欄位。',
            '按「測試連線」，出現「✓ 已連線」就完成了。'), '開啟 Discogs 開發者設定頁…', TOKEN_PAGE)

        ttk.Label(page, text='個人 token').pack(anchor='w')
        row = ttk.Frame(page)
        row.pack(fill='x', pady=(2, 0))
        self.entry_token = ttk.Entry(row, textvariable=self.var_token, show='•', width=46)
        self.entry_token.pack(side='left', fill='x', expand=True)
        ttk.Checkbutton(row, text='顯示', variable=self.var_show_token,
                        command=lambda: self.entry_token.config(show='' if self.var_show_token.get() else '•')).pack(side='left', padx=(8, 0))
        test = ttk.Frame(page)
        test.pack(fill='x', pady=(6, 0))
        self.btn_test = ttk.Button(test, text='測試連線', style='Small.TButton', command=self.test_token)
        self.btn_test.pack(side='left')
        ttk.Label(test, textvariable=self.var_test, style='Muted.TLabel', wraplength=420).pack(side='left', padx=(10, 0))

        self.check_discogs = ttk.Checkbutton(page, text='搜尋時使用 Discogs 曲風', variable=self.var_discogs)
        self.check_discogs.pack(anchor='w', pady=(10, 2))
        modes = ttk.Frame(page)
        modes.pack(anchor='w', padx=(26, 0))
        ttk.Label(modes, text='寫入方式', style='Muted.TLabel').pack(side='left', padx=(0, 8))
        self.mode_buttons = []
        for value in GENRE_MODES:
            button = ttk.Radiobutton(modes, text=MODE_SHORT[value], value=value, variable=self.var_mode)
            button.pack(side='left', padx=(0, 12))
            self.mode_buttons.append(button)
        ttk.Label(page, text='例：風格優先 → Shoegaze　只用大類 → Rock　大類＋風格 → Rock; Shoegaze',
                  style='Muted.TLabel').pack(anchor='w', padx=(26, 0))
        self.check_auto = ttk.Checkbutton(page, text='資料來源沒有曲風時自動填入（仍可再修改）', variable=self.var_auto)
        self.check_auto.pack(anchor='w', padx=(26, 0), pady=(4, 0))
        ttk.Label(page, text='token 相當於你 Discogs 帳號的通行證，請勿分享；程式會以 Windows 帳號加密保存在本機，不會寫入日誌或報告。',
                  style='Muted.TLabel', wraplength=560, justify='left').pack(anchor='w', pady=(10, 0))
        return page

    def _cd_page(self):
        page = self._page('CD 擷取', '從光碟轉檔時的處理方式。')
        ttk.Checkbutton(page, text='轉檔全部成功後自動退片', variable=self.var_eject).pack(anchor='w', pady=2)
        ttk.Checkbutton(page, text='雙次讀取校驗', variable=self.var_double).pack(anchor='w', pady=(8, 0))
        ttk.Label(page, text='每首讀兩次並比對，能發現刮傷造成的讀取錯誤；需要約兩倍時間。未開啟時結果標示「未校驗」。',
                  style='Muted.TLabel', wraplength=530, justify='left').pack(anchor='w', padx=(26, 0))

        ttk.Separator(page).pack(fill='x', pady=12)
        ttk.Label(page, text='讀取偏移（選用，進階）', style='Section.TLabel').pack(anchor='w')
        ttk.Label(page, text='每台光碟機讀取音訊時，起點都有固定的小誤差（以取樣為單位）。填入正確的偏移後，擷取結果才會與其他人'
                             '讀同一張 CD 時完全一致（例如用 AccurateRip 比對）。不確定就保持 0，一般聽音樂不受影響。',
                  style='Muted.TLabel', wraplength=560, justify='left').pack(anchor='w', pady=(2, 8))
        drives = self._drive_models()
        self._tutorial(page, '如何查詢你的光碟機偏移', (
            f'確認你的光碟機型號：{drives}',
            '按下方按鈕開啟 AccurateRip 的光碟機偏移清單，用瀏覽器的「尋找」（Ctrl+F）搜尋型號。',
            '把該型號的「Correction Offset」數字（例如 +6）填入下方欄位；清單裡找不到就保持 0。'),
            '開啟 AccurateRip 光碟機偏移清單…', OFFSET_LIST)
        row = ttk.Frame(page)
        row.pack(anchor='w')
        ttk.Label(row, text='偏移（取樣）').pack(side='left', padx=(0, 8))
        ttk.Spinbox(row, textvariable=self.var_offset, from_=-2940, to=2940, increment=1, width=8).pack(side='left')
        ttk.Label(row, text='範圍 -2940～2940；0 代表不調整', style='Muted.TLabel').pack(side='left', padx=(10, 0))
        ttk.Label(page, text='倍速、報告等其他進階項目可在「工具 › CD 檢測／校驗設定…」調整。',
                  style='Muted.TLabel', wraplength=560, justify='left').pack(anchor='w', pady=(10, 0))
        return page

    def _finish_page(self):
        page = self._page('完成', '確認以下設定後按「開始使用」。')
        self.summary = ttk.Label(page, justify='left', wraplength=560)
        self.summary.pack(anchor='w')
        ttk.Label(page, text='接下來：放入音樂 CD 按「搜尋專輯資訊」（F5），或按「載入音檔…」（Ctrl+O）編輯本機音樂。',
                  style='Accent.TLabel', wraplength=560, justify='left').pack(anchor='w', pady=(14, 0))
        return page

    def _drive_models(self):
        """列出偵測到的光碟機與型號，方便到偏移清單搜尋。"""
        names = []
        for drive in list(self.app.combo_drives['values'] or ())[:4]:
            try: names.append(f'{drive} {self.app.engine._get_drive_identity(drive)}')
            except Exception: names.append(f'{drive}（無法讀取型號）')
        return '、'.join(names) if names else '目前沒有偵測到光碟機（接上後可在「工具 › CD 檢測／校驗設定…」再設定）'

    def _fix_body_size(self):
        # 以最大的一頁決定精靈大小，換頁時視窗不跳動。
        width = height = 0
        for page in self.pages:
            page.pack(fill='both', expand=True)
            self.body.update_idletasks()
            width, height = max(width, page.winfo_reqwidth()), max(height, page.winfo_reqheight())
            page.pack_forget()
        self.body.configure(width=width + 44, height=height + 32)
        self.body.pack_propagate(False)

    # ---- Discogs ----
    def token(self):
        return self.var_token.get().strip()

    def _token_changed(self):
        """有 token 才能啟用 Discogs；第一次貼上 token 時自動勾選。"""
        has_token = bool(self.token())
        if has_token and not getattr(self, '_had_token', False):
            self.var_discogs.set(True)
        if not has_token:
            self.var_discogs.set(False)
        self._had_token = has_token
        state = 'normal' if has_token else 'disabled'
        for widget in [self.check_discogs, self.check_auto, self.btn_test] + self.mode_buttons:
            widget.config(state=state)
        if not has_token:
            self.var_test.set('尚未輸入 token，Discogs 曲風不會啟用（可略過）。')
        elif self.var_test.get().startswith('尚未輸入'):
            self.var_test.set('')

    def test_token(self):
        token = self.token()
        if not token: return
        self.btn_test.config(state='disabled')
        self.var_test.set('連線中…')

        def run():
            try: message = f"✓ 已連線，Discogs 帳號：{DiscogsClient(token).identity() or '（未提供名稱）'}"
            except DiscogsError as exc: message = str(exc)
            except Exception as exc: message = f'無法連線 Discogs：{exc}'
            try: self.after(0, self._tested, message)
            except (tk.TclError, RuntimeError): pass
        threading.Thread(target=run, daemon=True).start()

    def _tested(self, message):
        if not self.winfo_exists(): return
        self.btn_test.config(state='normal' if self.token() else 'disabled')
        self.var_test.set(message)

    # ---- 流程 ----
    def show(self, index):
        self.page = index
        for i, page in enumerate(self.pages):
            if i == index: page.pack(fill='both', expand=True)
            else: page.pack_forget()
        for i, (label, name) in enumerate(self.step_labels):
            label.config(text=('✓ ' if i < index else f'{i + 1} ') + name,
                         style='StepActive.TLabel' if i == index else 'StepDone.TLabel' if i < index else 'Step.TLabel')
        self.btn_back.config(state='normal' if index else 'disabled')
        last = index == len(self.pages) - 1
        self.btn_next.config(text='開始使用' if last else '下一步')
        if last: self.summary.config(text=self.summary_text())

    def next(self):
        if not self.validate(self.page): return
        if self.page == len(self.pages) - 1: self.finish()
        else: self.show(self.page + 1)

    def back(self):
        if self.page: self.show(self.page - 1)

    def browse(self):
        folder = filedialog.askdirectory(parent=self, initialdir=self.var_output.get() or None, title='選擇輸出資料夾')
        if folder: self.var_output.set(folder)

    def preview(self):
        zoom = float(self.var_zoom.get())
        resized = zoom != self.app.appearance.get('zoom')
        self.app.apply_appearance(theme=self.var_theme.get(), zoom=zoom, save=False)
        if resized:
            # 字變大後重新量每一頁的大小，避免下方選項被截掉。
            self._fix_body_size()
            self.show(self.page)
            self._keep_on_screen()

    def _keep_on_screen(self):
        self.update_idletasks()
        x = min(max(0, self.winfo_rootx()), max(0, self.winfo_screenwidth() - self.winfo_reqwidth() - 20))
        y = min(max(0, self.winfo_rooty() - 30), max(0, self.winfo_screenheight() - self.winfo_reqheight() - 60))
        self.geometry(f'+{x}+{y}')

    def contact(self):
        return self.var_contact.get().strip()

    def offset(self):
        """讀取偏移；空白視為 0（不調整）。格式錯誤時拋出 ValueError。"""
        text = self.var_offset.get().strip().replace('＋', '+').replace('－', '-')
        if not text: return 0
        try: value = int(text)
        except ValueError: raise ValueError('讀取偏移請輸入整數，例如 6 或 -667；不確定就填 0。') from None
        return validate_read_offset(value)

    def validate(self, page):
        if page == 1:
            if not self.var_output.get().strip():
                messagebox.showerror('請選擇輸出資料夾', '輸出資料夾不可空白。', parent=self)
                return False
            try: validate_filename_template(self.var_template.get())
            except ValueError as exc:
                messagebox.showerror('檔名格式不正確', str(exc), parent=self)
                return False
        if page == PAGE_SOURCES:
            contact = self.contact()
            if contact and (contact.count('@') != 1 or any(c.isspace() for c in contact) or len(contact) > 254):
                messagebox.showerror('聯絡信箱格式不正確', '請輸入完整信箱或留空。', parent=self)
                return False
        if page == PAGE_DISCOGS and self.token() and any(c.isspace() for c in self.token()):
            messagebox.showerror('token 格式不正確', 'token 不應包含空白；請重新複製，或清空欄位略過這一步。', parent=self)
            return False
        if page == PAGE_CD:
            try: self.offset()
            except ValueError as exc:
                messagebox.showerror('讀取偏移不正確', str(exc), parent=self)
                return False
        return True

    def discogs_enabled(self):
        return bool(self.token()) and self.var_discogs.get()

    def summary_text(self):
        theme = THEMES[self.var_theme.get()]
        sources = [label for key, label, _ in SOURCES if self.source_vars[key].get()]
        if self.var_cdtext.get(): sources.insert(0, 'CD-Text')
        if self.discogs_enabled(): sources.append('Discogs 曲風')
        if not self.token(): discogs = '未設定（已略過）'
        elif not self.var_discogs.get(): discogs = '已輸入 token，但不使用'
        else: discogs = f"使用中｜{MODE_SHORT[self.var_mode.get()]}" + ('｜自動填入' if self.var_auto.get() else '｜只列為建議')
        try:
            value = self.offset()
            offset = f'讀取偏移 {value:+d} 取樣' if value else '讀取偏移 0（未調整）'
        except ValueError:
            offset = '讀取偏移格式不正確'
        rows = [('外觀', f'{theme}｜介面大小 {round(float(self.var_zoom.get()) * 100)}%'),
                ('輸出資料夾', self.var_output.get().strip()),
                ('格式', self.encoding_text()),
                ('檔名', f'{self.var_template.get()}（例：{format_track_filename(self.var_template.get(), SAMPLE, self.var_format.get())}）'),
                ('資料查詢', '、'.join(sources) or '（未選擇，只能手動輸入）'),
                ('聯絡信箱', self.contact() or '匿名'),
                ('Discogs', discogs),
                ('CD 擷取', ('完成後退片' if self.var_eject.get() else '不自動退片') + '｜' +
                            ('雙次讀取校驗' if self.var_double.get() else '單次讀取（未校驗）') + '｜' + offset)]
        return '\n'.join(f'{name}：{value}' for name, value in rows)

    def encoding_text(self):
        profile = self.var_format.get()
        try: return encoding_summary(profile, self.app.encoding_profiles.get(profile))
        except ValueError: return encoding_summary(profile)

    def finish(self):
        app = self.app
        output, profile, template = self.var_output.get().strip(), self.var_format.get(), self.var_template.get()
        verification = copy.deepcopy(app.verification_settings)
        verification['double_read'] = self.var_double.get()
        try: verification['read_offset_samples'] = self.offset()
        except ValueError as exc:
            messagebox.showerror('讀取偏移不正確', str(exc), parent=self)
            self.show(PAGE_CD)
            return
        if 'Discogs' in self.source_vars: self.source_vars['Discogs'].set(self.discogs_enabled())
        try:
            save_filename_template(template)
            save_discogs_settings(self.token(), self.var_mode.get(), self.var_auto.get())
            save_settings(dict(output_directory=output, output_profile=profile, use_cdtext=self.var_cdtext.get(),
                               metadata_sources=[key for key, var in self.source_vars.items() if var.get()],
                               metadata_contact=self.contact(), auto_eject=self.var_eject.get(),
                               cd_verification=verification, cd_verification_revision=VERIFICATION_SETTINGS_REVISION,
                               setup_completed=True))
        except (OSError, ValueError) as exc:
            messagebox.showerror('無法儲存設定', str(exc), parent=self)
            return
        app.var_output.set(output)
        app.combo_format.set(profile)
        app.var_filename_template.set(template)
        for key, var in self.source_vars.items():
            if key in app.source_vars: app.source_vars[key].set(var.get())
        app.var_use_cdtext.set(self.var_cdtext.get())
        app.var_auto_eject.set(self.var_eject.get())
        app.verification_settings = verification
        app.update_encoding_summary()
        app.update_verification_summary()
        app.apply_appearance(theme=self.var_theme.get(), zoom=float(self.var_zoom.get()))
        app.log_message('設定精靈完成；之後可從「工具 › 設定精靈…」重新設定。')
        self.destroy()

    def skip(self):
        if (self.var_theme.get(), float(self.var_zoom.get())) != self.original_appearance:
            self.app.apply_appearance(*self.original_appearance, save=False)
        try: save_settings({'setup_completed': True})
        except OSError: pass
        self.destroy()
