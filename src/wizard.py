"""第一次使用的設定精靈：外觀 → 輸出 → 資料查詢 → CD 擷取 → 完成。

每一頁只問一件事，預設值即可直接按「下一步」。外觀選擇會即時預覽；略過或關閉時還原外觀，
並標記已完成，之後可從「工具 › 設定精靈…」重新執行。
"""
import copy
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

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
PAGES = ('外觀', '輸出', '資料查詢', 'CD 擷取', '完成')
SOURCES = (('MusicBrainz', 'MusicBrainz', '開放音樂資料庫，資料最完整'),
           ('GnuDB', 'GnuDB', '傳統 CDDB 光碟資料庫'),
           ('iTunes', 'iTunes', '補充專輯資訊與高解析封面'),
           ('Discogs', 'Discogs 曲風', '細分風格（如 Shoegaze）；需要免費個人 token，完成後會請你輸入'),
           ('legacy', '舊 FreeDB（HTTP）', '較舊的伺服器，連線未加密，預設關閉'))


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
        self.var_eject = tk.BooleanVar(value=app.var_auto_eject.get())
        self.var_double = tk.BooleanVar(value=bool(app.verification_settings.get('double_read')))
        self.page = 0

        header = ttk.Frame(self, style='Header.TFrame', padding=(18, 12))
        header.pack(fill='x')
        ttk.Label(header, text='歡迎使用 CD Ripper Pro', style='HeaderTitle.TLabel').pack(anchor='w')
        ttk.Label(header, text='花一分鐘完成常用設定；之後都能在主畫面或「工具 › 設定精靈…」修改。',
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
        self.pages = [self._appearance_page(), self._output_page(), self._sources_page(), self._cd_page(), self._finish_page()]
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
        self.grab_set()
        self.focus_set()

    # ---- 頁面 ----
    def _page(self, title, hint):
        frame = ttk.Frame(self.body)
        ttk.Label(frame, text=title, style='PageTitle.TLabel').pack(anchor='w')
        ttk.Label(frame, text=hint, style='Muted.TLabel', wraplength=520, justify='left').pack(anchor='w', pady=(2, 12))
        return frame

    def _choice(self, parent, text, detail, variable, value, command=None):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=2)
        ttk.Radiobutton(row, text=text, value=value, variable=variable, command=command).pack(side='left')
        if detail: ttk.Label(row, text=detail, style='Muted.TLabel').pack(side='left', padx=(10, 0))
        return row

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
        page = self._page('資料查詢', '搜尋專輯資訊時要查詢哪些來源；可以全部保留，程式會列出結果讓你挑選。')
        ttk.Checkbutton(page, text='CD-Text（讀取光碟內建的曲名，不需網路）', variable=self.var_cdtext).pack(anchor='w', pady=2)
        for key, label, detail in SOURCES:
            row = ttk.Frame(page)
            row.pack(fill='x', pady=2)
            ttk.Checkbutton(row, text=label, variable=self.source_vars[key]).pack(side='left')
            ttk.Label(row, text=detail, style='Muted.TLabel').pack(side='left', padx=(10, 0))
        ttk.Label(page, text='聯絡信箱（選填）').pack(anchor='w', pady=(14, 0))
        ttk.Entry(page, textvariable=self.var_contact, width=40).pack(anchor='w', pady=2)
        ttk.Label(page, text='MusicBrainz／GnuDB 建議提供聯絡方式以識別查詢程式；留空則匿名查詢，信箱只送給這兩個服務。',
                  style='Muted.TLabel', wraplength=520, justify='left').pack(anchor='w')
        return page

    def _cd_page(self):
        page = self._page('CD 擷取', '從光碟轉檔時的處理方式。')
        ttk.Checkbutton(page, text='轉檔全部成功後自動退片', variable=self.var_eject).pack(anchor='w', pady=2)
        ttk.Checkbutton(page, text='雙次讀取校驗', variable=self.var_double).pack(anchor='w', pady=(10, 0))
        ttk.Label(page, text='每首讀兩次並比對，能發現刮傷造成的讀取錯誤；需要約兩倍時間。未開啟時結果標示「未校驗」。',
                  style='Muted.TLabel', wraplength=520, justify='left').pack(anchor='w', padx=(26, 0))
        ttk.Label(page, text='讀取偏移、倍速等進階項目可在「工具 › CD 檢測／校驗設定…」調整。',
                  style='Muted.TLabel', wraplength=520, justify='left').pack(anchor='w', pady=(14, 0))
        return page

    def _finish_page(self):
        page = self._page('完成', '確認以下設定後按「開始使用」。')
        self.summary = ttk.Label(page, justify='left', wraplength=540)
        self.summary.pack(anchor='w')
        ttk.Label(page, text='接下來：放入音樂 CD 按「搜尋專輯資訊」（F5），或按「載入音檔…」（Ctrl+O）編輯本機音樂。',
                  style='Accent.TLabel', wraplength=540, justify='left').pack(anchor='w', pady=(14, 0))
        return page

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

    def validate(self, page):
        if page == 1:
            if not self.var_output.get().strip():
                messagebox.showerror('請選擇輸出資料夾', '輸出資料夾不可空白。', parent=self)
                return False
            try: validate_filename_template(self.var_template.get())
            except ValueError as exc:
                messagebox.showerror('檔名格式不正確', str(exc), parent=self)
                return False
        if page == 2:
            contact = self.contact()
            if contact and (contact.count('@') != 1 or any(c.isspace() for c in contact) or len(contact) > 254):
                messagebox.showerror('聯絡信箱格式不正確', '請輸入完整信箱或留空。', parent=self)
                return False
        return True

    def summary_text(self):
        theme = THEMES[self.var_theme.get()]
        sources = [label for key, label, _ in SOURCES if self.source_vars[key].get()]
        if self.var_cdtext.get(): sources.insert(0, 'CD-Text')
        rows = [('外觀', f'{theme}｜介面大小 {round(float(self.var_zoom.get()) * 100)}%'),
                ('輸出資料夾', self.var_output.get().strip()),
                ('格式', self.encoding_text()),
                ('檔名', f'{self.var_template.get()}（例：{format_track_filename(self.var_template.get(), SAMPLE, self.var_format.get())}）'),
                ('資料查詢', '、'.join(sources) or '（未選擇，只能手動輸入）'),
                ('聯絡信箱', self.contact() or '匿名'),
                ('CD 擷取', ('完成後退片' if self.var_eject.get() else '不自動退片') + '｜' +
                            ('雙次讀取校驗' if self.var_double.get() else '單次讀取（未校驗）'))]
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
        try:
            save_filename_template(template)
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
        for key, var in self.source_vars.items(): app.source_vars[key].set(var.get())
        app.var_use_cdtext.set(self.var_cdtext.get())
        app.var_auto_eject.set(self.var_eject.get())
        app.verification_settings = verification
        app.update_encoding_summary()
        app.update_verification_summary()
        app.apply_appearance(theme=self.var_theme.get(), zoom=float(self.var_zoom.get()))
        app.log_message('設定精靈完成；之後可從「工具 › 設定精靈…」重新設定。')
        self.destroy()
        from discogs import discogs_settings
        if self.source_vars.get('Discogs') and self.source_vars['Discogs'].get() and not discogs_settings()['token']:
            app.root.after(100, app.on_discogs_settings)

    def skip(self):
        if (self.var_theme.get(), float(self.var_zoom.get())) != self.original_appearance:
            self.app.apply_appearance(*self.original_appearance, save=False)
        try: save_settings({'setup_completed': True})
        except OSError: pass
        self.destroy()
