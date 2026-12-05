"""ttk 工作區布局；作業與來源狀態由 RipperGUI 管理。

版面由上而下：標題列（模式切換＋步驟指示）→ 來源與搜尋列 → 專輯卡片＋曲目表（主要區域，隨視窗伸縮）
→ 輸出設定／工作佇列／作業紀錄 → 狀態列 → 動作列。不常用的功能收在選單列。
"""
import tkinter as tk
from tkinter import ttk, scrolledtext
from config import DEFAULT_OUTPUT_DIR
from theme import COLORS, THEMES, ZOOMS, apply_theme
from utils import load_filename_template, load_settings

MODES = ('CD 擷取', 'CD 健康檢測', '本機標籤編輯', '本機音檔轉換')
STEPS = ('選擇來源', '搜尋與核對', '設定輸出並開始')
TRACK_COLUMNS = ('enabled', 'disc', 'num', 'title', 'artist', 'length', 'specs', 'source', 'target', 'status')


def build_workspace(app):
    shell = app.root
    preferences = load_settings()
    fonts = app.appearance = apply_theme(shell, preferences.get('ui_theme', 'system'), preferences.get('ui_zoom', 1.0))
    pad = 10
    shell.columnconfigure(0, weight=1)
    shell.rowconfigure(3, weight=1)
    _build_menu(app)
    _build_header(app, shell).grid(row=0, column=0, sticky='ew')
    ttk.Separator(shell).grid(row=1, column=0, sticky='ew')
    _build_source_bar(app, shell).grid(row=2, column=0, sticky='ew', padx=pad, pady=(pad, 6))
    # 曲目區與下方設定區之間可拖曳調整高度；記住使用者拖曳後的設定區高度。
    app.vertical_panes = vertical = ttk.Panedwindow(shell, orient='vertical')
    vertical.grid(row=3, column=0, sticky='nsew', padx=pad)
    vertical.add(_build_main(app, vertical), weight=1)
    vertical.add(_build_bottom(app, vertical, fonts), weight=0)
    _build_status(app, shell).grid(row=5, column=0, sticky='ew', padx=pad, pady=(6, 0))
    _build_actions(app, shell).grid(row=6, column=0, sticky='ew', padx=pad, pady=(6, pad))

    def saved_bottom_height():
        # 拖曳後的高度只適用於當時的介面大小；換了大小就改用剛好容納內容的高度。
        saved, zoom = load_settings().get('bottom_panel_height'), app.appearance['zoom']
        if isinstance(saved, dict) and abs(float(saved.get('zoom') or 0) - zoom) < .01 and (saved.get('height') or 0) > 0:
            return int(saved['height'])
        if isinstance(saved, (int, float)) and saved > 0 and abs(zoom - 1) < .01:  # 舊版只存高度
            return int(saved)
        return None

    def place_bottom(event=None, force=False):
        height = vertical.winfo_height()
        if height < 50 or (getattr(vertical, '_placed', False) and not force): return
        wanted = saved_bottom_height() or app.notebook.winfo_reqheight()
        main_minimum = int(160 * app.appearance['scale'])
        vertical.sashpos(0, int(max(min(main_minimum, height * .4), height - wanted - 8)))
        vertical._placed = True
    app.place_bottom_panel = lambda: (shell.update_idletasks(), place_bottom(force=True))
    vertical.bind('<Configure>', place_bottom, add='+')

    def remember_bottom(event=None):
        try:
            if vertical.winfo_height() > 50:
                app.persist_preference('bottom_panel_height', dict(
                    height=int(vertical.winfo_height() - vertical.sashpos(0) - 8), zoom=app.appearance['zoom']))
        except tk.TclError: pass
    vertical.bind('<ButtonRelease-1>', remember_bottom, add='+')

    def relayout():
        """介面大小改變後重新配置：視窗最小尺寸、專輯卡片寬度、標題列、曲目提示與設定區高度。"""
        scale = app.appearance['scale']
        shell.minsize(min(int(900 * scale), shell.winfo_screenwidth() - 60),
                      min(int(650 * scale), shell.winfo_screenheight() - 100))
        shell.update_idletasks()
        for name in ('place_album_sash', 'fit_header', 'fit_track_hint'):
            if hasattr(app, name): getattr(app, name)()
        app.place_bottom_panel()
    app.relayout = relayout
    app.update_encoding_summary()
    app.update_verification_summary()


def _build_menu(app):
    menubar = tk.Menu(app.root)
    files = tk.Menu(menubar, tearoff=False)
    files.add_command(label='載入音檔…', accelerator='Ctrl+O', command=app.on_load_local)
    files.add_command(label='加入資料夾…', command=app.on_add_folder)
    files.add_separator()
    files.add_command(label='從 JSON 紀錄／舊備份還原…', command=app.on_restore_backup)
    files.add_command(label='匯出工作結果…', command=app.on_export_results)
    files.add_separator()
    files.add_command(label='結束', command=app.on_close)
    menubar.add_cascade(label='檔案', menu=files)
    tools = tk.Menu(menubar, tearoff=False)
    tools.add_command(label='搜尋專輯資訊', accelerator='F5', command=lambda: app.btn_read.invoke())
    tools.add_command(label='檢測光碟…', command=app.on_inspect_cd)
    tools.add_separator()
    tools.add_command(label='CD 檢測／校驗設定…', command=app.on_verification_settings)
    tools.add_command(label='進階編碼／常用預設…', command=app.on_encoding_settings)
    tools.add_command(label='檔名格式說明／預覽…', command=app.on_filename_settings)
    tools.add_command(label='查詢服務設定…', command=app.on_network_settings)
    tools.add_separator()
    tools.add_command(label='從 Discogs 查詢曲風…', accelerator='Ctrl+G', command=app.on_discogs_genre)
    tools.add_command(label='Discogs 設定…', command=app.on_discogs_settings)
    tools.add_separator()
    tools.add_command(label='設定精靈…', command=app.on_setup_wizard)
    menubar.add_cascade(label='工具', menu=tools)
    view = tk.Menu(menubar, tearoff=False)
    appearance = app.appearance
    app.var_theme = tk.StringVar(value=appearance['theme'])
    app.var_zoom = tk.StringVar(value=f"{appearance['zoom']:.2f}")
    for value, label in THEMES.items():
        view.add_radiobutton(label=f'外觀：{label}', value=value, variable=app.var_theme,
                             command=lambda: app.apply_appearance(theme=app.var_theme.get()))
    view.add_separator()
    for zoom in ZOOMS:
        view.add_radiobutton(label=f'介面大小：{round(zoom * 100)}%', value=f'{zoom:.2f}', variable=app.var_zoom,
                             command=lambda: app.apply_appearance(zoom=float(app.var_zoom.get())))
    view.add_separator()
    view.add_command(label='重設設定區高度', command=app.reset_bottom_panel)
    menubar.add_cascade(label='檢視', menu=view)
    app.root.config(menu=menubar)
    app.menubar = menubar
    app.root.bind_all('<Control-o>', lambda _: app.on_load_local())
    app.root.bind_all('<F5>', lambda _: app.btn_read.invoke())
    app.root.bind_all('<Control-g>', lambda _: app.on_discogs_genre())


def _build_header(app, parent):
    header = ttk.Frame(parent, style='Header.TFrame', padding=(12, 6))
    header.columnconfigure(1, weight=1)
    ttk.Label(header, text='CD Ripper Pro', style='AppTitle.TLabel').grid(row=0, column=0, sticky='w', padx=(0, 18))
    modes = ttk.Frame(header, style='Card.TFrame', padding=2)
    modes.grid(row=0, column=1, sticky='w')
    app.var_mode = tk.StringVar(value=MODES[0])
    app.mode_buttons = []
    for mode in MODES:
        button = ttk.Radiobutton(modes, text=mode, value=mode, variable=app.var_mode,
                                 style='Segment.TRadiobutton', command=app.on_mode_changed, takefocus=True)
        button.pack(side='left')
        app.mode_buttons.append(button)
    steps = ttk.Frame(header, style='Header.TFrame')
    steps.grid(row=0, column=2, sticky='e')
    app.step_labels = []
    for index, text in enumerate(STEPS, 1):
        if index > 1: ttk.Label(steps, text='›', style='HeaderMuted.TLabel').pack(side='left', padx=2)
        label = ttk.Label(steps, text=f'{index}  {text}', style='Step.TLabel')
        label.pack(side='left')
        app.step_labels.append(label)

    def fit_header(event=None):
        # 模式按鈕優先；放大後空間不足時先隱藏右側步驟指示。
        needed = sum(w.winfo_reqwidth() for w in header.grid_slaves() if w is not steps) + steps.winfo_reqwidth() + 60
        if needed > header.winfo_width():
            if steps.winfo_manager(): steps.grid_remove()
        elif not steps.winfo_manager():
            steps.grid()
    header.bind('<Configure>', fit_header, add='+')
    app.fit_header = fit_header
    return header


def _build_source_bar(app, parent):
    bar = ttk.Frame(parent, style='Card.TFrame', padding=(12, 8))
    bar.columnconfigure(5, weight=1)
    # 第一列：來源與主要搜尋動作
    app.cd_controls = ttk.Frame(bar, style='Plain.TFrame')
    app.cd_controls.grid(row=0, column=0, sticky='w')
    ttk.Label(app.cd_controls, text='光碟機', style='Card.TLabel').pack(side='left', padx=(0, 6))
    app.combo_drives = ttk.Combobox(app.cd_controls, state='readonly', width=5)
    app.combo_drives.pack(side='left')
    ttk.Button(app.cd_controls, text='重新整理', style='Small.TButton', command=app.refresh_drives).pack(side='left', padx=(6, 0))
    app.btn_inspect_cd = ttk.Button(app.cd_controls, text='檢測光碟…', style='Small.TButton', command=app.on_inspect_cd)
    app.btn_inspect_cd.pack(side='left', padx=(6, 0))
    app.cd_separator = ttk.Separator(bar, orient='vertical')
    app.cd_separator.grid(row=0, column=1, sticky='ns', padx=12)
    local = ttk.Frame(bar, style='Plain.TFrame')
    local.grid(row=0, column=2, sticky='w')
    app.btn_load_local = ttk.Button(local, text='載入音檔…', command=app.on_load_local)
    app.btn_load_local.pack(side='left')
    app.btn_folder = ttk.Button(local, text='加入資料夾…', command=app.on_add_folder)
    app.btn_folder.pack(side='left', padx=(6, 0))
    # 舊版「返回光碟模式」已由上方模式切換取代；保留物件供狀態邏輯使用，不顯示。
    app.btn_cd_mode = ttk.Button(local, text='返回光碟模式', command=app.on_switch_to_cd, state='disabled')
    search = ttk.Frame(bar, style='Plain.TFrame')
    search.grid(row=0, column=6, sticky='e')
    app.btn_manual = ttk.Button(search, text='自訂搜尋 iTunes…', command=app.on_manual_search)
    app.btn_manual.pack(side='left', padx=(0, 6))
    app.btn_read = ttk.Button(search, text='搜尋專輯資訊', style='Primary.TButton', command=app.on_read_cd)
    app.btn_read.pack(side='left')
    # 第二列：查詢來源（含 CD-Text）
    sources = ttk.Frame(bar, style='Plain.TFrame')
    sources.grid(row=1, column=0, columnspan=7, sticky='ew', pady=(8, 0))
    ttk.Label(sources, text='查詢來源', style='CardMuted.TLabel').pack(side='left', padx=(0, 8))
    app.cd_options = ttk.Frame(sources, style='Plain.TFrame')
    app.cd_options.pack(side='left')
    app.var_use_cdtext = tk.BooleanVar(value=bool(load_settings().get('use_cdtext', True)))
    ttk.Checkbutton(app.cd_options, text='CD-Text（光碟內建）', variable=app.var_use_cdtext, style='Card.TCheckbutton',
                    command=lambda: app.persist_preference('use_cdtext', app.var_use_cdtext.get())).pack(side='left', padx=(0, 10))
    # Discogs 只補充曲風，需要個人 token，預設關閉。
    app.source_vars = {key: tk.BooleanVar(value=key not in ('legacy', 'Discogs'))
                       for key in ('MusicBrainz', 'GnuDB', 'iTunes', 'Discogs', 'legacy')}
    selected = load_settings().get('metadata_sources')
    if isinstance(selected, list):
        for key, value in app.source_vars.items(): value.set(key in selected)
    labels = {'legacy': '舊 FreeDB（HTTP）', 'Discogs': 'Discogs 曲風'}
    for key, value in app.source_vars.items():
        check = ttk.Checkbutton(sources, text=labels.get(key, key), variable=value, style='Card.TCheckbutton',
                                command=app.on_discogs_toggle if key == 'Discogs' else app.persist_sources)
        check.pack(side='left', padx=(0, 10))
        if key == 'MusicBrainz': app.cd_options_before = check
    app.btn_network = ttk.Button(sources, text='查詢服務設定…', style='Small.TButton', command=app.on_network_settings)
    app.btn_network.pack(side='right')
    app.var_source_status = tk.StringVar(value='請放入音樂 CD 後按「搜尋專輯資訊」，或載入本機音檔。')
    return bar


def _build_main(app, parent):
    panes = ttk.Panedwindow(parent, orient='horizontal')
    # 左：專輯卡片
    album = ttk.Frame(panes, style='Card.TFrame', padding=10)
    panes.add(album, weight=0)
    album.columnconfigure(0, weight=1)
    album.rowconfigure(6, weight=1)
    app.lbl_cover = tk.Canvas(album, width=200, height=200, highlightthickness=1,
                              highlightbackground=COLORS['border'], background=COLORS['heading'])
    app.lbl_cover.grid(row=0, column=0, sticky='n')
    app.lbl_cover.bind('<Configure>', app.render_cover_preview)
    # 點封面即可選擇圖片（與「封面 ▾」選單的第一項相同）。
    app.lbl_cover.configure(cursor='hand2')
    app.lbl_cover.bind('<Button-1>', lambda _: app.btn_cover.cget('state') == 'normal' and app.on_select_cover())

    def fit_cover(event=None):
        # 封面維持正方形：取卡片寬度與「扣掉下方文字及按鈕後的剩餘高度」較小者；空間不足時隱藏，按鈕永遠完整可見。
        others = sum(w.winfo_reqheight() for w in album.grid_slaves() if w is not app.lbl_cover) + 40
        side = int(min(album.winfo_width() - 24, album.winfo_height() - others, 280))
        if side < 72:
            app.lbl_cover.grid_remove()
            return
        app.lbl_cover.grid()
        if abs(app.lbl_cover.winfo_reqwidth() - side) > 2:
            app.lbl_cover.config(width=side, height=side)
    album.bind('<Configure>', fit_cover, add='+')
    app.lbl_album_info = ttk.Label(album, text='尚未載入專輯', style='CardTitle.TLabel', wraplength=220, justify='left')
    app.lbl_album_info.grid(row=1, column=0, sticky='ew', pady=(10, 2))
    app.var_album_detail = tk.StringVar(value='搜尋後選擇最符合的版本，資訊會顯示在這裡。')
    detail = ttk.Label(album, textvariable=app.var_album_detail, style='CardMuted.TLabel', wraplength=220, justify='left')
    detail.grid(row=2, column=0, sticky='ew')
    album.bind('<Configure>', lambda event: [label.config(wraplength=max(120, event.width - 28))
                                             for label in (app.lbl_album_info, detail)], add='+')
    edit = ttk.Frame(album, style='Plain.TFrame')
    edit.grid(row=3, column=0, sticky='ew', pady=(10, 0))
    edit.columnconfigure((0, 1), weight=1)
    app.btn_edit = ttk.Button(edit, text='編輯資訊…', command=app.on_edit_meta, state='disabled')
    app.btn_edit.grid(row=0, column=0, sticky='ew', padx=(0, 3))
    cover_button = ttk.Menubutton(edit, text='封面', direction='below')
    cover_button.grid(row=0, column=1, sticky='ew', padx=(3, 0))
    cover_menu = tk.Menu(cover_button, tearoff=False)
    cover_button['menu'] = cover_menu
    app.btn_cover = _MenuItem(cover_button, cover_menu, '選擇圖片…', app.on_select_cover, 'disabled')
    app.btn_find_cover = _MenuItem(cover_button, cover_menu, '補查 iTunes 封面…', app.on_find_cover)
    app.btn_compare_cover = _MenuItem(cover_button, cover_menu, '比較／採用／匯出封面…', app.on_compare_cover)
    app.btn_reselect = ttk.Button(edit, text='重新選版本…', command=app.on_reselect_meta, state='disabled')
    app.btn_reselect.grid(row=1, column=0, sticky='ew', pady=(6, 0), padx=(0, 3))
    app.btn_inherit = ttk.Button(edit, text='沿用上一張', command=app.on_inherit_meta, state='disabled')
    app.btn_inherit.grid(row=1, column=1, sticky='ew', pady=(6, 0), padx=(3, 0))

    # 右：曲目表
    tracks = ttk.Frame(panes, style='Card.TFrame', padding=10)
    panes.add(tracks, weight=1)
    tracks.columnconfigure(0, weight=1)
    tracks.rowconfigure(1, weight=1)
    tools = ttk.Frame(tracks, style='Plain.TFrame')
    tools.grid(row=0, column=0, columnspan=2, sticky='ew', pady=(0, 6))
    ttk.Label(tools, text='曲目', style='CardSection.TLabel').pack(side='left')
    app.var_track_count = tk.StringVar()
    ttk.Label(tools, textvariable=app.var_track_count, style='CardMuted.TLabel').pack(side='left', padx=(8, 0))
    hint = ttk.Label(tools, text='Space 切換處理・Enter 編輯', style='CardMuted.TLabel')
    hint.pack(side='left', padx=(12, 0))

    def fit_hint(event=None):
        # 空間不足（例如介面放大）時先隱藏快捷鍵提示，避免和篩選欄擠在一起。
        others = sum(w.winfo_reqwidth() + 12 for w in tools.pack_slaves() if w is not hint)
        if others + hint.winfo_reqwidth() + 24 > tools.winfo_width():
            if hint.winfo_manager(): hint.pack_forget()
        elif not hint.winfo_manager():
            hint.pack(side='left', padx=(12, 0), after=tools.pack_slaves()[1])
    tools.bind('<Configure>', fit_hint, add='+')
    app.fit_track_hint = fit_hint
    ttk.Button(tools, text='全部略過', style='Small.TButton', command=lambda: app.set_track_selection(False)).pack(side='right')
    ttk.Button(tools, text='全選處理', style='Small.TButton', command=lambda: app.set_track_selection(True)).pack(side='right', padx=6)
    app.var_filter = tk.StringVar()
    ttk.Entry(tools, textvariable=app.var_filter, width=18).pack(side='right', padx=(0, 6))
    ttk.Label(tools, text='篩選', style='CardMuted.TLabel').pack(side='right', padx=(0, 6))
    app.var_filter.trace_add('write', lambda *_: app.refresh_track_table())
    app.track_tree = ttk.Treeview(tracks, columns=TRACK_COLUMNS, show='headings', selectmode='extended', height=6)
    labels = ('處理', '碟', '曲號', '曲名', '演出者', '音長', '來源規格', '來源檔名', '輸出檔名', '狀態')
    widths = (50, 40, 50, 220, 150, 60, 170, 160, 220, 90)
    for key, label, width in zip(TRACK_COLUMNS, labels, widths):
        app.track_tree.heading(key, text=label, anchor='center' if key in ('enabled', 'disc', 'num', 'length', 'status') else 'w')
        app.track_tree.column(key, width=width, minwidth=36, stretch=key in ('title', 'artist', 'source', 'target'),
                              anchor='center' if key in ('enabled', 'disc', 'num', 'length', 'status') else 'w')
    app.track_tree.tag_configure('skipped', foreground=COLORS['disabled_fg'])
    app.track_tree.tag_configure('odd', background=COLORS['zebra'])
    app.track_tree.grid(row=1, column=0, sticky='nsew')
    scroll = ttk.Scrollbar(tracks, orient='vertical', command=app.track_tree.yview)
    scroll.grid(row=1, column=1, sticky='ns')
    horizontal = ttk.Scrollbar(tracks, orient='horizontal', command=app.track_tree.xview)
    horizontal.grid(row=2, column=0, sticky='ew')
    app.track_tree.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
    app.track_tree.bind('<space>', app.toggle_selected_tracks)
    app.track_tree.bind('<Return>', lambda _: app.on_edit_meta())
    app.track_tree.bind('<Double-1>', lambda _: app.on_edit_meta())
    app.track_tree.bind('<<TreeviewSelect>>', app.on_track_selected)
    app.lbl_empty = ttk.Label(tracks, style='Empty.TLabel', anchor='center', justify='center')
    # 選取曲目時，在狀態列顯示來源路徑（不另佔一列，把高度留給曲目表）。
    app.var_path = tk.StringVar()
    app.var_path.trace_add('write', lambda *_: app.var_path.get() and app.lbl_status.config(text='已選取：' + app.var_path.get()))

    def place_sash(event=None, force=False):
        # 專輯卡片固定在舒適寬度（隨介面大小縮放），其餘空間給曲目表。
        width = panes.winfo_width()
        if (getattr(panes, '_sash_placed', False) and not force) or width <= 200: return
        scale = app.appearance['scale']
        panes.sashpos(0, int(min(max(250 * scale, min(320 * scale, width * .27)), width * .45)))
        panes._sash_placed = True
    panes.bind('<Configure>', place_sash)
    app.place_album_sash = lambda: place_sash(force=True)
    return panes


class _MenuItem:
    """讓選單項目提供與按鈕相同的 config(state=…) 介面；全部停用時一併停用選單按鈕。"""

    def __init__(self, button, menu, label, command, state='normal'):
        self.button, self.menu = button, menu
        menu.add_command(label=label, command=command, state=state)
        self.index = menu.index('end')
        self._sync()

    def config(self, **options):
        if 'state' in options:
            self.menu.entryconfigure(self.index, state=options['state'])
            self._sync()
    configure = config

    def cget(self, key):
        return str(self.menu.entrycget(self.index, key))

    def invoke(self):
        if self.cget('state') == 'normal': self.menu.invoke(self.index)

    def _sync(self):
        last = self.menu.index('end')
        states = [str(self.menu.entrycget(i, 'state')) for i in range(last + 1)] if last is not None else []
        self.button.config(state='normal' if 'normal' in states else 'disabled')


def _build_bottom(app, parent, fonts):
    app.notebook = ttk.Notebook(parent)
    settings = app.output_settings = ttk.Frame(app.notebook, style='Plain.TFrame', padding=(14, 10, 14, 8))
    app.notebook.add(settings, text='輸出設定')
    settings.columnconfigure(1, weight=1)
    settings.columnconfigure(5, weight=0)

    def label(text, row, column):
        ttk.Label(settings, text=text, style='CardMuted.TLabel').grid(row=row, column=column, sticky='w', padx=(0, 8), pady=4)

    # 左半：輸出位置、格式、檔名
    app.var_output = tk.StringVar(value=DEFAULT_OUTPUT_DIR)
    label('輸出資料夾', 0, 0)
    ttk.Entry(settings, textvariable=app.var_output).grid(row=0, column=1, sticky='ew', pady=4)
    ttk.Button(settings, text='瀏覽…', style='Small.TButton', command=app.browse_folder).grid(row=0, column=2, sticky='w', padx=(6, 0))
    label('輸出格式', 1, 0)
    format_row = ttk.Frame(settings, style='Plain.TFrame')
    format_row.grid(row=1, column=1, columnspan=2, sticky='ew')
    app.combo_format = ttk.Combobox(format_row, values=['m4a', 'flac', 'mp3', 'wav', 'aac'], state='readonly', width=7)
    app.combo_format.current(0)
    app.combo_format.pack(side='left')
    app.combo_format.bind('<<ComboboxSelected>>', lambda _: app.update_encoding_summary())
    app.btn_encoding = ttk.Button(format_row, text='進階編碼…', style='Small.TButton', command=app.on_encoding_settings)
    app.btn_encoding.pack(side='left', padx=6)
    app.var_encoding_summary = tk.StringVar()
    encoding_summary = ttk.Label(settings, textvariable=app.var_encoding_summary, style='CardMuted.TLabel', justify='left')
    encoding_summary.grid(row=2, column=1, columnspan=2, sticky='ew', pady=(0, 4))
    # 摘要較長或介面放大時自動換行，不被右側選項截斷。
    encoding_summary.bind('<Configure>', lambda event: encoding_summary.configure(wraplength=max(120, event.width)), add='+')
    app.var_filename_template = tk.StringVar(value=load_filename_template())
    app.var_filename_template.trace_add('write', lambda *_: app.refresh_track_table())
    label('檔名格式', 3, 0)
    ttk.Entry(settings, textvariable=app.var_filename_template).grid(row=3, column=1, sticky='ew', pady=4)
    app.btn_filename = ttk.Button(settings, text='說明／預覽…', style='Small.TButton', command=app.on_filename_settings)
    app.btn_filename.grid(row=3, column=2, sticky='w', padx=(6, 0))

    divider = ttk.Separator(settings, orient='vertical')
    divider.grid(row=0, column=3, rowspan=4, sticky='ns', padx=18)

    # 右半：處理選項
    app.var_conflict = tk.StringVar(value='略過衝突')
    app.var_cover_action = tk.StringVar(value='保留原圖')
    options = ttk.Frame(settings, style='Plain.TFrame')
    options.grid(row=0, column=4, rowspan=4, sticky='nw')
    for row, (text, variable, values) in enumerate((('檔名衝突', app.var_conflict, ['略過衝突', '自動加流水號']),
                                                   ('封面處理', app.var_cover_action, ['保留原圖', '替換正面', '移除正面']))):
        ttk.Label(options, text=text, style='CardMuted.TLabel').grid(row=row, column=0, sticky='w', padx=(0, 8), pady=4)
        choices = ttk.Combobox(options, textvariable=variable, values=values, state='readonly', width=13)
        choices.grid(row=row, column=1, sticky='w', pady=4)
        if variable is app.var_cover_action: choices.bind('<<ComboboxSelected>>', app.on_cover_action)
    ttk.Label(options, text='抓軌元件', style='CardMuted.TLabel').grid(row=0, column=2, sticky='w', padx=(16, 8))
    app.combo_freac = ttk.Combobox(options, values=app.engine.get_supported_freac_encoders(), state='readonly', width=12)
    app.combo_freac.current(0)
    app.combo_freac.grid(row=0, column=3, sticky='w')
    app.var_rename = tk.BooleanVar(value=True)
    app.var_rename.trace_add('write', lambda *_: app.refresh_track_table())
    app.var_auto_eject = tk.BooleanVar(value=True)
    checks = ttk.Frame(options, style='Plain.TFrame')
    checks.grid(row=1, column=2, columnspan=2, sticky='w', padx=(16, 0))
    ttk.Checkbutton(checks, text='本機寫入後依格式改名', variable=app.var_rename, style='Card.TCheckbutton').pack(side='left')
    ttk.Checkbutton(checks, text='完成後退片', variable=app.var_auto_eject, style='Card.TCheckbutton',
                    command=lambda: app.persist_preference('auto_eject', app.var_auto_eject.get())).pack(side='left', padx=(12, 0))
    verify = ttk.Frame(options, style='Plain.TFrame')
    verify.grid(row=2, column=0, columnspan=4, sticky='w', pady=4)
    app.btn_verification = ttk.Button(verify, text='CD 檢測／校驗設定…', style='Small.TButton', command=app.on_verification_settings)
    app.btn_verification.pack(side='left')
    app.var_verification_summary = tk.StringVar()
    verify_summary = ttk.Label(verify, textvariable=app.var_verification_summary, style='CardMuted.TLabel',
                               wraplength=int(370 * fonts['scale']), justify='left')
    verify_summary.pack(side='left', padx=(8, 0))
    app.verify_summary_label = verify_summary

    def reflow(event):
        # 視窗太窄時，把「處理選項」移到輸出設定下方，避免被擠出畫面。
        narrow = event.width < int(400 * app.appearance['scale']) + options.winfo_reqwidth()
        if narrow and options.grid_info().get('row') != 4:
            divider.grid_remove()
            options.grid(row=4, column=0, columnspan=3, rowspan=1, sticky='w', pady=(6, 0))
        elif not narrow and options.grid_info().get('row') != 0:
            divider.grid()
            options.grid(row=0, column=4, columnspan=1, rowspan=4, sticky='nw', pady=0)
        else:
            return
        # 版面換行後設定區的高度改變，重新配置讓內容完整顯示。
        settings.after_idle(app.place_bottom_panel)
    settings.bind('<Configure>', reflow, add='+')

    # 工作佇列
    queue = ttk.Frame(app.notebook, style='Plain.TFrame', padding=(10, 8, 10, 6))
    app.notebook.add(queue, text='工作佇列')
    queue.columnconfigure(0, weight=1)
    queue.rowconfigure(0, weight=1)
    app.queue_tree = ttk.Treeview(queue, columns=('name', 'mode', 'state', 'result'), show='headings', height=2)
    for key, text, width in zip(('name', 'mode', 'state', 'result'), ('專輯／工作', '模式', '狀態', '結果'), (220, 110, 120, 420)):
        app.queue_tree.heading(key, text=text, anchor='w')
        app.queue_tree.column(key, width=width, stretch=key in ('name', 'result'))
    app.queue_tree.grid(row=0, column=0, sticky='nsew')
    queue_scroll = ttk.Scrollbar(queue, orient='vertical', command=app.queue_tree.yview)
    queue_scroll.grid(row=0, column=1, sticky='ns')
    app.queue_tree.configure(yscrollcommand=queue_scroll.set)
    buttons = ttk.Frame(queue, style='Plain.TFrame')
    buttons.grid(row=2, column=0, sticky='ew', pady=(8, 0))
    app.btn_queue_run = ttk.Button(buttons, text='執行佇列', command=app.on_run_queue)
    app.btn_queue_run.pack(side='left')
    app.btn_retry = ttk.Button(buttons, text='重試失敗項目', command=app.on_retry_failed)
    app.btn_retry.pack(side='left', padx=6)
    ttk.Button(buttons, text='移除選取的待執行工作', command=app.on_remove_jobs).pack(side='left')
    ttk.Button(buttons, text='匯出結果…', command=app.on_export_results).pack(side='right')
    app.btn_restore = ttk.Button(buttons, text='從紀錄還原…', command=app.on_restore_backup)
    app.btn_restore.pack(side='right', padx=6)

    # 作業紀錄
    log = ttk.Frame(app.notebook, style='Plain.TFrame', padding=1)
    app.notebook.add(log, text='作業紀錄')
    app.txt_log = scrolledtext.ScrolledText(log, height=4, state='disabled', relief='flat', borderwidth=0,
                                            font=(fonts['mono'], max(7, round(9 * fonts['zoom']))), background=COLORS['surface'],
                                            foreground=COLORS['text'], padx=8, pady=6)
    app.txt_log.pack(fill='both', expand=True)
    return app.notebook


def _build_status(app, parent):
    status = ttk.Frame(parent)
    status.columnconfigure(0, weight=1)
    app.lbl_status = ttk.Label(status, text='就緒', style='Muted.TLabel', anchor='w')
    app.lbl_status.grid(row=0, column=0, sticky='ew', padx=(0, 12))
    ttk.Label(status, text='單曲', style='Muted.TLabel').grid(row=0, column=1, padx=(0, 6))
    app.progress_track = ttk.Progressbar(status, length=160)
    app.progress_track.grid(row=0, column=2, padx=(0, 14))
    ttk.Label(status, text='整批', style='Muted.TLabel').grid(row=0, column=3, padx=(0, 6))
    app.progress_total = ttk.Progressbar(status, length=160)
    app.progress_total.grid(row=0, column=4)
    return status


def _build_actions(app, parent):
    actions = ttk.Frame(parent)
    actions.columnconfigure(2, weight=1)
    app.btn_stop = ttk.Button(actions, text='取消目前作業', style='Danger.TButton', command=app.on_stop, state='disabled')
    app.btn_stop.grid(row=0, column=0, sticky='w')
    app.btn_stop_after = ttk.Button(actions, text='本工作完成後停止', command=app.on_stop_after_job, state='disabled')
    app.btn_stop_after.grid(row=0, column=1, sticky='w', padx=(6, 0))
    ttk.Label(actions, text='Created by tim_good_music', style='Credit.TLabel').grid(row=0, column=2, sticky='e', padx=12)
    app.btn_queue_add = ttk.Button(actions, text='預覽並加入佇列', command=app.on_queue_add)
    app.btn_queue_add.grid(row=0, column=3, sticky='e')
    app.btn_start = ttk.Button(actions, text='預覽並開始', style='Primary.TButton', command=app.on_start_rip, state='disabled')
    app.btn_start.grid(row=0, column=4, sticky='e', padx=(6, 0))
    return actions
