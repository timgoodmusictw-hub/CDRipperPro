"""介面主題：極簡、清楚的層級；顏色集中在這裡，元件只引用樣式名稱。

配色依 ui-ux-pro-max 設計系統（Minimalism & Swiss Style／青綠主色），並為 Windows 桌面調整：
淺色主色按鈕為白字配深青綠（對比 5.4:1）；深色主色按鈕為深字配亮青綠。次要文字對卡片底色對比皆高於 4.5:1。
apply_theme 可重複呼叫，用來切換深淺色與介面大小；COLORS 會就地更新，其他模組讀到的永遠是目前配色。
"""
import ctypes
import itertools
import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

LIGHT = dict(
    bg='#F3F6F6',            # 視窗底色
    surface='#FFFFFF',       # 卡片／表格
    zebra='#FAFCFC',         # 表格隔列
    border='#D3DEDD',
    heading='#EDF2F2',       # 表頭、進度條底
    text='#1E2A2D',
    muted='#55666B',         # 次要文字（白底對比 5.9:1）
    primary='#0F766E',       # 主要動作（白字對比 5.4:1）
    on_primary='#FFFFFF',
    primary_hover='#115E59',
    primary_pressed='#134E4A',
    primary_soft='#DDF2EF',  # 選取中的分頁／模式
    select='#CCEBE7',        # 表格選取列
    danger='#B42318',
    disabled_bg='#E4EAEA',
    disabled_fg='#7D8C90',
    success='#167A3E',
    warning='#9A5B00',
)
DARK = dict(
    bg='#121719',
    surface='#1B2225',
    zebra='#1F272A',
    border='#33403F',
    heading='#232C2F',
    text='#E3EAEA',
    muted='#A0B0B3',         # 卡片底對比 7.0:1
    primary='#2BB3A3',       # 卡片底對比 6.5:1
    on_primary='#06201D',    # 主色按鈕文字對比 7.6:1
    primary_hover='#38C7B6',
    primary_pressed='#239587',
    primary_soft='#173B37',
    select='#21504A',
    danger='#FF8A80',
    disabled_bg='#252F32',
    disabled_fg='#6E7E82',
    success='#5DD68A',
    warning='#F2B65A',
)
COLORS = dict(LIGHT)
THEMES = {'system': '跟隨 Windows', 'light': '淺色', 'dark': '深色'}
ZOOMS = (0.9, 1.0, 1.15, 1.3)
_element_ids = itertools.count(1)


def system_prefers_dark():
    """讀取 Windows「應用程式模式」；無法判斷時視為淺色。"""
    if sys.platform != 'win32': return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
            return winreg.QueryValueEx(key, 'AppsUseLightTheme')[0] == 0
    except OSError:
        return False


def normalize_appearance(theme, zoom):
    theme = theme if theme in THEMES else 'system'
    try: zoom = min(ZOOMS, key=lambda z: abs(z - float(zoom)))
    except (TypeError, ValueError): zoom = 1.0
    return theme, zoom


def _family(root, candidates):
    available = {name.casefold() for name in tkfont.families(root)}
    return next((name for name in candidates if name.casefold() in available), 'TkDefaultFont')


def _check_images(root, size):
    """以 4 倍解析度繪製後縮小，取得平滑的勾選框圖示。"""
    from PIL import Image, ImageDraw, ImageTk
    c = COLORS
    gap = max(6, round(size * .38))

    def draw(fill, outline, check=None):
        big = size * 4
        image = Image.new('RGBA', (big + gap * 4, big), (0, 0, 0, 0))
        pen = ImageDraw.Draw(image)
        pen.rounded_rectangle((4, 4, big - 5, big - 5), radius=big // 5, fill=fill, outline=outline, width=max(4, big // 14))
        if check:
            pen.line([(big * .26, big * .52), (big * .43, big * .69), (big * .75, big * .33)],
                     fill=check, width=max(6, big // 9), joint='curve')
        return ImageTk.PhotoImage(image.resize((size + gap, size), Image.LANCZOS), master=root)

    return dict(off=draw(c['surface'], c['muted']), hover=draw(c['primary_soft'], c['primary']),
                on=draw(c['primary'], c['primary'], c['on_primary']),
                disabled_off=draw(c['disabled_bg'], c['border']),
                disabled_on=draw(c['border'], c['border'], c['disabled_fg']))


def set_dark_title_bar(window, dark):
    """Windows 10 20H1 以上可讓標題列跟著深色模式；其他環境略過。"""
    if sys.platform != 'win32': return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE（新／舊版編號）
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except (AttributeError, OSError, tk.TclError):
        pass


def _refresh_classic_widgets(root):
    """非 ttk 元件（選單、文字框、畫布、清單、視窗本身）不吃 ttk 樣式，需逐一更新。"""
    c = COLORS
    settings = {
        'Tk': dict(background=c['bg']), 'Toplevel': dict(background=c['bg']),
        'Canvas': dict(background=c['bg'], highlightbackground=c['border']),
        'Text': dict(background=c['surface'], foreground=c['text'], insertbackground=c['text'],
                     selectbackground=c['select'], selectforeground=c['text']),
        'Listbox': dict(background=c['surface'], foreground=c['text'], selectbackground=c['select'],
                        selectforeground=c['text']),
        'Menu': dict(background=c['surface'], foreground=c['text'], activebackground=c['select'],
                     activeforeground=c['text'], disabledforeground=c['disabled_fg'], selectcolor=c['primary']),
    }
    pending = [root]
    while pending:
        widget = pending.pop()
        options = settings.get(widget.winfo_class())
        if options:
            try: widget.configure(**options)
            except tk.TclError: pass
        pending.extend(widget.winfo_children())
    # 之後才建立的對話框、下拉清單也套用相同配色。
    for pattern, value in (('*Toplevel.background', c['bg']), ('*Canvas.background', c['bg']),
                           ('*Canvas.highlightBackground', c['border']),
                           ('*Text.background', c['surface']), ('*Text.foreground', c['text']),
                           ('*Text.insertBackground', c['text']), ('*Text.selectBackground', c['select']),
                           ('*Text.selectForeground', c['text']),
                           ('*Listbox.background', c['surface']), ('*Listbox.foreground', c['text']),
                           ('*Listbox.selectBackground', c['select']), ('*Listbox.selectForeground', c['text']),
                           ('*Menu.background', c['surface']), ('*Menu.foreground', c['text']),
                           ('*Menu.activeBackground', c['select']), ('*Menu.activeForeground', c['text']),
                           ('*Menu.disabledForeground', c['disabled_fg']), ('*Menu.selectColor', c['primary'])):
        root.option_add(pattern, value, 80)


def apply_theme(root, theme='system', zoom=1.0):
    """套用（或切換）主題與介面大小；回傳字型與縮放資訊。"""
    theme, zoom = normalize_appearance(theme, zoom)
    dark = theme == 'dark' or (theme == 'system' and system_prefers_dark())
    COLORS.clear()
    COLORS.update(DARK if dark else LIGHT)
    c = COLORS
    style = ttk.Style(root)
    style.theme_use('clam')
    family = _family(root, ('Microsoft JhengHei UI', 'Microsoft JhengHei', 'Segoe UI'))
    mono = _family(root, ('Cascadia Mono', 'Consolas', 'Courier New'))

    def pt(size): return max(7, round(size * zoom))
    def px(size): return max(1, round(size * zoom))
    for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont', 'TkTooltipFont', 'TkFixedFont'):
        try: tkfont.nametofont(name, root).configure(family=mono if name == 'TkFixedFont' else family, size=pt(10))
        except tk.TclError: pass
    base, small = (family, pt(10)), (family, pt(9))
    bold, title = (family, pt(10), 'bold'), (family, pt(13), 'bold')
    dpi = max(1, root.winfo_fpixels('1i') / 96)
    scale = dpi * zoom

    root.configure(background=c['bg'])
    root.option_add('*Menu.font', base, 80)
    root.option_add('*TCombobox*Listbox.font', base, 80)
    _refresh_classic_widgets(root)

    style.configure('.', background=c['bg'], foreground=c['text'], font=base, bordercolor=c['border'],
                    lightcolor=c['surface'], darkcolor=c['border'], troughcolor=c['heading'],
                    focuscolor=c['primary'], selectbackground=c['select'], selectforeground=c['text'],
                    insertcolor=c['text'], fieldbackground=c['surface'])
    style.map('.', foreground=[('disabled', c['disabled_fg'])])

    # 版面容器
    style.configure('TFrame', background=c['bg'])
    style.configure('Card.TFrame', background=c['surface'], relief='solid', borderwidth=1, bordercolor=c['border'])
    style.configure('Plain.TFrame', background=c['surface'])
    style.configure('Header.TFrame', background=c['surface'])
    style.configure('TLabelframe', background=c['bg'], bordercolor=c['border'])
    style.configure('TLabelframe.Label', background=c['bg'], foreground=c['text'], font=bold)

    # 文字層級
    style.configure('TLabel', background=c['bg'], foreground=c['text'], font=base)
    style.configure('Muted.TLabel', foreground=c['muted'], font=small)
    style.configure('Credit.TLabel', foreground=c['muted'], font=(family, pt(8)))
    for prefix, background in (('Card', c['surface']), ('Header', c['surface'])):
        style.configure(f'{prefix}.TLabel', background=background, foreground=c['text'], font=base)
        style.configure(f'{prefix}Muted.TLabel', background=background, foreground=c['muted'], font=small)
        style.configure(f'{prefix}Title.TLabel', background=background, foreground=c['text'], font=title)
        style.configure(f'{prefix}Section.TLabel', background=background, foreground=c['text'], font=bold)
    style.configure('PageTitle.TLabel', background=c['bg'], foreground=c['text'], font=title)
    style.configure('Section.TLabel', background=c['bg'], foreground=c['text'], font=bold)
    style.configure('AppTitle.TLabel', background=c['surface'], foreground=c['primary'], font=(family, pt(14), 'bold'))
    style.configure('Empty.TLabel', background=c['surface'], foreground=c['muted'], font=(family, pt(11)), justify='center')
    style.configure('Error.TLabel', background=c['bg'], foreground=c['danger'], font=base)
    style.configure('Accent.TLabel', background=c['bg'], foreground=c['primary'], font=base)
    style.configure('Step.TLabel', background=c['surface'], foreground=c['disabled_fg'], font=small, padding=(px(6), 2))
    style.configure('StepDone.TLabel', background=c['surface'], foreground=c['success'], font=small, padding=(px(6), 2))
    style.configure('StepActive.TLabel', background=c['primary_soft'], foreground=c['primary'],
                    font=(family, pt(9), 'bold'), padding=(px(8), 2))

    # 按鈕：次要（卡片底）、主要（青綠）、危險（紅字）
    style.configure('TButton', background=c['surface'], foreground=c['text'], bordercolor=c['border'],
                    lightcolor=c['surface'], darkcolor=c['surface'], padding=(px(12), px(5)), focusthickness=1,
                    focuscolor=c['primary'], font=base)
    style.map('TButton', background=[('disabled', c['surface']), ('pressed', c['select']), ('active', c['heading'])],
              bordercolor=[('disabled', c['heading']), ('focus', c['primary']), ('active', c['primary'])],
              lightcolor=[('pressed', c['select']), ('active', c['heading'])],
              darkcolor=[('pressed', c['select']), ('active', c['heading'])])
    style.configure('Primary.TButton', background=c['primary'], foreground=c['on_primary'], bordercolor=c['primary'],
                    lightcolor=c['primary'], darkcolor=c['primary'], font=bold, padding=(px(16), px(6)))
    style.map('Primary.TButton',
              background=[('disabled', c['disabled_bg']), ('pressed', c['primary_pressed']), ('active', c['primary_hover'])],
              foreground=[('disabled', c['disabled_fg'])],
              bordercolor=[('disabled', c['border']), ('focus', c['primary_pressed'])],
              lightcolor=[('disabled', c['disabled_bg']), ('pressed', c['primary_pressed']), ('active', c['primary_hover'])],
              darkcolor=[('disabled', c['disabled_bg']), ('pressed', c['primary_pressed']), ('active', c['primary_hover'])])
    style.configure('TMenubutton', background=c['surface'], foreground=c['text'], bordercolor=c['border'],
                    lightcolor=c['surface'], darkcolor=c['surface'], padding=(px(12), px(5)), arrowcolor=c['muted'],
                    relief='solid', font=base)
    style.map('TMenubutton', background=[('disabled', c['surface']), ('pressed', c['select']), ('active', c['heading'])],
              bordercolor=[('disabled', c['heading']), ('active', c['primary'])])
    style.configure('Danger.TButton', foreground=c['danger'])
    style.configure('Small.TButton', padding=(px(8), px(2)), font=small)

    # 模式切換：分段按鈕
    style.layout('Segment.TRadiobutton', style.layout('Toolbutton'))
    style.configure('Segment.TRadiobutton', background=c['surface'], foreground=c['muted'], padding=(px(14), px(6)),
                    font=base, bordercolor=c['border'], relief='flat', anchor='center')
    style.map('Segment.TRadiobutton',
              background=[('selected', c['primary_soft']), ('active', c['heading'])],
              foreground=[('disabled', c['disabled_fg']), ('selected', c['primary']), ('active', c['text'])],
              font=[('selected', bold)])

    # 勾選框與單選鈕：以圖片繪製，取代 clam 主題的「X」；每次套用建立新元素以更新顏色與大小。
    images = _check_images(root, max(14, round(16 * scale)))
    root._cdripper_theme_images = images
    element = f'Modern{next(_element_ids)}.indicator'
    style.element_create(element, 'image', images['off'],
                         ('disabled', 'selected', images['disabled_on']), ('disabled', images['disabled_off']),
                         ('selected', images['on']), ('active', images['hover']), sticky='w')
    style.layout('TCheckbutton', [('Checkbutton.padding', {'sticky': 'nswe', 'children': [
        (element, {'side': 'left', 'sticky': ''}),
        ('Checkbutton.focus', {'side': 'left', 'sticky': 'w', 'children': [('Checkbutton.label', {'sticky': 'nswe'})]})]})])
    style.layout('Card.TCheckbutton', style.layout('TCheckbutton'))
    for name, background in (('TCheckbutton', c['bg']), ('Card.TCheckbutton', c['surface']),
                             ('TRadiobutton', c['bg']), ('Card.TRadiobutton', c['surface'])):
        style.configure(name, background=background, foreground=c['text'], padding=(0, 2), focuscolor=background,
                        font=base, indicatorbackground=c['surface'], indicatorforeground=c['primary'])
        style.map(name, background=[('active', background)], focuscolor=[('focus', c['primary'])],
                  indicatorbackground=[('selected', c['surface'])])

    # 輸入欄位
    for name in ('TEntry', 'TCombobox', 'TSpinbox'):
        style.configure(name, fieldbackground=c['surface'], background=c['surface'], foreground=c['text'],
                        bordercolor=c['border'], lightcolor=c['surface'], darkcolor=c['surface'],
                        padding=(px(6), px(3)), arrowcolor=c['muted'], insertcolor=c['text'])
        style.map(name, bordercolor=[('focus', c['primary'])], lightcolor=[('focus', c['primary'])],
                  fieldbackground=[('disabled', c['disabled_bg']), ('readonly', c['surface'])],
                  foreground=[('disabled', c['disabled_fg'])],
                  selectbackground=[('focus', c['select'])], selectforeground=[('focus', c['text'])])

    # 表格
    style.configure('Treeview', background=c['surface'], fieldbackground=c['surface'], foreground=c['text'],
                    bordercolor=c['border'], lightcolor=c['surface'], darkcolor=c['surface'],
                    rowheight=max(round(24 * zoom), int(27 * scale)), font=base)
    style.map('Treeview', background=[('selected', c['select'])], foreground=[('selected', c['text'])])
    style.configure('Treeview.Heading', background=c['heading'], foreground=c['muted'], font=bold, relief='flat',
                    bordercolor=c['border'], lightcolor=c['heading'], darkcolor=c['heading'], padding=(px(6), px(4)))
    style.map('Treeview.Heading', background=[('active', c['primary_soft'])])

    # 分頁
    style.configure('TNotebook', background=c['bg'], bordercolor=c['border'], tabmargins=(0, 4, 0, 0))
    style.configure('TNotebook.Tab', background=c['bg'], foreground=c['muted'], padding=(px(16), px(6)),
                    bordercolor=c['border'], lightcolor=c['bg'], font=base)
    style.map('TNotebook.Tab', background=[('selected', c['surface'])], foreground=[('selected', c['primary'])],
              lightcolor=[('selected', c['surface'])], font=[('selected', bold)])

    # 進度條、捲軸、分隔線
    style.configure('Horizontal.TProgressbar', background=c['primary'], troughcolor=c['heading'],
                    bordercolor=c['heading'], lightcolor=c['primary'], darkcolor=c['primary'], thickness=px(8))
    for orient in ('Vertical', 'Horizontal'):
        style.configure(f'{orient}.TScrollbar', background=c['heading'], troughcolor=c['surface'],
                        bordercolor=c['surface'], arrowcolor=c['muted'], lightcolor=c['heading'], darkcolor=c['heading'])
        style.map(f'{orient}.TScrollbar', background=[('active', c['border'])])
    style.configure('TSeparator', background=c['border'])
    style.configure('TPanedwindow', background=c['bg'])
    style.configure('Sash', sashthickness=px(8), gripcount=0, background=c['bg'], lightcolor=c['bg'], bordercolor=c['bg'])

    set_dark_title_bar(root, dark)
    if not getattr(root, '_cdripper_title_hook', False):
        # 之後開啟的對話框也跟著目前的深淺色設定標題列。
        root.bind_class('Toplevel', '<Map>', lambda event: event.widget.winfo_class() == 'Toplevel' and
                        set_dark_title_bar(event.widget, getattr(root, '_cdripper_appearance', {}).get('dark', False)), add='+')
        root._cdripper_title_hook = True
    root._cdripper_appearance = dict(theme=theme, zoom=zoom, dark=dark)
    return dict(family=family, mono=mono, scale=scale, zoom=zoom, dark=dark, theme=theme)
