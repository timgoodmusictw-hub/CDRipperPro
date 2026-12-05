"""Discogs 設定視窗與曲風查詢結果視窗。"""
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from discogs import (GENRE_MODES, TOKEN_PAGE, WEB_ROOT, DiscogsClient, DiscogsError, discogs_settings,
                     format_genre, is_discogs_url, save_discogs_settings)
from genres import clean_genre, unique_genres


def _center(window, parent):
    window.update_idletasks()
    x = parent.winfo_rootx() + max(0, (parent.winfo_width() - window.winfo_reqwidth()) // 2)
    y = parent.winfo_rooty() + max(0, (parent.winfo_height() - window.winfo_reqheight()) // 3)
    window.geometry(f'+{x}+{y}')


class DiscogsSettingsDialog(tk.Toplevel):
    """輸入個人 token、選擇曲風寫入方式；token 只在本機加密保存。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.title('Discogs 設定')
        self.transient(parent)
        self.resizable(False, False)
        self.saved = False
        values = discogs_settings()
        body = ttk.Frame(self, padding=18)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='Discogs 曲風', style='PageTitle.TLabel').pack(anchor='w')
        ttk.Label(body, text='Discogs 提供大類（Rock、Electronic…）與細分風格（Shoegaze、City Pop…），'
                             '用來補足資料來源沒有提供的曲風。查詢需要免費的個人 token。',
                  style='Muted.TLabel', wraplength=480, justify='left').pack(anchor='w', pady=(2, 12))
        steps = ('1. 登入 Discogs 帳號（沒有可免費註冊）', '2. 開啟「設定 › 開發者」，按「Generate new token」',
                 '3. 複製產生的 token，貼到下方')
        for line in steps: ttk.Label(body, text=line).pack(anchor='w')
        ttk.Button(body, text='開啟 Discogs 開發者設定頁…', command=lambda: webbrowser.open(TOKEN_PAGE)).pack(anchor='w', pady=(6, 12))

        ttk.Label(body, text='個人 token').pack(anchor='w')
        row = ttk.Frame(body)
        row.pack(fill='x', pady=(2, 0))
        self.var_token = tk.StringVar(value=values['token'])
        self.entry = ttk.Entry(row, textvariable=self.var_token, show='•', width=46)
        self.entry.pack(side='left', fill='x', expand=True)
        self.var_show = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text='顯示', variable=self.var_show,
                        command=lambda: self.entry.config(show='' if self.var_show.get() else '•')).pack(side='left', padx=(8, 0))
        test = ttk.Frame(body)
        test.pack(fill='x', pady=(6, 0))
        self.btn_test = ttk.Button(test, text='測試連線', command=self.test)
        self.btn_test.pack(side='left')
        self.var_status = tk.StringVar(value='token 會以 Windows 帳號加密保存在本機，不會寫入日誌或報告。')
        self.status = ttk.Label(test, textvariable=self.var_status, style='Muted.TLabel', wraplength=360, justify='left')
        self.status.pack(side='left', padx=(10, 0))

        ttk.Label(body, text='寫入曲風的方式').pack(anchor='w', pady=(14, 2))
        self.var_mode = tk.StringVar(value=values['mode'])
        for value, label in GENRE_MODES.items():
            ttk.Radiobutton(body, text=label, value=value, variable=self.var_mode).pack(anchor='w')
        self.var_auto = tk.BooleanVar(value=values['auto_fill'])
        ttk.Checkbutton(body, text='選擇版本後，來源沒有曲風時自動填入 Discogs 曲風（仍可再修改）',
                        variable=self.var_auto).pack(anchor='w', pady=(12, 0))

        buttons = ttk.Frame(body)
        buttons.pack(fill='x', pady=(18, 0))
        ttk.Button(buttons, text='清除 token', command=lambda: self.var_token.set('')).pack(side='left')
        ttk.Button(buttons, text='儲存', style='Primary.TButton', command=self.save).pack(side='right')
        ttk.Button(buttons, text='取消', command=self.destroy).pack(side='right', padx=8)
        self.bind('<Escape>', lambda _: self.destroy())
        _center(self, parent)
        self.grab_set()
        self.entry.focus_set()

    def test(self):
        token = self.var_token.get().strip()
        if not token:
            self.var_status.set('請先貼上 token。')
            return
        self.btn_test.config(state='disabled')
        self.var_status.set('連線中…')

        def run():
            try: message = f"✓ 已連線，Discogs 帳號：{DiscogsClient(token).identity() or '（未提供名稱）'}"
            except DiscogsError as exc: message = str(exc)
            except Exception as exc: message = f'無法連線 Discogs：{exc}'
            try: self.after(0, self._tested, message)
            except tk.TclError: pass
        threading.Thread(target=run, daemon=True).start()

    def _tested(self, message):
        if not self.winfo_exists(): return
        self.btn_test.config(state='normal')
        self.var_status.set(message)

    def save(self):
        try:
            save_discogs_settings(self.var_token.get(), self.var_mode.get(), self.var_auto.get())
        except OSError as exc:
            messagebox.showerror('無法儲存設定', str(exc), parent=self)
            return
        self.saved = True
        self.destroy()


class DiscogsGenreDialog(tk.Toplevel):
    """列出 Discogs 上吻合的版本，選擇要寫入的曲風。"""
    COLUMNS = (('score', '吻合', 56), ('artist', '演出者', 150), ('album', '專輯', 200), ('year', '年份', 52),
               ('country', '國家', 70), ('formats', '格式', 110), ('catno', '目錄號', 100),
               ('genres', '大類', 120), ('styles', '風格', 180))

    def __init__(self, parent, result, mode='style', current=''):
        super().__init__(parent)
        self.title('Discogs 曲風')
        self.transient(parent)
        self.result_genre = None
        self.mode = mode
        self.matches = result.get('matches', [])
        body = ttk.Frame(self, padding=16)
        body.pack(fill='both', expand=True)
        head = ttk.Frame(body)
        head.pack(fill='x')
        ttk.Label(head, text='選擇最符合的版本與曲風', style='PageTitle.TLabel').pack(side='left')
        source = ttk.Label(head, text='資料來源：Discogs', style='Accent.TLabel', cursor='hand2')
        source.pack(side='right')
        source.bind('<Button-1>', lambda _: webbrowser.open(WEB_ROOT))
        hint = ('已依吻合度排序；請核對年份、國家與目錄號。' if result.get('best') else
                '沒有足夠吻合的版本，下方結果僅供參考，請確認是否為同一張專輯。')
        ttk.Label(body, text=hint, style='Muted.TLabel').pack(anchor='w', pady=(2, 8))

        table = ttk.Frame(body)
        table.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(table, columns=[c[0] for c in self.COLUMNS], show='headings', height=8, selectmode='browse')
        for key, label, width in self.COLUMNS:
            self.tree.heading(key, text=label, anchor='w')
            self.tree.column(key, width=width, stretch=key in ('album', 'styles'), anchor='w')
        for index, match in enumerate(self.matches):
            self.tree.insert('', 'end', iid=str(index), values=(
                f"{round(match['score'] * 100)}%", match['artist'], match['album'], match['year'], match['country'],
                ', '.join(match['formats'][:3]), match['catno'], ', '.join(match['genres']), ', '.join(match['styles'])))
        scroll = ttk.Scrollbar(table, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.tree.bind('<<TreeviewSelect>>', self.on_select)
        self.tree.bind('<Double-1>', lambda _: self.open_selected())

        choose = ttk.Frame(body)
        choose.pack(fill='x', pady=(12, 0))
        ttk.Label(choose, text='要寫入的曲風').pack(side='left')
        self.var_genre = tk.StringVar()
        self.combo = ttk.Combobox(choose, textvariable=self.var_genre, width=40)
        self.combo.pack(side='left', padx=8, fill='x', expand=True)
        if current: ttk.Label(choose, text=f'目前：{current}', style='Muted.TLabel').pack(side='left')

        buttons = ttk.Frame(body)
        buttons.pack(fill='x', pady=(14, 0))
        self.btn_open = ttk.Button(buttons, text='在 Discogs 開啟…', command=self.open_selected)
        self.btn_open.pack(side='left')
        ttk.Button(buttons, text='套用曲風', style='Primary.TButton', command=self.confirm).pack(side='right')
        ttk.Button(buttons, text='取消', command=self.destroy).pack(side='right', padx=8)
        self.bind('<Return>', lambda _: self.confirm())
        self.bind('<Escape>', lambda _: self.destroy())
        if self.matches:
            self.tree.selection_set('0')
            self.tree.focus('0')
        self.on_select()
        if result.get('best') is None:
            self.var_genre.set('')  # 吻合度不足時不預先填入，避免誤用
        _center(self, parent)
        self.grab_set()
        self.combo.focus_set()

    def selected(self):
        selection = self.tree.selection()
        return self.matches[int(selection[0])] if selection else None

    def on_select(self, event=None):
        match = self.selected()
        if not match:
            self.btn_open.config(state='disabled')
            return
        self.btn_open.config(state='normal')
        options = [format_genre(match['genres'], match['styles'], self.mode),
                   format_genre(match['genres'], match['styles'], 'both')] + match['styles'] + match['genres']
        options = unique_genres([o for o in options if o])
        self.combo.config(values=options)
        self.var_genre.set(options[0] if options else '')

    def open_selected(self):
        match = self.selected()
        # 只開啟 https://www.discogs.com/ 的網址，避免異常資料導向其他網站。
        if match and is_discogs_url(match['url']): webbrowser.open(match['url'])

    def confirm(self):
        genre = clean_genre(self.var_genre.get())
        if not genre:
            messagebox.showerror('請選擇曲風', '請從清單選擇或輸入曲風。', parent=self)
            return
        self.result_genre = genre
        self.destroy()
