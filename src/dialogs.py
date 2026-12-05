"""第二階段的編碼設定與圖片比較視窗。"""
from io import BytesIO
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from PIL import Image, ImageTk
from encoding import PROFILES, DEFAULT_ENCODING, validate_encoding, encoding_summary
from verification import verification_options
from health import health_options, reference_bytes
from cd_offset import CD_READ_SPEED_CHOICES, read_speed_label
from genres import clean_genre, unique_genres, load_genre_history
from theme import COLORS


class GenreDialog(tk.Toplevel):
    def __init__(self, parent, value=None, initial='', source='', suggestions=()):
        super().__init__(parent)
        self.title('請設定曲風')
        self.result_genre = None
        body = ttk.Frame(self, padding=16)
        body.pack(fill='both', expand=True)
        original = str(value or '').strip()[:120] or '未提供'
        ttk.Label(body, text=f'來源：{str(source)[:120] or "目前資料"}\n曲風：{original}',
                  wraplength=500).pack(anchor='w')
        ttk.Label(body, text='來源未提供有效曲風，請選擇歷史曲風或自行輸入。',
                  wraplength=500).pack(anchor='w', pady=(12, 6))
        try:
            history = load_genre_history()
        except (OSError, ValueError):
            history = []
            ttk.Label(body, text='曲風歷史無法讀取，仍可手動輸入；原檔會保留。',
                      wraplength=500).pack(anchor='w')
        suggestions = [s for s in suggestions if clean_genre(s)]
        if suggestions:
            ttk.Label(body, text='Discogs 建議：' + '、'.join(suggestions[:5]), style='Accent.TLabel',
                      wraplength=500).pack(anchor='w')
        self.genre = tk.StringVar(value=clean_genre(initial) or (suggestions[0] if suggestions else ''))
        self.combo = ttk.Combobox(body, textvariable=self.genre,
                                  values=unique_genres(list(suggestions) + [initial] + history), width=42)
        self.combo.pack(fill='x', pady=6)
        ttk.Label(body, text='音檔成功寫入後才記錄新曲風。也可選擇留空。',
                  wraplength=500).pack(anchor='w')
        buttons = ttk.Frame(body)
        buttons.pack(fill='x', pady=(14, 0))
        ttk.Button(buttons, text='取消', command=self.destroy).pack(side='right')
        ttk.Button(buttons, text='留空', command=self.leave_empty).pack(side='right', padx=6)
        ttk.Button(buttons, text='套用曲風', command=self.confirm).pack(side='right')
        self.bind('<Return>', lambda event: self.confirm())
        self.bind('<Escape>', lambda event: self.destroy())
        self.transient(parent)
        self.grab_set()
        self.combo.focus_set()

    def confirm(self):
        genre = clean_genre(self.genre.get())
        if not genre:
            messagebox.showerror('請輸入有效曲風', '請輸入曲風，或按「留空」。Unknown 等佔位文字不能作為曲風。', parent=self)
            return
        self.result_genre = genre
        self.destroy()

    def leave_empty(self):
        self.result_genre = ''
        self.destroy()


class HealthDialog(tk.Toplevel):
    def __init__(self, parent, options):
        super().__init__(parent)
        self.title('CD 健康檢測項目（不輸出音檔）')
        self.result_options = None
        values = health_options(options)
        body = ttk.Frame(self, padding=14)
        body.pack(fill='both', expand=True)
        self.vars = {}
        labels = [('report', '保存 JSON／TXT 檢測報告'), ('double_read', '雙次讀取，比較音訊是否一致'),
                  ('reread', '不一致時最多再讀兩次（實驗；仍列讀取不穩定）'),
                  ('hardware_probe', 'C2 能力／單扇區回傳測試（實驗，非全片掃描）'),
                  ('accuraterip', 'AccurateRip 離線參考比對（實驗）'),
                  ('ctdb', 'CTDB 離線 CRC 比對（實驗，不修復／上傳）')]
        for i, (key, label) in enumerate(labels):
            self.vars[key] = tk.BooleanVar(value=values[key])
            ttk.Checkbutton(body, text=label, variable=self.vars[key]).grid(row=i, column=0, columnspan=3, sticky='w', pady=4)
        self.offset = tk.StringVar(value='' if values['offset_samples'] is None else str(values['offset_samples']))
        ttk.Label(body, text='比對偏移（取樣）：').grid(row=6, column=0, sticky='w', pady=6)
        ttk.Entry(body, textvariable=self.offset, width=10).grid(row=6, column=1, sticky='w')
        for i, (key, text) in enumerate((('accuraterip_reference', 'AccurateRip .bin：'), ('ctdb_reference', 'CTDB .xml：')), 7):
            self.vars[key] = tk.StringVar(value=values[key])
            ttk.Label(body, text=text).grid(row=i, column=0, sticky='w', pady=4)
            ttk.Entry(body, textvariable=self.vars[key], width=36).grid(row=i, column=1, sticky='ew', padx=4)
            ttk.Button(body, text='選擇參考檔…', command=lambda k=key: self.browse(k)).grid(row=i, column=2)
        self.speed = tk.StringVar(value=read_speed_label(values['read_speed']))
        ttk.Label(body, text='CD 讀取倍速：').grid(row=9, column=0, sticky='w', pady=4)
        ttk.Combobox(body, textvariable=self.speed, values=list(CD_READ_SPEED_CHOICES), state='readonly', width=24).grid(row=9, column=1, sticky='w')
        text = ('只檢測，不保留音檔、不退片；音訊暫存於結束／取消後刪除。\n'
                '偏移空白表示未知，範圍 -2940～2940；僅用於離線比對，不修改擷取音檔，未完成自動校正。\n'
                '離線比對需完整讀取整張音樂 CD，暫存約一張 CD 的 WAV，加上當軌重讀空間。\n'
                '參考檔由使用者提供；不連線、不提交資料，不將離線符合標示成線上驗證通過。\n'
                '雙次一致或 C2 支援宣告均不能保證 CD 無損；安全重讀、C1／C2 全片掃描與 CTDB 修復尚未完成。\n'
                '無損編碼比對只用於轉檔，健康檢測不執行編碼。\n'
                '讀取倍速是要求值；實際速度依光碟機／橋接器／光碟狀況，低倍速不保證讀取正確。')
        ttk.Label(body, text=text, wraplength=min(780, parent.winfo_width()-60), justify='left').grid(row=10, column=0, columnspan=3, sticky='w', pady=12)
        ttk.Button(body, text='套用', command=self.confirm).grid(row=11, column=2, sticky='e', pady=4)
        ttk.Button(body, text='取消', command=self.destroy).grid(row=11, column=1, sticky='e', padx=8)
        body.columnconfigure(1, weight=1)
        self.transient(parent)
        self.grab_set()

    def browse(self, key):
        path = filedialog.askopenfilename(parent=self, title='選擇離線參考檔',
            filetypes=[('參考檔', '*.bin' if key.startswith('accuraterip') else '*.xml')])
        if path: self.vars[key].set(path)

    def confirm(self):
        try:
            values = {key: value.get() for key, value in self.vars.items()}
            values['offset_samples'] = int(self.offset.get().strip()) if self.offset.get().strip() else None
            values['read_speed'] = CD_READ_SPEED_CHOICES.get(self.speed.get())
            result = health_options(values)
            for kind in ('accuraterip', 'ctdb'):
                if result[kind]: reference_bytes(result[kind+'_reference'])
        except (ValueError, OSError) as exc:
            messagebox.showerror('檢測設定不正確', str(exc), parent=self)
            return
        self.result_options = result
        self.destroy()


class VerificationDialog(tk.Toplevel):
    def __init__(self, parent, options):
        super().__init__(parent)
        self.title('CD 擷取校驗設定')
        self.result_options = None
        values = verification_options(options)
        self.vars = {key: tk.BooleanVar(value=values[key]) for key in ('report', 'double_read', 'lossless_compare')}
        self.offset = tk.StringVar(value=str(values['read_offset_samples']))
        body = ttk.Frame(self, padding=14)
        body.pack(fill='both', expand=True)
        width = max(320, min(parent.winfo_width()-60, parent.winfo_screenwidth()-100))
        labels = {'report': '自動保存 JSON／TXT 讀取報告',
                  'double_read': '雙次讀取（預設關閉，開啟約增加一次讀取時間）',
                  'lossless_compare': '無損編碼 PCM 比對（FLAC／ALAC／WAV）'}
        for key, text in labels.items():
            ttk.Checkbutton(body, text=text, variable=self.vars[key]).pack(anchor='w', pady=5)
        self.speed = tk.StringVar(value=read_speed_label(values['read_speed']))
        speed_row = ttk.Frame(body)
        speed_row.pack(fill='x', pady=6)
        ttk.Label(speed_row, text='CD 讀取倍速：').pack(side='left')
        ttk.Combobox(speed_row, textvariable=self.speed, values=list(CD_READ_SPEED_CHOICES), state='readonly', width=24).pack(side='left', padx=6)
        ttk.Label(body, text='倍速為要求值；實際速度由光碟機／橋接器／光碟決定，低倍速不保證讀取正確。', wraplength=width, justify='left').pack(anchor='w', pady=4)
        offset_row = ttk.Frame(body)
        offset_row.pack(fill='x', pady=6)
        ttk.Label(offset_row, text='擷取讀取偏移（取樣）：').pack(side='left')
        ttk.Entry(offset_row, textvariable=self.offset, width=10).pack(side='left', padx=6)
        ttk.Label(body, text='範圍 -2940～2940，預設 0 表示不校正。請輸入已確認的讀取偏移校正值。\n'
                  '正值向後讀、負值向前讀；1 取樣是雙聲道一組取樣（4 bytes）。\n'
                  '會實際套用到擷取音檔及雙次讀取；曲長不變，光碟首尾無法讀取處補靜音，不超讀。\n'
                  '這不是自動校正或損傷修復；更換光碟機時請重新確認數值。',
                  wraplength=width, justify='left').pack(anchor='w', pady=6)
        ttk.Label(body, text='上述三項選用校驗預設關閉；基本完整性檢查仍保留，不輸出截斷音檔。\n'
                  '未開啟雙次讀取時，轉檔完成仍標示「未校驗」。\n'
                  '無損編碼比對只驗證轉檔，不驗證 CD 內容正確。\n'
                  '雙次一致僅表示重現性；光碟機快取與安全讀取尚未驗收。\n'
                  '更改取樣率、位元深度、聲道或使用有損編碼時，原始 PCM 比對不適用。\n'
                  '獨立檢測不轉檔、不退片；逐軌暫存完成後清除。', wraplength=width, justify='left').pack(anchor='w', pady=10)
        ttk.Label(body, text='進階實驗請切換「CD 健康檢測」：\n'
                  '手動偏移離線比對、AccurateRip／CTDB 參考檔、有限重讀與 C2 回傳測試。\n'
                  '尚未完成自動偏移校正、線上資料庫驗證、安全重讀與 C1／C2 全片品質掃描。', wraplength=width, justify='left').pack(anchor='w', pady=6)
        ttk.Button(body, text='套用', command=self.confirm).pack(side='right', padx=4, pady=8)
        ttk.Button(body, text='取消', command=self.destroy).pack(side='right', padx=4, pady=8)
        self.transient(parent)
        self.grab_set()

    def confirm(self):
        try:
            options = {key: var.get() for key, var in self.vars.items()}
            options['read_offset_samples'] = int(self.offset.get().strip())
            options['read_speed'] = CD_READ_SPEED_CHOICES.get(self.speed.get())
            self.result_options = verification_options(options)
        except ValueError as exc:
            messagebox.showerror('擷取設定不正確', str(exc), parent=self)
            return
        self.destroy()


class EncodingDialog(tk.Toplevel):
    def __init__(self, parent, profile, options):
        super().__init__(parent)
        self.title('進階編碼設定')
        self.result_options, self.result_profile = None, None
        self.var_profile = tk.StringVar(value=profile)
        self.vars = {key: tk.StringVar(value=str(value)) for key, value in dict(DEFAULT_ENCODING, **options).items()}
        body = ttk.Frame(self, padding=12)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='格式（ALAC 與 AAC 不同）：').grid(row=0, column=0, sticky='w', pady=4)
        ttk.Combobox(body, textvariable=self.var_profile, values=list(PROFILES), state='readonly').grid(row=0, column=1, sticky='ew')
        preset = ttk.Frame(body)
        preset.grid(row=1, column=0, columnspan=2, pady=6)
        for name in ('CD 無損保存', '行動裝置', '相容播放'):
            ttk.Button(preset, text=name, command=lambda n=name: self.preset(n)).pack(side='left', padx=3)
        fields = [('flac_level', 'FLAC 壓縮等級（不影響音質）', list(range(13))),
                  ('mp3_mode', 'MP3 位元率模式', ['cbr', 'vbr']),
                  ('mp3_bitrate', 'MP3 CBR（kbps）', [32, 64, 96, 128, 160, 192, 224, 256, 320]),
                  ('mp3_quality', 'MP3 VBR 品質（0 最高、9 最低）', list(range(10))),
                  ('aac_bitrate', 'AAC（kbps）', [64, 96, 128, 160, 192, 256, 320, 512]),
                  ('sample_rate', '取樣率 Hz（0＝保留來源）', [0, 8000, 16000, 22050, 32000, 44100, 48000, 88200, 96000, 192000]),
                  ('channels', '聲道（0＝保留、1＝單聲道、2＝立體聲）', [0, 1, 2]),
                  ('bit_depth', 'PCM 位元深度（0＝保留來源）', [0, 16, 24, 32])]
        for row, (key, label, values) in enumerate(fields, 2):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky='w', padx=4, pady=4)
            ttk.Combobox(body, textvariable=self.vars[key], values=values, width=16).grid(row=row, column=1, sticky='ew')
        self.summary = ttk.Label(body, wraplength=570)
        self.summary.grid(row=10, column=0, columnspan=2, sticky='w', pady=10)
        ttk.Label(body, text='只有所選格式的編碼參數會生效。WAV 為整數 PCM；FLAC／ALAC 提供 16／24 bit。\n有損轉無損、升頻或增加深度，不會恢復已失去的細節。', wraplength=570).grid(row=11, column=0, columnspan=2, sticky='w')
        ttk.Button(body, text='套用', command=self.confirm).grid(row=12, column=1, sticky='e', pady=8)
        ttk.Button(body, text='取消', command=self.destroy).grid(row=12, column=0, sticky='e')
        self.var_profile.trace_add('write', lambda *_: self.preview())
        for variable in self.vars.values(): variable.trace_add('write', lambda *_: self.preview())
        self.preview()
        self.transient(parent)
        self.grab_set()

    def values(self):
        return {key: variable.get() if key == 'mp3_mode' else int(variable.get()) for key, variable in self.vars.items()}

    def preview(self):
        try:
            self.summary.config(text=encoding_summary(self.var_profile.get(), self.values()), foreground=COLORS['primary'])
        except ValueError as exc:
            self.summary.config(text=str(exc), foreground=COLORS['danger'])

    def preset(self, name):
        values = dict(DEFAULT_ENCODING)
        profile = 'flac'
        if name == '行動裝置': profile, values['aac_bitrate'], values['channels'] = 'aac', 192, 2
        if name == '相容播放':
            profile = 'mp3'
            values.update(mp3_bitrate=192, sample_rate=44100, channels=2)
        for key, value in values.items(): self.vars[key].set(str(value))
        self.var_profile.set(profile)

    def confirm(self):
        try:
            values = validate_encoding(self.var_profile.get(), self.values())
        except ValueError as exc:
            messagebox.showerror('編碼設定不正確', str(exc), parent=self)
            return
        self.result_options, self.result_profile = values, self.var_profile.get()
        self.destroy()


class CoverCompareDialog(tk.Toplevel):
    def __init__(self, parent, pictures, candidate=None, origin=''):
        super().__init__(parent)
        self.title('封面比較與匯出')
        self.pictures, self.candidate, self.result_data = pictures, candidate, None
        self.references = []
        body = ttk.Frame(self, padding=10)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='目前嵌入圖片').grid(row=0, column=0, padx=10)
        ttk.Label(body, text='候選圖片（未採用前不替換）').grid(row=0, column=1, padx=10)
        self.choice = ttk.Combobox(body, values=[f"第 {i+1} 張｜類型 {p['type']}｜{p['desc']}" for i, p in enumerate(pictures)], state='readonly', width=32)
        self.choice.grid(row=1, column=0, padx=8)
        self.current_image = ttk.Label(body, text='來源沒有嵌入圖片', anchor='center')
        self.current_image.grid(row=2, column=0, padx=10, pady=10)
        self.candidate_image = ttk.Label(body, text='沒有候選圖片', anchor='center')
        self.candidate_image.grid(row=2, column=1, padx=10, pady=10)
        self.current_info, self.candidate_info = ttk.Label(body), ttk.Label(body)
        self.current_info.grid(row=3, column=0)
        self.candidate_info.grid(row=3, column=1)
        ttk.Label(body, text=origin or '本機內嵌圖片／手動選圖', wraplength=620).grid(row=4, column=0, columnspan=2, sticky='w', pady=8)
        ttk.Label(body, text='M4A 只能保留圖片內容，沒有同等的正面／封底類型。替換正面不移除其他圖片。', wraplength=620).grid(row=5, column=0, columnspan=2)
        self.choice.bind('<<ComboboxSelected>>', lambda _: self.show_current())
        if pictures: self.choice.current(0); self.show_current()
        if candidate:
            self.show(Path(candidate).read_bytes(), self.candidate_image, self.candidate_info)
        ttk.Button(body, text='匯出選取的內嵌圖片…', command=lambda: self.export(False)).grid(row=6, column=0, pady=6)
        ttk.Button(body, text='匯出候選圖片…', command=lambda: self.export(True), state='normal' if candidate else 'disabled').grid(row=6, column=1)
        ttk.Button(body, text='將選取的內嵌圖設為正面', command=lambda: self.choose(False), state='normal' if pictures else 'disabled').grid(row=7, column=0, pady=6)
        ttk.Button(body, text='採用候選正面', command=lambda: self.choose(True), state='normal' if candidate else 'disabled').grid(row=7, column=1)
        ttk.Button(body, text='保留目前設定／關閉', command=self.destroy).grid(row=8, column=0, columnspan=2, pady=6)
        self.transient(parent)
        self.grab_set()

    def show(self, data, label, info):
        with Image.open(BytesIO(data)) as picture:
            info.config(text=f'{picture.width} × {picture.height}｜{picture.format}｜{len(data)/1024:.1f} KiB')
            picture.thumbnail((240, 240))
            image = ImageTk.PhotoImage(picture)
        self.references.append(image)
        label.config(image=image, text='')

    def show_current(self):
        self.show(self.pictures[self.choice.current()]['data'], self.current_image, self.current_info)

    def data(self, candidate):
        return Path(self.candidate).read_bytes() if candidate else self.pictures[self.choice.current()]['data']

    def choose(self, candidate):
        data = self.data(candidate)
        with Image.open(BytesIO(data)) as image:
            if image.format not in ('JPEG', 'PNG'):
                messagebox.showerror('不支援', '正面圖片只支援 JPEG／PNG', parent=self)
                return
        self.result_data = data
        self.destroy()

    def export(self, candidate):
        data = self.data(candidate)
        with Image.open(BytesIO(data)) as image: extension = '.' + ('jpg' if image.format == 'JPEG' else image.format.lower())
        path = filedialog.asksaveasfilename(parent=self, title='匯出圖片', defaultextension=extension,
                                          filetypes=[('圖片', '*' + extension)])
        if path:
            try: Path(path).write_bytes(data)
            except OSError as exc: messagebox.showerror('匯出失敗', str(exc), parent=self)
