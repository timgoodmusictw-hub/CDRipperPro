import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext, simpledialog
import threading
import time
import os
import requests
import urllib.parse
from io import BytesIO
import copy
import json
import uuid
from pathlib import Path
from PIL import Image, ImageTk, ImageOps
from config import DEFAULT_OUTPUT_DIR, DISCID_DLL, DEFAULT_FILENAME_TEMPLATE, UA_VER
from engine import (AudioRipperEngine, validate_metadata, effective_metadata, tag_title,
                    keep_missing_number, sorted_track_metadata, filename_values)
from metadata import (MetadataManager, iTunesQueryEngine, suggest_local_mapping, apply_local_mapping,
                      cover_status, cover_detail)
from utils import (natural_filename_key, user_data_dir, FILENAME_FIELDS, validate_filename_template,
                   format_track_filename, load_filename_template, save_filename_template)
from utils import load_settings, save_settings
from encoding import PROFILES, DEFAULT_ENCODING, validate_encoding, encoding_summary
from cd_offset import read_speed_label
from artwork import embedded_pictures
from dialogs import EncodingDialog, CoverCompareDialog, VerificationDialog, HealthDialog, GenreDialog
from genres import clean_genre, unique_genres, load_genre_history, remember_genres
from health import health_options
from verification import (verification_preferences, cd_track_status,
                          VERIFICATION_SETTINGS_REVISION)
from workspace import build_workspace
from theme import COLORS, apply_theme
from discogs import DiscogsClient, DiscogsError, discogs_settings
from discogs_dialogs import DiscogsGenreDialog, DiscogsSettingsDialog
from jobs import retry_job, redact_report, result_summary
from fileops import restore_backup
from networking import get as http_get, query_context, check_cancelled

# 這些欄位只描述版本來源或清單排序，不屬於使用者編輯的內容。
VERSION_LABEL_KEYS = ('source', '_saved_edit', '_edit_origin', '_match_basis', '_track_delta', '_duration_delta')
MAX_SAVED_VERSIONS = 5


def version_key(meta):
    """比較兩份專輯資料的內容（含曲目、封面路徑與封面處理方式）是否相同。"""
    return json.dumps({k: v for k, v in meta.items() if k not in VERSION_LABEL_KEYS},
                      sort_keys=True, ensure_ascii=False, default=str)


class CandidateSelectionDialog(tk.Toplevel):
    def __init__(self, parent, candidates):
        super().__init__(parent)
        self.title("選擇專輯資訊版本")
        self.geometry(f'{min(1150, parent.winfo_screenwidth()-60)}x{min(540, parent.winfo_screenheight()-90)}')
        self.candidates = candidates
        self.selected_data = None
        self.setup_ui()
        self.transient(parent); self.grab_set()

    def setup_ui(self):
        ttk.Label(self, text="找到多筆資料，請選擇最符合的一張 (請核對軌數與 Disc)：", padding=(10, 10, 10, 0)).pack(fill="x")
        ttk.Label(self, text='封面：✓ 有＝資料來源附帶封面，選定後直接套用　△ 可能＝選定後再補查，不一定找得到　— 無＝沒有封面',
                  style='Muted.TLabel', padding=(10, 2, 10, 6)).pack(fill='x')
        columns = ("source", "artist", "album", "disc", "tracks", 'cover', 'basis', 'delta', 'year', 'country', 'label', 'catalog')
        self.tree = ttk.Treeview(self, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("source", text="來源 (版本/碟號)")
        self.tree.heading("artist", text="演出者")
        self.tree.heading("album", text="專輯名稱")
        self.tree.heading("disc", text="碟號")
        self.tree.heading("tracks", text="軌數")
        for key, label in [('basis', '比對依據'), ('delta', '軌數差'), ('year', '年份'), ('country', '國家'), ('label', '廠牌'), ('catalog', '目錄號')]:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=90, minwidth=40)
        
        self.tree.column("source", width=200)
        self.tree.column("artist", width=120)
        self.tree.column("album", width=180)
        self.tree.column("disc", width=50)
        self.tree.column("tracks", width=50)
        self.tree.heading('cover', text='封面')
        self.tree.column('cover', width=110, minwidth=60)

        marks = {'yes': '✓', 'maybe': '△', 'no': '—'}
        for i, c in enumerate(self.candidates):
            disc_info = f"{c.get('disc', '1')}/{c.get('total_discs', '1')}"
            code, label = cover_status(c)
            self.tree.insert("", "end", iid=str(i), values=(
                c.get("source", "Unknown"),
                c.get("artist", ""),
                c.get("album", ""),
                disc_info,
                len(c.get("tracks", [])), f'{marks[code]} {label}', c.get('_match_basis', ''), c.get('_track_delta', ''), c.get('year', ''),
                c.get('country', ''), c.get('label', ''), c.get('catalog_number', '')
            ))
        self.tree.pack(fill="both", expand=True, padx=10, pady=5)
        scroll = ttk.Scrollbar(self, orient='horizontal', command=self.tree.xview)
        scroll.pack(fill='x', padx=10)
        self.tree.configure(xscrollcommand=scroll.set)
        self.detail = tk.StringVar(value='音長估算與關鍵字皆需人工核對；軌數相符不代表同一壓片版本。')
        ttk.Entry(self, textvariable=self.detail, state='readonly').pack(fill='x', padx=10, pady=4)
        self.tree.bind('<<TreeviewSelect>>', self.on_preview)
        self.tree.bind("<Double-1>", self.on_confirm)
        
        frame_btn = ttk.Frame(self, padding=10)
        frame_btn.pack(fill="x")
        ttk.Button(frame_btn, text="選擇此版本", command=self.on_confirm).pack(side="right", padx=5)
        ttk.Button(frame_btn, text="取消", command=self.destroy).pack(side="right", padx=5)

    def on_confirm(self, event=None):
        sel = self.tree.selection()
        if not sel: return
        idx = int(sel[0])
        self.selected_data = self.candidates[idx]
        self.destroy()

    def on_preview(self, event=None):
        selected = self.tree.selection()
        if selected:
            item = self.candidates[int(selected[0])]
            difference = item.get('_duration_delta')
            self.detail.set(f"版本 ID：{item.get('release_id') or item.get('collection_id') or '未提供'}｜音長差：" +
                            (f'{difference:+.1f} 秒' if difference is not None else '無足夠資料') +
                            f'｜封面：{cover_detail(item)}｜請核對版本與曲目')

class CoverSelectionDialog(tk.Toplevel):
    def __init__(self, parent, artist, album):
        super().__init__(parent)
        self.title("選擇專輯封面")
        self.geometry("800x450") # 加寬視窗以容納更多圖片
        self.artist = artist
        self.album = album
        self.selected_url = None
        self.images = [] 
        self.closed = threading.Event()
        
        self.lbl_status = ttk.Label(self, text="正在搜尋網路封面...", font=("Microsoft JhengHei", 12))
        self.lbl_status.pack(pady=10)
        
        self.frame_grid = ttk.Frame(self)
        self.frame_grid.pack(fill="both", expand=True, padx=10, pady=10)
        
        frame_btn = ttk.Frame(self)
        frame_btn.pack(pady=10)
        ttk.Button(frame_btn, text="略過 (不使用封面)", command=self.destroy).pack()

        self.transient(parent); self.grab_set()
        runner = getattr(parent, '_cdripper_worker', None)
        if runner:
            runner(self.search_covers)
        else:
            threading.Thread(target=self.search_covers, daemon=True).start()

    def _post(self, callback, *args):
        def deliver():
            if self.winfo_exists():
                callback(*args)
        self.master.after(0, deliver)

    def search_covers(self):
        try:
            term = f"{self.artist} {self.album}"
            url = f"https://itunes.apple.com/search?term={urllib.parse.quote(term)}&entity=album&limit=10"
            resp = http_get(url, timeout=8)
            resp.raise_for_status()
            results = resp.json().get("results", [])
            
            if not results:
                self._post(lambda: self.lbl_status.config(text="找不到相關封面，請點擊略過。"))
                return
            
            self._post(lambda: self.lbl_status.config(text="請點擊選擇一張最符合的封面："))
            
            for i, res in enumerate(results):
                if self.closed.is_set(): return
                if img_url_thumb := res.get("artworkUrl100"):
                    img_url_high = img_url_thumb.replace("100x100bb.jpg", "600x600bb.jpg")
                    manager = getattr(self.master, '_cdripper_metadata', None)
                    if manager and (path := manager._download_image(img_url_thumb)):
                        with Image.open(path, formats=('JPEG', 'PNG')) as image:
                            image.thumbnail((120, 120))
                            self._post(self.add_image_button, image.copy(), img_url_high, i)
        except Exception as e:
            self._post(lambda: self.lbl_status.config(text="搜尋錯誤，請點擊略過。"))
            
    def add_image_button(self, pil_img, high_res_url, index):
        tk_img = ImageTk.PhotoImage(pil_img)
        self.images.append(tk_img) 
        btn = ttk.Button(self.frame_grid, image=tk_img, command=lambda u=high_res_url: self.on_select(u))
        # 改為每列 5 張圖片 (共 10 張)
        btn.grid(row=index // 5, column=index % 5, padx=10, pady=10)

    def on_select(self, url):
        self.selected_url = url
        self.destroy()

    def destroy(self):
        self.closed.set()
        super().destroy()

class ManualSearchDialog(tk.Toplevel):
    def __init__(self, parent, initial_artist="", initial_album="", title="自訂搜尋 iTunes", allow_empty=False):
        super().__init__(parent)
        self.title(title)
        self.geometry("400x240" if allow_empty else "350x160")
        self.artist = ""
        self.album = ""
        self.allow_empty = allow_empty
        self.submitted = False
        
        ttk.Label(self, text="演出者 (Artist):").grid(row=0, column=0, padx=10, pady=15, sticky="e")
        self.ent_art = ttk.Entry(self, width=25)
        self.ent_art.grid(row=0, column=1, padx=10, pady=15)
        self.ent_art.insert(0, initial_artist)
        self.ent_art.focus()
        
        ttk.Label(self, text="專輯名稱 (Album):").grid(row=1, column=0, padx=10, pady=5, sticky="e")
        self.ent_alb = ttk.Entry(self, width=25)
        self.ent_alb.grid(row=1, column=1, padx=10, pady=5)
        self.ent_alb.insert(0, initial_album)
        
        frame_btn = ttk.Frame(self)
        if allow_empty:
            ttk.Label(self, text="CDDB 音長比對請載入同一張 CD 的完整曲目，並確認檔名順序。可留空關鍵字，只使用音長比對。", wraplength=370).grid(
                row=2, column=0, columnspan=2, padx=10, pady=10)
        frame_btn.grid(row=3 if allow_empty else 2, column=0, columnspan=2, pady=10)
        ttk.Button(frame_btn, text="搜尋", command=self.on_search).pack(side="left", padx=5)
        ttk.Button(frame_btn, text="取消", command=self.destroy).pack(side="left", padx=5)
        
        self.bind('<Return>', lambda e: self.on_search())
        self.transient(parent); self.grab_set()
        
    def on_search(self):
        self.artist = self.ent_art.get().strip()
        self.album = self.ent_alb.get().strip()
        if self.artist or self.album or self.allow_empty:
            self.submitted = True
            self.destroy()
        else: messagebox.showwarning("提示", "請至少輸入演出者或專輯名稱其中一項！", parent=self)

class TrackEditorDialog(tk.Toplevel):
    """ 專輯資訊編輯視窗 """
    def __init__(self, parent, metadata):
        super().__init__(parent)
        self.title("編輯專輯資訊")
        self.geometry("1030x650")
        self.result_data = None
        self.metadata = sorted_track_metadata(metadata)
        self.setup_ui()
        self.transient(parent); self.grab_set()

    def setup_ui(self):
        frame_top = ttk.LabelFrame(self, text="專輯資訊 (全域)", padding=10)
        frame_top.pack(fill="x", padx=10, pady=5)
        self.vars = {}
        
        # Grid Layout
        ttk.Label(frame_top, text="專輯演出者:").grid(row=0, column=0, sticky="e", padx=5, pady=2)
        var_art = tk.StringVar(value=self.metadata.get("artist", "Unknown"))
        ttk.Entry(frame_top, textvariable=var_art, width=50).grid(row=0, column=1, columnspan=3, sticky="w", padx=5, pady=2)
        self.vars["artist"] = var_art
        # 把專輯演出者一次套用到每首的個別演出者；可復原上一次套用。
        apply_row = ttk.Frame(frame_top)
        apply_row.grid(row=0, column=4, sticky="w", padx=(4, 0))
        self.btn_apply_artist = ttk.Button(apply_row, text="套用至所有曲目的演出者", style='Small.TButton',
                                           command=self.apply_album_artist)
        self.btn_apply_artist.pack(side='left')
        self.btn_undo_artist = ttk.Button(apply_row, text="復原", style='Small.TButton', command=self.undo_album_artist)
        self.var_apply_status = tk.StringVar()
        ttk.Label(frame_top, textvariable=self.var_apply_status, style='Muted.TLabel', wraplength=330,
                  justify='left').grid(row=1, column=4, rowspan=2, sticky='nw', padx=(4, 0))
        self._artist_backup = None

        ttk.Label(frame_top, text="專輯名稱:").grid(row=1, column=0, sticky="e", padx=5, pady=2)
        var_alb = tk.StringVar(value=self.metadata.get("album", "Unknown"))
        ttk.Entry(frame_top, textvariable=var_alb, width=50).grid(row=1, column=1, columnspan=3, sticky="w", padx=5, pady=2)
        self.vars["album"] = var_alb

        ttk.Label(frame_top, text="曲風 (Genre):").grid(row=2, column=0, sticky="e", padx=5, pady=2)
        var_gen = tk.StringVar(value=clean_genre(self.metadata.get("genre")))
        try:
            history = load_genre_history()
        except (OSError, ValueError):
            history = []
        self.genre_combo = ttk.Combobox(frame_top, textvariable=var_gen,
                                        values=unique_genres(list(self.metadata.get('_genre_suggestions', []))
                                                             + [var_gen.get()] + history), width=20)
        self.genre_combo.grid(row=2, column=1, sticky="w", padx=5, pady=2)
        self.vars["genre"] = var_gen

        ttk.Label(frame_top, text="年份:").grid(row=2, column=2, sticky="e", padx=5, pady=2)
        var_year = tk.StringVar(value=self.metadata.get("year", ""))
        ttk.Entry(frame_top, textvariable=var_year, width=10).grid(row=2, column=3, sticky="w", padx=5, pady=2)
        self.vars["year"] = var_year

        ttk.Label(frame_top, text="碟號 (Disc):").grid(row=3, column=0, sticky="e", padx=5, pady=2)
        frame_disc = ttk.Frame(frame_top)
        frame_disc.grid(row=3, column=1, columnspan=3, sticky="w", padx=5)
        var_disc = tk.StringVar(value=self.metadata.get("disc", "1"))
        ttk.Entry(frame_disc, textvariable=var_disc, width=5).pack(side="left")
        self.vars["disc"] = var_disc
        ttk.Label(frame_disc, text=" of ").pack(side="left")
        var_total = tk.StringVar(value=self.metadata.get("total_discs", "1"))
        ttk.Entry(frame_disc, textvariable=var_total, width=5).pack(side="left")
        self.vars["total_discs"] = var_total

        frame_list = ttk.LabelFrame(self, text="曲目列表", padding=5)
        frame_list.pack(fill="both", expand=True, padx=10, pady=5)

        header_frame = ttk.Frame(frame_list)
        header_frame.pack(side="top", fill="x", padx=0, pady=2)
        ttk.Label(header_frame, text="#", width=4, anchor="center").grid(row=0, column=0, padx=5, sticky="w")
        ttk.Label(header_frame, text="曲目名稱 (Title)", width=38, anchor="w").grid(row=0, column=1, padx=5, sticky="w")
        ttk.Label(header_frame, text="個別演出者 (Artist)", width=28, anchor="w").grid(row=0, column=2, padx=5, sticky="w")
        ttk.Label(header_frame, text="碟號").grid(row=0, column=3, padx=5)
        ttk.Label(header_frame, text="總曲數").grid(row=0, column=4, padx=5)
        ttk.Label(header_frame, text="寫入").grid(row=0, column=5, padx=5)

        canvas = tk.Canvas(frame_list)
        scrollbar = ttk.Scrollbar(frame_list, orient="vertical", command=canvas.yview)
        self.scrollable_frame = ttk.Frame(canvas)
        self.scrollable_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        def _on_mousewheel(event): 
            if canvas.winfo_exists():
                canvas.yview_scroll(int(-1*(event.delta/120)), "units")
        canvas.bind_all("<MouseWheel>", _on_mousewheel)

        self.track_vars = []
        for i, track in enumerate(self.metadata["tracks"]):
            row = i
            t_num = tk.StringVar(value=track['num'])
            ttk.Entry(self.scrollable_frame, textvariable=t_num, width=4).grid(row=row, column=0, padx=5, pady=2)
            t_title = tk.StringVar(value=track['title'])
            ttk.Entry(self.scrollable_frame, textvariable=t_title, width=40).grid(row=row, column=1, padx=5, pady=2)
            t_artist = tk.StringVar(value=track.get('artist', self.metadata.get('artist', '')))
            ttk.Entry(self.scrollable_frame, textvariable=t_artist, width=30).grid(row=row, column=2, padx=5, pady=2)
            t_disc = tk.StringVar(value=track.get('disc', self.metadata.get('disc', '1')))
            ttk.Entry(self.scrollable_frame, textvariable=t_disc, width=4).grid(row=row, column=3, padx=5)
            t_total = tk.StringVar(value=track.get('total_tracks', self.metadata.get('total_tracks', '')))
            ttk.Entry(self.scrollable_frame, textvariable=t_total, width=5).grid(row=row, column=4, padx=5)
            enabled = tk.BooleanVar(value=not track.get('_skip'))
            ttk.Checkbutton(self.scrollable_frame, variable=enabled,
                            state='disabled' if track.get('read_error') else 'normal').grid(row=row, column=5, padx=5)
            self.track_vars.append((t_num, t_title, t_artist, t_disc, t_total, enabled))
        ttk.Label(frame_top,
                  text='清單依碟號、曲號排序；未修改的混合專輯欄位保留各檔原值。取消「寫入」則保留該檔。',
                  wraplength=950).grid(row=4, column=0, columnspan=4, sticky='w', pady=5)

        frame_btn = ttk.Frame(self, padding=10)
        frame_btn.pack(fill="x")
        ttk.Button(frame_btn, text="儲存變更", command=self.on_save).pack(side="right", padx=5)
        ttk.Button(frame_btn, text="取消", command=self.destroy).pack(side="right", padx=5)

    def apply_album_artist(self):
        """把「專輯演出者」寫入每一首的「個別演出者」，並保留原值供復原。"""
        artist = self.vars["artist"].get().strip()
        if not artist:
            messagebox.showwarning('專輯演出者是空白', '請先輸入專輯演出者，再套用到所有曲目。', parent=self)
            return
        artist_vars = [row[2] for row in self.track_vars]
        changed = sum(var.get() != artist for var in artist_vars)
        if not changed:
            self.var_apply_status.set(f'所有曲目的演出者已經是「{artist}」')
            return
        self._artist_backup = [var.get() for var in artist_vars]
        for var in artist_vars:
            var.set(artist)
        self.var_apply_status.set(f'已將 {changed} 首改為「{artist}」，按「儲存變更」後生效')
        self.btn_undo_artist.pack(side='left', padx=(6, 0), after=self.btn_apply_artist)

    def undo_album_artist(self):
        """還原上一次「套用至所有曲目」之前的個別演出者。"""
        if self._artist_backup is None: return
        for (_, _, var, *_), value in zip(self.track_vars, self._artist_backup):
            var.set(value)
        self._artist_backup = None
        self.btn_undo_artist.pack_forget()
        self.var_apply_status.set('已復原各曲目原本的演出者')

    def on_save(self):
        new_meta = self.metadata.copy()
        new_meta["artist"] = self.vars["artist"].get()
        new_meta["album"] = self.vars["album"].get()
        new_meta["year"] = self.vars["year"].get()
        raw_genre = self.vars["genre"].get().strip()
        if raw_genre and not clean_genre(raw_genre):
            messagebox.showerror('請輸入有效曲風', 'Unknown 等佔位文字不能作為曲風；可選擇歷史曲風、自行輸入或留空。', parent=self)
            return
        new_meta["genre"] = clean_genre(raw_genre)
        new_meta["disc"] = self.vars["disc"].get()
        new_meta["total_discs"] = self.vars["total_discs"].get()
        
        new_tracks = []
        for i, (v_num, v_title, v_artist, v_disc, v_total, enabled) in enumerate(self.track_vars):
            updated_track = self.metadata["tracks"][i].copy()
            updated_track['num'] = v_num.get().strip()
            updated_track["title"] = v_title.get()
            updated_track["artist"] = v_artist.get()
            updated_track['disc'] = (new_meta['disc'] if new_meta['disc'] != self.metadata.get('disc', '1') else v_disc.get().strip())
            updated_track['total_discs'] = (new_meta['total_discs'] if new_meta['total_discs'] != self.metadata.get('total_discs', '')
                                            else updated_track.get('total_discs', new_meta['total_discs']))
            updated_track['total_tracks'] = v_total.get().strip()
            updated_track['_skip'] = not enabled.get()
            new_tracks.append(updated_track)
        new_meta["tracks"] = new_tracks
        try:
            validate_metadata(new_meta)
        except ValueError as exc:
            messagebox.showerror('資料不正確', str(exc), parent=self)
            return
        self.result_data = sorted_track_metadata(new_meta)
        self.destroy()

    def destroy(self):
        self.unbind_all("<MouseWheel>")
        super().destroy()

class TrackMappingDialog(tk.Toplevel):
    def __init__(self, parent, local, candidate):
        super().__init__(parent)
        self.title('核對本機檔案與資料庫曲目')
        self.geometry('980x600')
        self.result_data = None
        self.local, self.candidate = local, candidate
        ttk.Label(self, text='逐檔選擇曲目；未選擇的檔案完全保留。曲數不同不會自動截斷專輯。', padding=10).pack(fill='x')
        canvas = tk.Canvas(self)
        scroll = ttk.Scrollbar(self, orient='vertical', command=canvas.yview)
        rows = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=rows, anchor='nw')
        rows.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        canvas.pack(fill='both', expand=True)
        options = ['保留原資訊（不寫入）'] + [f"Disc {t.get('disc', candidate.get('disc', '1'))} / {t['num']}：{t['title']}"
                                                for t in candidate['tracks']]
        self.choices = []
        for i, (track, suggestion) in enumerate(zip(local['tracks'], suggest_local_mapping(local, candidate))):
            text = f"{Path(track.get('source_path', '')).name}\n原 Disc {track.get('disc', '1')} / {track['num']}：{track['title']}"
            ttk.Label(rows, text=text, width=48, wraplength=380).grid(row=i, column=0, padx=10, pady=5, sticky='w')
            combo = ttk.Combobox(rows, state='readonly', width=55, values=options)
            combo.current(0 if suggestion is None else suggestion + 1)
            combo.grid(row=i, column=1, padx=10, pady=5)
            self.choices.append(combo)
        actions = ttk.Frame(self, padding=10)
        actions.pack(fill='x')
        ttk.Button(actions, text='套用對應', command=self.confirm).pack(side='right', padx=5)
        ttk.Button(actions, text='取消', command=self.destroy).pack(side='right')
        self.transient(parent)
        self.grab_set()

    def confirm(self):
        try:
            self.result_data = apply_local_mapping(self.local, self.candidate,
                                                  [c.current() - 1 if c.current() > 0 else None for c in self.choices])
        except ValueError as exc:
            messagebox.showerror('無法套用', str(exc), parent=self)
            return
        self.destroy()


class WritePreviewDialog(tk.Toplevel):
    def __init__(self, parent, rows, metadata, is_local):
        super().__init__(parent)
        self.title('寫入前核對')
        self.geometry('900x600')
        self.confirmed = False
        info = ('只保留 JSON 檔名紀錄，可還原名稱，不會還原標籤、封面或已刪除的音檔。'
                '\n編輯時使用暫存工作副本，成功後清除；只改名不複製音檔。\n紀錄位置：' + str(user_data_dir() / 'backups')
                if is_local else '輸出新檔；目的檔存在時不會覆寫。')
        if metadata.get('_preview_encoding'): info += '\n' + metadata['_preview_encoding']
        if metadata.get('_preview_verification'): info += '\n' + metadata['_preview_verification']
        ttk.Label(self, text=info, padding=10, wraplength=850).pack(fill='x')
        text = scrolledtext.ScrolledText(self, wrap='word', font=('Microsoft JhengHei', 10))
        text.pack(fill='both', expand=True, padx=10)
        for row in rows:
            track = row['track']
            current = effective_metadata(metadata, track)
            text.insert('end', f"來源：{row['source']}\n目的：{row['target']}\n狀態：{row['reason'] or '待處理'}\n")
            if row.get('encoding_args'): text.insert('end', '  編碼參數：' + ' '.join(row['encoding_args']) + '\n')
            for warning in row.get('warnings', []): text.insert('end', '  提醒：' + warning + '\n')
            original = track.get('_original', {})
            for label, before, after in [('曲名', original.get('title', ''), tag_title(metadata, track)),
                                          ('歌曲演出者', original.get('track_artist', ''), track.get('artist', ''))] + [
                    (k, original.get(k, ''), current.get(k, '')) for k in ('artist', 'album', 'year', 'genre', 'disc', 'total_discs', 'total_tracks')]:
                if before != after:
                    text.insert('end', f'  {label}：{before or "（空白）"} → {after or "（清空）"}\n')
            num = original.get('num', '') if keep_missing_number(metadata, track, 'num', 'total_tracks', track['num'], current.get('total_tracks', '')) else track['num']
            text.insert('end', f"  曲號：{original.get('num', '') or '（空白）'} → {num or '（保留空白）'}\n\n")
        action = metadata.get('cover_action', 'keep')
        text.insert('end', f"封面：{dict(keep='保留各檔原圖', replace_front='替換正面封面，保留其他圖片', remove_front='移除正面封面，保留其他圖片')[action]}\n")
        text.insert('end', 'M4A 無圖片類型標記，第一張視為正面；其餘圖片保留。\n')
        text.config(state='disabled')
        actions = ttk.Frame(self, padding=10)
        actions.pack(fill='x')
        ttk.Button(actions, text='確認開始', command=self.confirm).pack(side='right', padx=5)
        ttk.Button(actions, text='取消', command=self.destroy).pack(side='right')
        self.transient(parent)
        self.grab_set()

    def confirm(self):
        self.confirmed = True
        self.destroy()


class FilenameFormatDialog(tk.Toplevel):
    DEMO = dict(track=1, title='曲目名稱', artist='歌曲演出者', albumartist='專輯演出者',
                album='專輯名稱', disc=1, year='2026', date='2026-01-01', genre='Pop', total_tracks=12, total_discs=2)

    def __init__(self, parent, template, values=None, extension='flac'):
        super().__init__(parent)
        self.title('檔名格式說明與預覽')
        self.geometry('760x620')
        self.result_template = None
        self.values, self.extension = values or self.DEMO, extension
        self.var_template = tk.StringVar(value=template)
        ttk.Label(self, text='使用 {代號} 組合檔名；副檔名會自動附加。只設定檔名，不建立子資料夾。', padding=10).pack(fill='x')
        ttk.Entry(self, textvariable=self.var_template, width=75).pack(fill='x', padx=10)
        self.lbl_preview = ttk.Label(self, wraplength=720, padding=10)
        self.lbl_preview.pack(fill='x')
        help_text = '\n'.join('{' + key + '}：' + label for key, label in FILENAME_FIELDS.items())
        help_text += ('\n\n數字補零：{track:02d} → 01；{disc:02d} → 01（寬度 1–6）。'
                      '\n常用格式：\n{track:02d}. {title}\n{track:02d} - {artist} - {title}'
                      '\nCD{disc:02d}-{track:02d} {title}\n{album} - {track:02d} - {title}'
                      '\n\n缺少的欄位保留空白；Windows 無效字元會移除。同名仍依衝突策略處理。'
                      '\n本機預設勾選「重新命名」，按寫入時套用；取消勾選則保留原檔名。CD 輸出直接使用此格式。'
                      '\n套用並儲存後，下次啟動仍會使用這個格式。')
        text = scrolledtext.ScrolledText(self, wrap='word', height=20, font=('Microsoft JhengHei', 10))
        text.pack(fill='both', expand=True, padx=10)
        text.insert('end', help_text)
        text.config(state='disabled')
        actions = ttk.Frame(self, padding=10)
        actions.pack(fill='x')
        ttk.Button(actions, text='套用並儲存', command=self.confirm).pack(side='right', padx=5)
        ttk.Button(actions, text='取消', command=self.destroy).pack(side='right')
        ttk.Button(actions, text='還原預設格式', command=lambda: self.var_template.set(DEFAULT_FILENAME_TEMPLATE)).pack(side='left')
        self.var_template.trace_add('write', lambda *args: self.update_preview())
        self.update_preview()
        self.transient(parent)
        self.grab_set()

    def update_preview(self):
        try:
            name = format_track_filename(self.var_template.get(), self.values, self.extension)
            self.lbl_preview.config(text='預覽：' + name, foreground=COLORS['primary'])
        except ValueError as exc:
            self.lbl_preview.config(text='目前無法產生檔名：' + str(exc), foreground=COLORS['danger'])

    def confirm(self):
        try:
            value = self.var_template.get()
            format_track_filename(value, self.DEMO, self.extension)
            save_filename_template(value)
        except (ValueError, OSError) as exc:
            messagebox.showerror('無法套用格式', str(exc), parent=self)
            return
        self.result_template = value
        self.destroy()


class RipperGUI:
    def __init__(self, root):
        self.root = root
        self.root.title(f'CD Ripper Pro {UA_VER}｜音樂工作區')
        width, height = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        scale = max(1, self.root.winfo_fpixels('1i') / 96)
        self.root.geometry(f'{min(int(1120*scale), width-60)}x{min(int(840*scale), height-100)}')
        self.root.minsize(min(int(900*scale), width-60), min(int(650*scale), height-100))
        ttk.Style(self.root).configure('Treeview', rowheight=max(24, int(25*scale)))
        
        self.engine = AudioRipperEngine(self.log_message)
        self.meta_mgr = MetadataManager(self.log_message)
        self.current_metadata = None
        self.last_metadata = None # [新增] 儲存上一張專輯的資訊
        self.last_candidates = [] # [新增] 暫存前次搜尋的所有結果
        self.last_track_count = 0 # [新增] 暫存前次搜尋的軌數
        self.cover_image_ref = None
        self._cover_original = None
        self.cover_loading = False
        self._cover_request_id = None
        self._busy = False
        self._pending_jobs = 0
        self._closing = False
        self.local_files = None
        self._active_mode = 'CD 擷取'
        self._saved_metadata = None
        self._jobs = []
        self._stop_after_job = threading.Event()
        preferences = load_settings()
        self.encoding_profiles = preferences.get('encoding_profiles', {})
        self.verification_settings = verification_preferences(preferences)
        try: self.health_settings = health_options(preferences.get('cd_health'))
        except ValueError: self.health_settings = health_options()
        if not isinstance(self.encoding_profiles, dict): self.encoding_profiles = {}
        for profile in list(self.encoding_profiles):
            try: self.encoding_profiles[profile] = validate_encoding(profile, self.encoding_profiles[profile])
            except ValueError: self.encoding_profiles.pop(profile)
        # 資料來源找到封面時直接套用（寫入時替換正面封面）；找不到時不自動跳出 iTunes 封面選擇。
        self.cover_fallback_prompt = False
        self._saved_versions = []      # 切換來源前自動保存的「我的編輯版本」（含封面），最新的在前
        self._applied_snapshot = None  # 最近一次套用來源／載入後的資料，用來判斷是否有編輯
        self.root.protocol('WM_DELETE_WINDOW', self.on_close)
        self.root._cdripper_worker = self._start_worker
        self.root._cdripper_metadata = self.meta_mgr

        missing = self.engine.check_tools()
        if not self.meta_mgr.check_dependency(): missing.append(DISCID_DLL)
        if missing: messagebox.showerror("缺少元件", f"請檢查 tools 資料夾:\n{missing}")
            
        self.setup_ui()
        if preferences.get('cd_verification_revision') != VERIFICATION_SETTINGS_REVISION:
            self.log_message('CD 擷取設定已升級：報告、雙次讀取、無損編碼比對預設關閉；保留讀取偏移，健康檢測設定不變。')
            try:
                save_settings(dict(cd_verification=self.verification_settings,
                                   cd_verification_revision=VERIFICATION_SETTINGS_REVISION))
            except OSError as exc: self.log_message(f'校驗偏好未能保存：{exc}')
        preferences = load_settings()
        if preferences.get('output_profile') in PROFILES: self.combo_format.set(preferences['output_profile'])
        if isinstance(preferences.get('output_directory'), str): self.var_output.set(preferences['output_directory'])
        if preferences.get('conflict') in ('略過衝突', '自動加流水號'): self.var_conflict.set(preferences['conflict'])
        if isinstance(preferences.get('rename'), bool): self.var_rename.set(preferences['rename'])
        if isinstance(preferences.get('auto_eject'), bool): self.var_auto_eject.set(preferences['auto_eject'])
        self.update_encoding_summary()
        self.engine.progress = self._post_progress
        self.refresh_drives()
        pending = []
        for path in (user_data_dir() / 'backups').glob('*/manifest.json'):
            try:
                record = json.loads(path.read_text(encoding='utf-8'))
                if record.get('status') in ('preparing', 'prepared', 'committing', 'restoring', 'needs_recovery'):
                    pending.append(path)
                elif record.get('cleanup_pending'):
                    self.log_message(f'上次工作仍有未清除的暫存檔，請查看 JSON 的 cleanup_pending：{path}')
            except (OSError, ValueError):
                self.log_message(f'無法讀取備份紀錄，請保留並檢查：{path}')
        for path in pending:
            self.log_message(f'發現未完成工作；請從「備份清單還原」檢查，不要刪除工作檔：{path}')

    def setup_ui(self):
        build_workspace(self)

    def persist_sources(self):
        try: save_settings({'metadata_sources': self.selected_sources()})
        except OSError as exc: self.log_message(f'查詢來源設定未能儲存：{exc}')

    def persist_preference(self, key, value):
        try: save_settings({key: value})
        except OSError as exc: self.log_message(f'偏好設定未能儲存：{exc}')

    # ---- Discogs 曲風 ----
    def _discogs_ready(self):
        sources = getattr(self, 'source_vars', {})
        return 'Discogs' in sources and sources['Discogs'].get() and bool(discogs_settings()['token'])

    def _lookup_discogs(self, meta, callback):
        """在背景查詢 Discogs；完成（或失敗）後於主執行緒呼叫 callback(結果或 None)。"""
        settings = discogs_settings()
        query = dict(artist=meta.get('artist', ''), album=meta.get('album', ''),
                     catno=meta.get('catalog_number', ''), year=meta.get('year', ''), mode=settings['mode'])
        event = getattr(self.meta_mgr, 'cancel_event', threading.Event())
        event.clear()
        self._set_busy(True)
        self.btn_stop.config(state='normal')
        self.log_message(f"🔍 正在查詢 Discogs 曲風：{query['artist'] or '（未知演出者）'}／{query['album'] or query['catno']}")

        def task():
            result = None
            try:
                with query_context(event):
                    result = DiscogsClient(settings['token'], settings['contact']).lookup(**query)
            except InterruptedError:
                self.log_message('已取消 Discogs 查詢。')
            except DiscogsError as exc:
                self.log_message(f'⚠️ {exc}')
            except Exception as exc:
                self.log_message(f'⚠️ Discogs 查詢失敗：{exc}')
            self.root.after(0, self._discogs_finished, callback, result)
        self._start_worker(task)

    def _discogs_finished(self, callback, result):
        if getattr(self, '_closing', False): return
        self._restore_search_controls()
        callback(result)

    def _apply_discogs(self, meta, result):
        """把 Discogs 建議放進曲風選單；來源沒有曲風且已開啟自動填入時直接填入。"""
        best, suggestions = result.get('best'), result.get('suggestions', [])
        if not best or not suggestions:
            self.log_message('Discogs 沒有找到足夠吻合的版本；可從「工具 › 從 Discogs 查詢曲風…」查看結果並手動挑選。')
            return
        meta['_genre_suggestions'] = suggestions
        meta['_discogs_release'] = dict(id=best['id'], url=best['url'])
        found = f"{best['artist']} - {best['album']}（{best['year'] or '年份不明'}，吻合 {round(best['score'] * 100)}%）"
        if discogs_settings()['auto_fill'] and not clean_genre(meta.get('genre')):
            meta['genre'] = suggestions[0]
            self.log_message(f'✅ 已從 Discogs 帶入曲風「{suggestions[0]}」：{found}')
        else:
            self.log_message(f"Discogs 建議曲風：{'、'.join(suggestions[:4])}（保留來源的「{meta.get('genre')}」；可在編輯資訊中改選）")

    def on_discogs_genre(self):
        """手動查詢目前專輯的 Discogs 曲風並挑選套用。"""
        if getattr(self, '_busy', False): return
        if not self.current_metadata:
            messagebox.showinfo('尚未載入專輯', '請先搜尋專輯資訊或載入本機音檔。', parent=self.root)
            return
        if not discogs_settings()['token'] and not self.on_discogs_settings():
            return
        meta = self.current_metadata
        self._lookup_discogs(meta, lambda result: self._show_discogs_result(meta, result))

    def _show_discogs_result(self, meta, result):
        if result is None or self.current_metadata is not meta: return
        if not result['matches']:
            messagebox.showinfo('Discogs 查無資料', '找不到這張專輯。可先在「編輯資訊」確認演出者與專輯名稱後再試。', parent=self.root)
            return
        dialog = DiscogsGenreDialog(self.root, result, discogs_settings()['mode'], clean_genre(meta.get('genre')))
        if not self._wait_dialog(dialog) or dialog.result_genre is None: return
        meta['genre'] = dialog.result_genre
        meta['_genre_suggestions'] = unique_genres([dialog.result_genre] + result.get('suggestions', []))
        self._show_album(meta, modified=True)
        if hasattr(self, 'track_tree'): self.refresh_track_table()
        self.log_message(f'✅ 已套用 Discogs 曲風「{dialog.result_genre}」，寫入音檔時生效。')

    def on_discogs_settings(self):
        """開啟 Discogs 設定；回傳是否已有 token。"""
        if getattr(self, '_busy', False): return bool(discogs_settings()['token'])
        dialog = DiscogsSettingsDialog(self.root)
        self._wait_dialog(dialog)
        has_token = bool(discogs_settings()['token'])
        if dialog.saved:
            self.log_message('Discogs 設定已儲存。' if has_token else 'Discogs token 已清除。')
        if not has_token and 'Discogs' in getattr(self, 'source_vars', {}) and self.source_vars['Discogs'].get():
            self.source_vars['Discogs'].set(False)
            self.persist_sources()
        return has_token

    def on_discogs_toggle(self):
        """勾選「Discogs 曲風」時若還沒有 token，先開設定視窗。"""
        if self.source_vars['Discogs'].get() and not discogs_settings()['token']:
            if not self.on_discogs_settings():
                return
            self.source_vars['Discogs'].set(True)
        self.persist_sources()

    def apply_appearance(self, theme=None, zoom=None, save=True):
        """切換深淺色與介面大小，立即套用到主視窗與已開啟的對話框。"""
        current = getattr(self, 'appearance', {})
        theme = theme or current.get('theme', 'system')
        zoom = zoom or current.get('zoom', 1.0)
        self.appearance = apply_theme(self.root, theme, zoom)
        theme, zoom = self.appearance['theme'], self.appearance['zoom']
        if hasattr(self, 'var_theme'): self.var_theme.set(theme)
        if hasattr(self, 'var_zoom'): self.var_zoom.set(f'{zoom:.2f}')
        # 非 ttk 或建立時指定顏色的元件
        self.track_tree.tag_configure('skipped', foreground=COLORS['disabled_fg'])
        self.track_tree.tag_configure('odd', background=COLORS['zebra'])
        self.lbl_cover.configure(background=COLORS['heading'], highlightbackground=COLORS['border'])
        self.txt_log.configure(font=(self.appearance['mono'], max(7, round(9 * zoom))))
        if hasattr(self, 'verify_summary_label'):
            self.verify_summary_label.configure(wraplength=int(370 * self.appearance['scale']))
        self.render_cover_preview()
        self._apply_mode_state()
        if hasattr(self, 'fit_track_hint'):
            self.root.update_idletasks()
            self.fit_track_hint()
        if zoom != current.get('zoom') and hasattr(self, 'relayout'):
            # 不論是選單或設定精靈的預覽，大小改變後都重新配置，避免下方內容被遮住。
            self.relayout()
        if save:
            self.persist_preference('ui_theme', theme)
            self.persist_preference('ui_zoom', zoom)

    def reset_bottom_panel(self):
        self.persist_preference('bottom_panel_height', None)
        self.place_bottom_panel()

    def on_setup_wizard(self):
        if self._busy: return
        from wizard import SetupWizard
        self._wait_dialog(SetupWizard(self.root, self))

    def maybe_run_setup_wizard(self):
        """第一次使用時開啟設定精靈；已有偏好設定的舊使用者不打擾，可從「工具 › 設定精靈…」開啟。"""
        settings = load_settings()
        if settings.get('setup_completed') or self._closing: return
        if any(key in settings for key in ('output_directory', 'output_profile', 'metadata_sources')):
            self.persist_preference('setup_completed', True)
            return
        self.on_setup_wizard()

    def _mark_applied(self, meta):
        """記錄剛套用／載入的資料；之後與它不同就視為使用者已編輯。"""
        self._applied_snapshot = copy.deepcopy(meta) if meta else None

    def _reset_versions(self, meta=None):
        """換光碟、換本機檔案或寫入後檔名改變時，舊的編輯版本不再適用。"""
        self._saved_versions = []
        self._mark_applied(meta)

    def _remember_edited_version(self):
        """切換資料來源前，把編輯過的目前資料（含封面設定）保存成可換回的版本。"""
        meta = getattr(self, 'current_metadata', None)
        snapshot = getattr(self, '_applied_snapshot', None)
        if not meta or snapshot is None or version_key(meta) == version_key(snapshot):
            return
        key = version_key(meta)
        saved = copy.deepcopy(meta)
        origin = meta.get('_edit_origin') or meta.get('source') or '手動輸入'
        has_cover = bool(meta.get('cover_path')) or meta.get('cover_action') == 'remove_front'
        saved.update(_saved_edit=True, _edit_origin=origin,
                     source=f"我的編輯版本 {time.strftime('%H:%M:%S')}（原：{origin}" + ('，含封面）' if has_cover else '）'))
        others = [v for v in getattr(self, '_saved_versions', []) if version_key(v) != key]
        self._saved_versions = ([saved] + others)[:MAX_SAVED_VERSIONS]
        self.log_message('已保存目前編輯中的資料' + ('與封面' if has_cover else '') + '為「我的編輯版本」，可從版本清單換回。')

    def _saved_choices(self, signature, track_count):
        """版本清單最上方顯示屬於這張光碟／這批檔案的編輯版本。"""
        choices = []
        for version in getattr(self, '_saved_versions', []):
            if signature and version.get('_disc_signature') not in (None, signature):
                continue
            version = copy.deepcopy(version)
            version.update(_match_basis='我的編輯', _track_delta=len(version.get('tracks', [])) - track_count,
                           _duration_delta=None)
            choices.append(version)
        return choices

    def _show_album(self, meta, modified=False):
        """專輯卡片：標題、演出者與版本資訊。"""
        detail = getattr(self, 'var_album_detail', None)
        if detail is None:
            return
        if not meta:
            self.lbl_album_info.config(text='尚未載入專輯')
            detail.set('搜尋後選擇最符合的版本，資訊會顯示在這裡。')
            return
        self.lbl_album_info.config(text=meta.get('album') or 'Unknown Album')
        facts = [meta.get('artist') or 'Unknown Artist']
        facts.append('　·　'.join(x for x in (str(meta.get('year') or ''), meta.get('genre') or '',
                                             f"Disc {meta.get('disc') or '1'}/{meta.get('total_discs') or '1'}") if x))
        if meta.get('source'): facts.append('來源：' + meta['source'])
        if modified: facts.append('已修改，尚未寫入')
        detail.set('\n'.join(facts))

    def _update_steps(self, mode):
        """標題列的步驟指示：完成的步驟打勾，目前步驟以主色標示。"""
        labels = getattr(self, 'step_labels', None)
        if not labels: return
        has_source = mode in ('CD 擷取', 'CD 健康檢測') or getattr(self, 'local_files', None) is not None
        current = 2 if mode == 'CD 健康檢測' else 0 if not has_source else 1 if not self.current_metadata else 2
        names = (('選擇光碟機', '不需專輯資料', '開始健康檢測') if mode == 'CD 健康檢測' else
                 ('選擇來源', '搜尋與核對', '設定輸出並開始'))
        for index, (label, name) in enumerate(zip(labels, names)):
            done = index < current
            label.config(text=('✓ ' if done else f'{index+1}  ') + name,
                         style='StepActive.TLabel' if index == current else 'StepDone.TLabel' if done else 'Step.TLabel')

    def _iter_widgets(self, parent):
        for child in parent.winfo_children():
            yield child
            yield from self._iter_widgets(child)

    def on_network_settings(self):
        if self._busy: return
        contact = simpledialog.askstring('查詢服務設定', '提供真實聯絡信箱，作為 MusicBrainz／GnuDB 查詢識別（只送給這兩個服務，不會送給 iTunes、Discogs 或封面圖片主機）。\n留空則以匿名方式查詢，部分服務可能拒絕。\nHTTPS 憑證會驗證；舊 HTTP 來源需自行勾選，且一律匿名。',
                                         initialvalue=load_settings().get('metadata_contact', ''), parent=self.root)
        if contact is None: return
        contact = contact.strip()
        if contact and (contact.count('@') != 1 or any(c.isspace() for c in contact) or len(contact) > 254):
            messagebox.showerror('聯絡信箱格式不正確', '請輸入完整信箱或留空。', parent=self.root)
            return
        try: save_settings(dict(metadata_contact=contact, metadata_sources=self.selected_sources()))
        except OSError as exc:
            messagebox.showerror('無法儲存設定', str(exc), parent=self.root)
            return

    def on_find_cover(self):
        if self._busy or not self.current_metadata: return
        meta = self.current_metadata
        dialog = CoverSelectionDialog(self.root, meta.get('artist', ''), meta.get('album', ''))
        if self._wait_dialog(dialog) and dialog.selected_url:
            self.meta_mgr.cancel_event.clear()
            self._load_selected_cover(meta, {'cover_url': dialog.selected_url, 'source': 'iTunes 封面補查'}, self.local_files is not None, False,
                                      automatic=False)

    def update_encoding_summary(self):
        profile = self.combo_format.get()
        try: text = encoding_summary(profile, self.encoding_profiles.get(profile))
        except ValueError: text = encoding_summary(profile)
        self.var_encoding_summary.set(text)
        if hasattr(self, 'track_tree'): self.refresh_track_table()

    def on_encoding_settings(self):
        if self._busy: return
        profile = self.combo_format.get()
        dialog = EncodingDialog(self.root, profile, self.encoding_profiles.get(profile, {}))
        if not self._wait_dialog(dialog) or dialog.result_options is None: return
        self.encoding_profiles[dialog.result_profile] = dialog.result_options
        self.combo_format.set(dialog.result_profile)
        try: save_settings({'encoding_profiles': self.encoding_profiles})
        except OSError as exc: self.log_message(f'設定未能儲存：{exc}')
        self.update_encoding_summary()

    def update_verification_summary(self):
        if self.var_mode.get() == 'CD 健康檢測':
            options = self.health_settings
            self.var_verification_summary.set('只產生檢測結果｜雙次 '+('開' if options['double_read'] else '關')+
                '｜額外重讀 '+('開' if options['reread'] else '關')+'｜倍速 '+read_speed_label(options['read_speed']))
            return
        options = self.verification_settings
        self.var_verification_summary.set('報告 '+('開' if options['report'] else '關')+
            '｜雙次讀取 '+('開' if options['double_read'] else '關（未校驗）')+
            '｜無損編碼比對 '+('開' if options['lossless_compare'] else '關')+
            f"｜偏移 {options['read_offset_samples']:+d}｜倍速 {read_speed_label(options['read_speed'])}")

    def on_verification_settings(self):
        if self._busy: return
        if self.var_mode.get() == 'CD 健康檢測':
            dialog = HealthDialog(self.root, self.health_settings)
            if not self._wait_dialog(dialog) or dialog.result_options is None: return
            self.health_settings = dialog.result_options
            self.update_verification_summary()
            try: save_settings(dict(cd_health=self.health_settings))
            except OSError as exc: self.log_message(f'健康檢測設定未能保存：{exc}')
            return
        dialog = VerificationDialog(self.root, self.verification_settings)
        if not self._wait_dialog(dialog) or dialog.result_options is None: return
        self.verification_settings = dialog.result_options
        self.update_verification_summary()
        try: save_settings(dict(cd_verification=self.verification_settings,
                                cd_verification_revision=VERIFICATION_SETTINGS_REVISION))
        except OSError as exc: self.log_message(f'校驗偏好未能保存：{exc}')

    def on_inspect_cd(self):
        if self._busy or self.var_mode.get() not in ('CD 擷取', 'CD 健康檢測'): return
        job = self._prepare_inspection_job()
        if job is None: return
        self._jobs.append(job)
        self._run_jobs([job])

    def _prepare_inspection_job(self):
        drive = self.combo_drives.get()
        if not drive:
            messagebox.showinfo('請選擇光碟機', '請先選擇有音樂 CD 的光碟機', parent=self.root)
            return
        if not messagebox.askokcancel('CD 讀取檢測',
                '將逐軌讀取目前音樂 CD；不輸出音檔、不退片。\n'
                '可隨時取消，項目依獨立的健康檢測設定執行。\n'
                '進階離線比對會暫存整張 CD 的 WAV，結束後刪除。\n'
                '完成讀取不代表光碟沒有實體損傷。', parent=self.root): return
        return dict(id=uuid.uuid4().hex, name=f'{drive} CD 健康檢測', mode='CD 讀取檢測',
                   metadata={'tracks': []}, paths=None, drive=drive, encoder=self.combo_freac.get(),
                   health_settings=copy.deepcopy(self.health_settings), state='待執行',
                   rows=[dict(source=drive, target='', track=dict(num='?', title='讀取光碟 TOC'), status='pending', reason='')])

    def _confirm_discard(self):
        if self.current_metadata and getattr(self, '_saved_metadata', None) is not None and self.current_metadata != self._saved_metadata:
            return messagebox.askyesno('尚未寫入的變更', '目前專輯有尚未寫入的變更，確定切換來源並捨棄嗎？', parent=self.root)
        return True

    def on_mode_changed(self, event=None):
        previous, desired = self._active_mode, self.var_mode.get()
        cd_modes = ('CD 擷取', 'CD 健康檢測')
        if self._busy or ((previous in cd_modes or desired in cd_modes) and not self._confirm_discard()):
            self.var_mode.set(previous)
            return
        self._active_mode = desired
        if previous in cd_modes or desired in cd_modes:
            self.local_files, self.current_metadata, self._saved_metadata = None, None, None
            self.last_candidates = []
            self._reset_versions()
            self.refresh_track_table()
            self._show_album(None)
            self.update_cover_preview(None)
            self.var_path.set('')
        self._apply_mode_state()
        self.refresh_track_table()

    def _apply_mode_state(self):
        if not hasattr(self, 'var_mode'): return
        mode = self.var_mode.get()
        health = mode == 'CD 健康檢測'
        is_cd = mode in ('CD 擷取', 'CD 健康檢測')
        for widget in (self.cd_controls, getattr(self, 'cd_separator', None)):
            if widget is None: continue
            if is_cd: widget.grid()
            else: widget.grid_remove()
        if hasattr(self, 'cd_options'):
            if is_cd: self.cd_options.pack(side='left', before=self.cd_options_before)
            else: self.cd_options.pack_forget()
        for widget in self._iter_widgets(self.output_settings):
            if isinstance(widget, (ttk.Button, ttk.Entry, ttk.Combobox, ttk.Checkbutton)):
                disabled = self._busy or (health and widget not in (self.btn_verification, self.combo_freac))
                widget.config(state='disabled' if disabled else 'readonly' if isinstance(widget, ttk.Combobox) else 'normal')
        for name in ('btn_read', 'btn_manual', 'btn_reselect', 'btn_edit', 'btn_inherit', 'btn_load_local', 'btn_folder', 'btn_network'):
            if health: getattr(self, name).config(state='disabled')
        if not health and not self._busy:
            for name in ('btn_read', 'btn_manual', 'btn_load_local', 'btn_folder', 'btn_network'): getattr(self, name).config(state='normal')
        self.btn_encoding.config(state='disabled' if mode == '本機標籤編輯' or health or self._busy else 'normal')
        self.combo_format.config(state='disabled' if mode == '本機標籤編輯' or health or self._busy else 'readonly')
        for button in getattr(self, 'mode_buttons', []):
            button.config(state='disabled' if self._busy else 'normal')
        self.btn_inspect_cd.config(state='normal' if mode in ('CD 擷取', 'CD 健康檢測') and not self._busy else 'disabled')
        self.btn_cd_mode.config(state='normal' if mode != 'CD 擷取' and not self._busy else 'disabled')
        self.btn_start.config(text={'CD 擷取': '預覽並擷取 CD', 'CD 健康檢測': '開始健康檢測（不輸出音檔）', '本機標籤編輯': '預覽並寫入標籤', '本機音檔轉換': '預覽並另存轉檔'}[mode])
        self.btn_start.config(state='normal' if (health or self.current_metadata) and not self._busy else 'disabled')
        self.btn_verification.config(text='健康檢測項目…' if health else 'CD 檢測／校驗設定…')
        self.update_verification_summary()
        # 「下一步」按鈕使用主色：尚未有專輯資料時是搜尋（本機尚未載入則是載入），之後是開始。
        ready = health or bool(self.current_metadata)
        needs_files = not is_cd and getattr(self, 'local_files', None) is None
        self.btn_start.config(style='Primary.TButton' if ready else 'TButton')
        self.btn_read.config(style='TButton' if ready or needs_files else 'Primary.TButton')
        self.btn_load_local.config(style='Primary.TButton' if needs_files and not ready else 'TButton')
        self._update_steps(mode)
        if health:
            self.var_source_status.set('CD 健康檢測｜不需專輯資料、不輸出音檔；音訊只作暫存檢查，完成後刪除。')
            return
        self.var_source_status.set(f'{mode}｜{len(self.current_metadata.get("tracks", [])) if self.current_metadata else 0} 首｜' +
                                   ('原檔保留，輸出新檔' if mode == '本機音檔轉換' else '寫入前請核對預覽'))

    def on_add_folder(self):
        if self._busy: return
        directory = filedialog.askdirectory(title='加入資料夾中的音檔（包含子資料夾）')
        if not directory: return
        paths = [str(p) for p in Path(directory).rglob('*') if p.is_file() and not p.is_symlink()
                 and p.suffix.lower() in ('.mp3', '.m4a', '.flac', '.wav') and not any(part.startswith('.cdripper-') for part in p.parts)]
        if not paths:
            messagebox.showinfo('沒有音檔', '資料夾中沒有支援的音檔', parent=self.root)
            return
        self._load_local_paths(paths)

    def _load_local_paths(self, files):
        if not self._confirm_discard(): return
        self.local_files = sorted(dict.fromkeys(map(str, files)), key=natural_filename_key)
        if hasattr(self, 'var_mode'):
            if self.var_mode.get() in ('CD 擷取', 'CD 健康檢測'): self.var_mode.set('本機標籤編輯')
            self._active_mode = self.var_mode.get()
        self.log_message(f'已選擇 {len(self.local_files)} 個本機音檔，正在讀取標籤…')
        self._set_busy(True)
        paths = self.local_files[:]
        def task():
            meta = self.engine.read_local_metadata(paths)
            self.root.after(0, self.handle_local_files_result, meta)
        self._start_worker(task)

    def refresh_track_table(self):
        tree = self.track_tree
        selection = set(tree.selection())
        tree.delete(*tree.get_children())
        self._track_rows = {}
        mode = self.var_mode.get() if hasattr(self, 'var_mode') else 'CD 擷取'
        if hasattr(self, 'lbl_empty'):
            # CD 不需要來源檔名與規格欄；本機標籤編輯不輸出新格式。
            hidden = {'CD 擷取': ('disc', 'specs', 'source'), 'CD 健康檢測': ('disc', 'specs', 'source', 'target')}.get(mode, ())
            tree.configure(displaycolumns=[c for c in tree['columns'] if c not in hidden])
            self._update_empty_state(mode)
        if not self.current_metadata:
            if hasattr(self, 'var_track_count'): self.var_track_count.set('')
            return
        meta = self.current_metadata
        query = self.var_filter.get().casefold()
        def number(value):
            try: return int(value)
            except (ValueError, TypeError): return 1000000
        tracks = sorted(enumerate(meta['tracks']), key=lambda pair: (number(effective_metadata(meta, pair[1]).get('disc') or 1), number(pair[1].get('num'))))
        for index, track in tracks:
            source = track.get('source_path', '')
            if query and query not in ' '.join((track.get('title', ''), track.get('artist', ''), source)).casefold(): continue
            iid = str(index)
            self._track_rows[iid] = track
            specs = track.get('_audio_specs', {})
            length = float(track.get('duration') or 0)
            spec_text = f"{specs.get('codec', '')} {specs.get('sample_rate', '')} Hz / {specs.get('bits_per_sample') or '?'} bit / {specs.get('channels', '')} ch" if specs else 'CD 44.1 kHz / 16 bit / 2 ch' if not source else ''
            try:
                target = format_track_filename(self.var_filename_template.get(), filename_values(meta, track),
                                               Path(source).suffix or PROFILES[self.combo_format.get()][1])
                if self.var_mode.get() != '本機標籤編輯': target = format_track_filename(self.var_filename_template.get(), filename_values(meta, track), PROFILES[self.combo_format.get()][1])
                elif not self.var_rename.get(): target = Path(source).name
            except (ValueError, KeyError): target = '待核對格式'
            current = effective_metadata(meta, track)
            tags = ('skipped',) if track.get('_skip') else ('odd',) if len(tree.get_children()) % 2 else ()
            tree.insert('', 'end', iid=iid, tags=tags, values=('—' if track.get('_skip') else '✓', current.get('disc') or 1, track.get('num'),
                track.get('title'), track.get('artist'), f'{int(length)//60}:{int(length)%60:02d}' if length else '', spec_text,
                Path(source).name if source else self.combo_drives.get(), target,
                getattr(self, '_track_status', {}).get((source or f"{self.combo_drives.get()} Track {track['num']}").casefold(), '略過' if track.get('_skip') else '待處理')))
        tree.selection_set([iid for iid in selection if tree.exists(iid)])
        if hasattr(self, 'var_track_count'):
            enabled = sum(not t.get('_skip') for t in meta['tracks'])
            self.var_track_count.set(f'{len(meta["tracks"])} 首｜處理 {enabled} 首' + (f'｜符合篩選 {len(tree.get_children())} 首' if query else ''))

    def _update_empty_state(self, mode):
        """曲目表沒有內容時，直接告訴使用者下一步要做什麼。"""
        if self.current_metadata:
            self.lbl_empty.place_forget()
            return
        message = {'CD 擷取': '放入音樂 CD，按右上方「搜尋專輯資訊」（F5）\n找到後選擇最符合的版本，曲目會列在這裡',
                   'CD 健康檢測': '健康檢測不需要專輯資料，也不輸出音檔\n選擇光碟機後按下方「開始健康檢測」',
                   '本機標籤編輯': '按「載入音檔…」或「加入資料夾…」（Ctrl+O）\n可直接修改標籤，或再搜尋專輯資訊套用',
                   '本機音檔轉換': '按「載入音檔…」或「加入資料夾…」（Ctrl+O）\n原檔會保留，轉檔結果另存到輸出資料夾'}[mode]
        self.lbl_empty.config(text=message)
        self.lbl_empty.place(in_=self.track_tree, relx=.5, rely=.55, anchor='center')
        self.lbl_empty.lift()

    def set_track_selection(self, enabled):
        if self._busy or not self.current_metadata: return
        for track in self._track_rows.values():
            if not track.get('read_error'): track['_skip'] = not enabled
        self.refresh_track_table()

    def toggle_selected_tracks(self, event=None):
        if not self._busy:
            for iid in self.track_tree.selection():
                track = self._track_rows.get(iid)
                if track is not None and not track.get('read_error'): track['_skip'] = not track.get('_skip', False)
            self.refresh_track_table()
        return 'break'

    def on_track_selected(self, event=None):
        selected = self.track_tree.selection()
        if selected:
            track = self._track_rows.get(selected[0], {})
            self.var_path.set(track.get('source_path') or f"CD Track {track.get('num', '')}")

    def on_compare_cover(self):
        if self._busy or not self.current_metadata: return
        meta = self.current_metadata
        track = next((t for t in meta['tracks'] if t.get('source_path') and not t.get('_skip')), None)
        try:
            pictures = embedded_pictures(track['source_path']) if track else []
            candidate = meta.get('_candidate_cover_path') or meta.get('cover_path')
            dialog = CoverCompareDialog(self.root, pictures, candidate, meta.get('_candidate_cover_origin', ''))
            if not self._wait_dialog(dialog) or dialog.result_data is None: return
            with Image.open(BytesIO(dialog.result_data)) as image: extension = '.png' if image.format == 'PNG' else '.jpg'
            path = Path(self.meta_mgr._cover_cache()) / ('selected-' + uuid.uuid4().hex + extension)
            path.write_bytes(dialog.result_data)
            meta.update(cover_path=str(path), cover_action='replace_front')
            self._update_ui_state(meta)
        except (OSError, ValueError) as exc:
            messagebox.showerror('無法讀取封面', str(exc), parent=self.root)

    def selected_sources(self):
        return [name for name, variable in self.source_vars.items() if variable.get()]

    def _resolve_genre(self, meta, prompt_empty=False, initial=''):
        raw = meta.get('genre')
        if clean_genre(raw):
            return True
        if not prompt_empty and (raw is None or isinstance(raw, str) and not raw.strip()):
            return True
        dialog = GenreDialog(self.root, value=raw, initial=initial, source=meta.get('source', ''),
                             suggestions=meta.get('_genre_suggestions', ()))
        if not self._wait_dialog(dialog) or dialog.result_genre is None:
            return False
        meta['genre'] = dialog.result_genre
        return True

    def _remember_genres(self, values):
        try:
            remember_genres(values)
        except (OSError, ValueError) as exc:
            self.log_message(f'曲風歷史未能儲存，原有歷史檔會保留：{exc}')

    def _remember_result_genres(self, meta, result):
        if not isinstance(meta, dict) or not isinstance(result, dict):
            return
        self._remember_genres(effective_metadata(meta, row['track']).get('genre')
                              for row in result.get('items', [])
                              if row.get('status') == 'success' and isinstance(row.get('track'), dict))

    def _prepare_job(self):
        if self.var_mode.get() == 'CD 健康檢測': return self._prepare_inspection_job()
        if not self.current_metadata: return None
        mode = self.var_mode.get()
        meta = copy.deepcopy(self.current_metadata)
        if not self._resolve_genre(meta): return None
        if meta.get('genre') != self.current_metadata.get('genre'):
            self.current_metadata['genre'] = meta.get('genre')
            self._update_ui_state(self.current_metadata)
        profile = self.combo_format.get()
        options = validate_encoding(profile, self.encoding_profiles.get(profile)) if mode != '本機標籤編輯' else None
        paths = self.local_files[:] if mode != 'CD 擷取' and self.local_files is not None else None
        if mode != 'CD 擷取' and not paths: raise ValueError('請先載入本機音檔')
        job = dict(id=uuid.uuid4().hex, name=meta.get('album') or '未命名專輯', mode=mode, metadata=meta, paths=paths,
                   drive=self.combo_drives.get(), output=self.var_output.get(), profile=profile, encoding=options,
                   encoder=self.combo_freac.get(), eject=self.var_auto_eject.get(), rename=self.var_rename.get(),
                   conflict='number' if self.var_conflict.get() == '自動加流水號' else 'skip',
                   template=self.var_filename_template.get(), state='待執行')
        job['verification'] = copy.deepcopy(self.verification_settings)
        rows = self._plan_job(job)
        if not any(row['status'] == 'pending' for row in rows):
            messagebox.showinfo('沒有待處理項目', '所有項目均未變更、未選取或有名稱衝突。', parent=self.root)
            return None
        preview_meta = copy.deepcopy(meta)
        if mode != '本機標籤編輯': preview_meta['_preview_encoding'] = encoding_summary(profile, options)
        if mode == 'CD 擷取':
            preview_meta['_preview_verification'] = ('CD 讀取：雙次完整讀取；不一致時列為失敗，不輸出音檔。'
                if job['verification']['double_read'] else
                '警告：未啟用雙次讀取；即使轉檔完成仍標示「未校驗」。無損編碼一致不能證明 CD 讀取正確。')
            preview_meta['_preview_verification'] += f"\n擷取讀取偏移：{job['verification']['read_offset_samples']:+d} 取樣（光碟首尾缺少音訊時補靜音，不超讀；未自動校正）。"
            preview_meta['_preview_verification'] += '\nCD 讀取倍速要求：'+read_speed_label(job['verification']['read_speed'])+'（實際依光碟機／光碟決定）。'
        preview = WritePreviewDialog(self.root, rows, preview_meta, mode == '本機標籤編輯')
        if not self._wait_dialog(preview) or not preview.confirmed: return None
        if job['rename'] or mode != '本機標籤編輯':
            try: save_filename_template(job['template'])
            except OSError as exc: self.log_message(f'命名設定未能儲存，本次仍使用預覽內容：{exc}')
        job['rows'] = rows
        try: save_settings(dict(output_profile=profile, output_directory=job['output'], conflict=self.var_conflict.get(), rename=job['rename']))
        except OSError as exc: self.log_message(f'偏好設定未能儲存：{exc}')
        return job

    def _plan_job(self, job):
        if job['mode'] == 'CD 讀取檢測':
            if not job.get('disc_toc'):
                return [dict(row, status='pending', reason='') for row in job['rows']]
            return self.engine.plan_cd_inspection(job['drive'], job['disc_toc'], job['metadata']['tracks'])
        if job['mode'] == '本機標籤編輯':
            return self.engine.plan_local_files(job['paths'], job['metadata'], job['rename'], job['conflict'], job['template'])
        if job['mode'] == '本機音檔轉換':
            return self.engine.plan_conversion(job['paths'], job['output'], job['profile'], job['metadata'], job['conflict'], job['template'], job['encoding'])
        return self.engine.plan_rip(job['drive'], job['output'], job['profile'], job['metadata'], job['conflict'], job['template'], job['encoding'])

    def _start_current_job(self):
        try:
            job = self._prepare_job()
            if job:
                self._jobs.append(job)
                self._run_jobs([job])
        except (OSError, ValueError) as exc: messagebox.showerror('無法開始', str(exc), parent=self.root)

    def on_queue_add(self):
        if self._busy: return
        try:
            job = self._prepare_job()
            if job is None: return
            for pending in self._jobs:
                if pending['state'] != '待執行': continue
                overlap = set(p.casefold() for p in job['paths'] or []) & set(p.casefold() for p in pending['paths'] or [])
                if overlap and '本機標籤編輯' in (job['mode'], pending['mode']):
                    raise ValueError('相同來源已在會修改標籤／名稱的待執行工作中，請先完成該工作')
            self._jobs.append(job)
            self.refresh_queue()
            self.notebook.select(1)
            self.log_message('工作已加入佇列，保存目前的資訊、命名與編碼設定快照。')
        except (OSError, ValueError) as exc: messagebox.showerror('無法加入工作', str(exc), parent=self.root)

    def refresh_queue(self):
        self.queue_tree.delete(*self.queue_tree.get_children())
        for job in self._jobs:
            result = job.get('result')
            summary = ('成功 {success}／失敗 {failed}／略過 {skipped}／取消 {cancelled}'.format(**result) if result else '')
            if result and result.get('verification_report'):
                summary = result_summary(result) if result.get('health_status') else '完成 {success}／失敗 {failed}／略過 {skipped}／取消 {cancelled}'.format(**result)
                checks = [row.get('verification', {}) for row in result['items']]
                summary += f"｜雙次一致 {result['read_consistent']}｜未校驗 {result['read_unverified']}｜編碼一致 {sum(row.get('lossless_compare') == 'match' for row in checks)}"
                if result.get('report_error'): summary += '｜報告保存失敗'
            self.queue_tree.insert('', 'end', iid=job['id'], values=(job['name'], job['mode'], job['state'], summary))

    def on_run_queue(self):
        if not self._busy: self._run_jobs([job for job in self._jobs if job['state'] == '待執行'])

    def on_remove_jobs(self):
        if self._busy: return
        selected = set(self.queue_tree.selection())
        self._jobs = [job for job in self._jobs if job['id'] not in selected or job['state'] != '待執行']
        self.refresh_queue()

    def on_stop_after_job(self):
        if getattr(self, '_queue_running', False):
            self._stop_after_job.set()
            self.log_message('將完成目前工作後停止；剩餘待執行工作會保留在佇列。')

    def _run_jobs(self, jobs):
        if not jobs:
            messagebox.showinfo('沒有工作', '佇列中沒有待執行工作', parent=self.root)
            return
        self._queue_running = True
        self._queue_size, self._queue_index = len(jobs), 0
        self._job_started = time.monotonic()
        self.progress_track.config(value=0)
        self.progress_total.config(value=0)
        self._stop_after_job.clear()
        self.engine.stop_flag = False
        self._set_busy(True)
        self.btn_stop.config(state='normal')
        self.btn_stop_after.config(state='normal')
        self.refresh_queue()
        def task():
            try:
                for index, job in enumerate(jobs):
                    if self.engine.stop_flag or self._stop_after_job.is_set(): break
                    self._queue_index = index
                    job['state'] = '執行中'
                    self.root.after(0, self.refresh_queue)
                    paths, loaded = None, None
                    if job['mode'] != 'CD 讀取檢測': self.last_metadata = copy.deepcopy(job['metadata'])
                    try:
                        if job['mode'] == '本機標籤編輯':
                            paths = self.engine.process_local_files(job['paths'], job['metadata'], rename=job['rename'],
                                conflict=job['conflict'], filename_template=job['template'])
                            loaded = self.engine.read_local_metadata(paths)
                        elif job['mode'] == '本機音檔轉換':
                            self.engine.convert_local_files(job['paths'], job['output'], job['profile'], job['metadata'],
                                conflict=job['conflict'], filename_template=job['template'], encoding_options=job['encoding'])
                        else:
                            if not self.meta_mgr.disc_reader.read_drive(job['drive']):
                                raise RuntimeError('光碟尚未就緒，請放入音樂 CD 並等候辨識後重試失敗項目')
                            expected = job['metadata'].get('_disc_signature')
                            if expected and self.meta_mgr.disc_reader.get_mb_discid() != expected:
                                raise RuntimeError('光碟已更換，與這份專輯工作不符；請重新搜尋與核對')
                            toc = self.meta_mgr.disc_reader.get_toc()
                            if job['mode'] == 'CD 讀取檢測':
                                if job.get('disc_toc') and job['disc_toc'] != toc:
                                    raise RuntimeError('光碟已更換，請建立新的檢測工作')
                                job['disc_toc'] = toc
                                job['rows'] = self._plan_job(job)
                                job['metadata']['tracks'] = [copy.deepcopy(row['track']) for row in job['rows']]
                                self.engine.inspect_cd(job['drive'], toc, job['metadata']['tracks'], job['encoder'],
                                                       health_settings=job['health_settings'])
                            else:
                                self.engine.start_rip(job['drive'], job['output'], job['profile'], job['metadata'], job['encoder'],
                                    job['eject'], conflict=job['conflict'], filename_template=job['template'], encoding_options=job['encoding'],
                                    verification=job['verification'], disc_toc=toc)
                        job['result'] = copy.deepcopy(self.engine.last_result)
                    except Exception as exc:
                        self.log_message(f'工作未完成：{exc}')
                        rows = copy.deepcopy(job['rows'])
                        for row in rows:
                            if row['status'] == 'pending': row.update(status='cancelled' if self.engine.stop_flag else 'failed', reason=str(exc))
                        job['result'] = {key: sum(row['status'] == key for row in rows) for key in ('success', 'failed', 'skipped', 'cancelled')}
                        job['result']['items'] = rows
                    result = job['result']
                    job['state'] = '有失敗' if result['failed'] else '已取消' if result['cancelled'] else '完成'
                    if job['state'] == '完成' and job['mode'] in ('CD 擷取', 'CD 讀取檢測') and result['success']:
                        job['state'] = '完成（未校驗）' if result.get('read_unverified') else '完成（雙次一致）'
                    if job['mode'] == 'CD 讀取檢測' and result.get('health_status') == 'advanced_check_inconclusive':
                        job['state'] = '進階檢測待確認'
                    self.root.after(0, self._job_finished, job, paths, loaded, index, len(jobs))
            finally:
                self.root.after(0, self._queue_finished, jobs)
        self._start_worker(task)

    def _job_finished(self, job, paths, loaded, queue_index=0, queue_size=1):
        if self._closing: return
        if job['mode'] != 'CD 讀取檢測':
            self._remember_result_genres(job.get('metadata'), job.get('result'))
        if paths is not None and self.local_files == job['paths']:
            self.local_files, self.current_metadata = paths, loaded
            self._saved_metadata = copy.deepcopy(loaded)
            self._reset_versions(loaded)
        self._track_status = {}
        for row in job['result'].get('items', []):
            key = row['target'] if row['status'] == 'success' and job['mode'] == '本機標籤編輯' else row['source']
            self._track_status[key.casefold()] = {'success': '成功', 'failed': '失敗', 'skipped': '略過', 'cancelled': '取消'}.get(row['status'], row['status'])
            if job['mode'] in ('CD 擷取', 'CD 讀取檢測'):
                self._track_status[key.casefold()] = cd_track_status(row)
        self.refresh_track_table()
        self.refresh_queue()
        result = job['result']
        processed = result['success']+result['failed']+result['skipped']
        self._show_progress(dict(stage=job['state'], index=processed, total=len(result['items']), detail=result_summary(result),
                                 queue_index=queue_index, queue_size=queue_size, finished=True))

    def _queue_finished(self, jobs=None):
        self._queue_running = False
        self.btn_stop_after.config(state='disabled')
        if not self._closing:
            self.reset_ui()
            self.notebook.select(1)
            if jobs:
                completed = [job['result'] for job in jobs if 'result' in job]
                result = {key: sum(row[key] for row in completed) for key in ('success', 'failed', 'skipped', 'cancelled')}
                result['items'] = [row for value in completed for row in value['items']]
                if len(completed) == 1 and completed[0].get('health_status'):
                    result.update(health_status=completed[0]['health_status'], verification_report=completed[0]['verification_report'])
                remaining = len(jobs)-len(completed)
                state = '整批已停止' if remaining or result['cancelled'] else '整批處理結束'
                self.log_message(state+'｜'+result_summary(result)+(f'｜未執行 {remaining} 個工作' if remaining else ''))

    def _show_progress(self, event):
        if self._closing: return
        fraction = min(max(event.get('fraction', 0), 0), 1)
        total = max(event['total'], 1)
        current = min((event['index'] + fraction) / total, 1)
        queue_index = event.get('queue_index', getattr(self, '_queue_index', 0))
        queue_size = event.get('queue_size', getattr(self, '_queue_size', 1))
        overall = (queue_index + current) / max(queue_size, 1)
        self.progress_track.config(value=100 if event['index'] >= total else fraction * 100)
        self.progress_total.config(value=overall * 100)
        elapsed = time.monotonic() - getattr(self, '_job_started', time.monotonic())
        remaining = f'｜估計剩餘 {int(elapsed*(1-overall)/overall)} 秒' if overall > 0.01 and not event.get('finished') else ''
        self.lbl_status.config(text=f"{event['stage']}｜{event['index']}/{total}｜{event['detail']}{remaining}")

    def _post_progress(self, event):
        # 在工作執行緒送出當下保存佇列位置，避免延遲顯示時誤用下一工作的序號。
        event = dict(event, queue_index=getattr(self, '_queue_index', 0), queue_size=getattr(self, '_queue_size', 1))
        self.root.after(0, self._show_progress, event)

    def on_retry_failed(self):
        if self._busy: return
        selected = set(self.queue_tree.selection())
        retries = []
        for job in self._jobs:
            if selected and job['id'] not in selected: continue
            retry = retry_job(job)
            if retry:
                retry['id'] = uuid.uuid4().hex
                try: retry['rows'] = self._plan_job(retry)
                except (ValueError, OSError) as exc:
                    messagebox.showerror('無法重試', str(exc), parent=self.root)
                    return
                retries.append(retry)
        if not retries:
            messagebox.showinfo('沒有失敗項目', '選取的工作沒有失敗項目可重試', parent=self.root)
            return
        self._jobs.extend(retries)
        self._run_jobs(retries)

    def on_export_results(self):
        path = filedialog.asksaveasfilename(title='匯出工作結果', defaultextension='.json', filetypes=[('JSON 工作報告', '*.json')])
        if not path: return
        hide = messagebox.askyesno('報告路徑', '是否遮蔽報告中的個人檔案路徑？分享報告時建議選「是」。', parent=self.root)
        report = dict(version=UA_VER, jobs=copy.deepcopy(self._jobs), log=self.txt_log.get('1.0', 'end'))
        if hide: report = redact_report(report)
        try: Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        except OSError as exc: messagebox.showerror('匯出失敗', str(exc), parent=self.root)

    # ... (log_message, _append_log, refresh_drives, browse_folder, update_cover_preview, on_select_cover 保持不變) ...
    def log_message(self, msg):
        if not getattr(self, '_closing', False): self.root.after(0, self._append_log, msg)
    def _append_log(self, msg):
        if getattr(self, '_closing', False): return
        self.txt_log.config(state="normal")
        self.txt_log.insert("end", f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        if int(self.txt_log.index('end-1c').split('.')[0]) > 5000: self.txt_log.delete('1.0', '1001.0')
        self.txt_log.see("end"); self.txt_log.config(state="disabled")
        self.lbl_status.config(text=msg)
    def refresh_drives(self):
        drives = self.meta_mgr.get_cd_drives()
        self.combo_drives['values'] = drives
        if drives: self.combo_drives.current(0)
    def browse_folder(self):
        if d := filedialog.askdirectory(): self.var_output.set(d)
    def update_cover_preview(self, img_path):
        self._cover_original = None
        self._cover_message = '尚無封面'
        try:
            if not img_path and self.current_metadata:
                track = next((t for t in self.current_metadata['tracks'] if t.get('source_path') and not t.get('_skip')), None)
                pictures = embedded_pictures(track['source_path']) if track else []
                if pictures: img_path = BytesIO(next((p for p in pictures if p['type'] == 3), pictures[0])['data'])
            if img_path and (isinstance(img_path, BytesIO) or os.path.exists(img_path)):
                with Image.open(img_path) as image:
                    self._cover_original = ImageOps.exif_transpose(image).convert('RGBA')
        except (OSError, ValueError, Image.DecompressionBombError):
            self._cover_message = '封面無法讀取'
        self.render_cover_preview()

    def render_cover_preview(self, event=None):
        canvas = self.lbl_cover
        width, height = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
        canvas.delete('all')
        self.cover_image_ref = None
        original = getattr(self, '_cover_original', None)
        if original is not None and width > 4 and height > 4:
            image = ImageOps.contain(original, (width-4, height-4), Image.Resampling.LANCZOS)
            self.cover_image_ref = ImageTk.PhotoImage(image)
            canvas.create_image(width/2, height/2, image=self.cover_image_ref, anchor='center')
        else:
            canvas.create_text(width/2, height/2, text=getattr(self, '_cover_message', '尚無封面'), anchor='center',
                               fill=COLORS['muted'])
    def on_select_cover(self):
        if getattr(self, '_busy', False): return
        file_path = filedialog.askopenfilename(filetypes=[("Images", "*.jpg;*.jpeg;*.png")])
        if file_path:
            if self.current_metadata:
                self.current_metadata["cover_path"] = file_path
                self.current_metadata['cover_action'] = 'replace_front'
                self.var_cover_action.set('替換正面')
                self.update_cover_preview(file_path)
                self.log_message(f"已手動設定封面: {os.path.basename(file_path)}")

    def on_load_local(self):
        if getattr(self, '_busy', False): return
        files = filedialog.askopenfilenames(
            title="選擇本機音檔 (可多選)", 
            filetypes=[("Audio Files", "*.mp3;*.m4a;*.flac;*.wav")]
        )
        if not files: return
        self._load_local_paths(files)
        
    def handle_local_files_result(self, meta):
        if getattr(self, '_closing', False): return
        self._set_busy(False)
        self.current_metadata = meta
        self._saved_metadata = copy.deepcopy(meta)
        self._remember_genres(effective_metadata(meta, track).get('genre')
                              for track in meta.get('tracks', []) if not track.get('read_error'))
        self._track_status = {}
        self.last_candidates = []
        self._reset_versions(meta)
        self.last_track_count = len(self.local_files)
        self.btn_reselect.config(state="disabled")
        self.btn_cd_mode.config(state="normal")
        self.btn_start.config(text="3. 寫入標籤 (本機)")
        self._update_ui_state(self.current_metadata)
        if hasattr(self, 'var_cover_action'): self.var_cover_action.set('保留原圖')
        self.log_message("✅ 本機音檔標籤讀取完成，可點選「1. 搜尋資訊」取得專輯資料，再編輯及寫入標籤。")
        self.log_message('📝 按「寫入標籤」時，會依目前勾選狀態套用檔名格式；預設開啟重新命名，可取消勾選保留原檔名。')
        self.log_message("🖼️ 選擇資料庫版本後會嘗試帶入封面；未取得新封面時，保留各音檔原圖。")

    def on_switch_to_cd(self):
        if getattr(self, '_busy', False): return
        if hasattr(self, 'var_mode'):
            if not self._confirm_discard(): return
            self.var_mode.set('CD 擷取')
            self._active_mode = 'CD 擷取'
        self.local_files = None
        self.current_metadata = None
        self._saved_metadata = None
        self.last_candidates = []
        self._reset_versions()
        self.last_track_count = 0
        self.btn_start.config(text="3. 開始轉檔", state="disabled")
        for button in (self.btn_edit, self.btn_cover, self.btn_reselect, self.btn_cd_mode):
            button.config(state="disabled")
        self._show_album(None)
        self.update_cover_preview(None)
        self.log_message("💿 已返回光碟模式，可點選「1. 搜尋資訊」讀取光碟資料。")
        if hasattr(self, 'track_tree'):
            self.refresh_track_table()
            self._apply_mode_state()

    def on_read_cd(self):
        if getattr(self, '_busy', False): return
        if getattr(self, 'local_files', None) is not None:
            self.on_manual_search(all_sources=True)
            return
        self.local_files = None
        self.btn_start.config(text="3. 開始轉檔")
        drive = self.combo_drives.get()
        if not drive: return
        self._set_busy(True)
        self.btn_edit.config(state="disabled"); self.btn_start.config(state="disabled"); self.btn_cover.config(state="disabled"); self.btn_reselect.config(state="disabled")
        
        use_cdtext = self.var_use_cdtext.get()
        if hasattr(self, 'source_vars'):
            self.meta_mgr.cancel_event.clear()
            self.btn_stop.config(state='normal')
        sources = self.selected_sources() if hasattr(self, 'source_vars') else None
        def task():
            self.log_message(f"讀取 {drive} (搜尋所有來源)...")
            candidates, track_count = (self.meta_mgr.fetch_all_candidates(drive, use_cdtext, sources=sources) if sources is not None else
                                       self.meta_mgr.fetch_all_candidates(drive, use_cdtext))
            if hasattr(self, 'source_vars'):
                signature = self.meta_mgr.disc_reader.get_mb_discid()
                for candidate in candidates: candidate['_disc_signature'] = signature
                self._pending_disc_signature = signature
            self.root.after(0, self._finish_manual_search, candidates, track_count)
        self._start_worker(task)

    def on_manual_search(self, all_sources=False):
        if getattr(self, '_busy', False): return
        is_local = getattr(self, 'local_files', None) is not None
        if not is_local:
            drive = self.combo_drives.get()
            if not drive: return
        
        art = self.current_metadata.get("artist", "") if self.current_metadata else ""
        alb = self.current_metadata.get("album", "") if self.current_metadata else ""
        if self.current_metadata and not art:
            art = next((t.get('artist', '') for t in self.current_metadata.get('tracks', []) if t.get('artist')), '')
        if art == "Unknown Artist": art = ""
        if alb == "Unknown Album": alb = ""
        if is_local and all_sources:
            dialog = ManualSearchDialog(self.root, art, alb, title="搜尋本機專輯（多來源）", allow_empty=True)
        else:
            dialog = ManualSearchDialog(self.root, art, alb)
        if not self._wait_dialog(dialog): return
        
        if dialog.artist or dialog.album or (all_sources and dialog.submitted):
            if hasattr(self, 'source_vars'):
                self.meta_mgr.cancel_event.clear()
                self.btn_stop.config(state='normal')
            sources = self.selected_sources() if hasattr(self, 'source_vars') else None
            self._set_busy(True)
            self.btn_edit.config(state="disabled"); self.btn_start.config(state="disabled"); self.btn_cover.config(state="disabled"); self.btn_reselect.config(state="disabled")
            for button in (self.btn_read, self.btn_load_local, self.btn_manual, self.btn_cd_mode, self.btn_inherit):
                button.config(state="disabled")
            
            def task():
                if is_local:
                    physical_count = len(self.local_files)
                else:
                    if not self.meta_mgr.disc_reader.read_drive(drive): physical_count = 15
                    else:
                        physical_count = self.meta_mgr.disc_reader.get_track_count()
                        if physical_count == 0: physical_count = 15
                
                if is_local and all_sources:
                    results = (self.meta_mgr.fetch_local_candidates(self.local_files[:], dialog.artist, dialog.album, sources=sources)
                               if sources is not None else self.meta_mgr.fetch_local_candidates(self.local_files[:], dialog.artist, dialog.album))
                    self.root.after(0, lambda: self._finish_manual_search(results, physical_count))
                    return
                self.log_message(f"📡 自訂搜尋 iTunes: {dialog.artist} - {dialog.album}")
                # 傳入 0 讓引擎不強制核對軌數，避免匹配失敗
                with query_context(getattr(self.meta_mgr, 'cancel_event', threading.Event())):
                    results = iTunesQueryEngine.query(dialog.artist, dialog.album, 0, self.log_message)
                
                for idx, res in enumerate(results):
                    res.setdefault('cover_path', None)
                    if not is_local:
                        res = self.meta_mgr._ensure_tracks(res, physical_count)
                    res["source"] = f"iTunes 自訂 (#{idx+1})"
                self.root.after(0, lambda: self._finish_manual_search(results, physical_count))

            def safe_task():
                try:
                    task()
                except Exception as error:
                    self.log_message(f"❌ 搜尋專輯資訊失敗: {error}")
                    self.root.after(0, self._restore_search_controls)
            self._start_worker(safe_task)

    def _finish_manual_search(self, results, track_count):
        try:
            self.handle_search_results(results, track_count)
        finally:
            if not getattr(self, 'cover_loading', False):
                self._restore_search_controls()

    def _restore_search_controls(self):
        if getattr(self, '_closing', False): return
        self._set_busy(False)
        self.btn_stop.config(state='disabled')
        for button in (self.btn_read, self.btn_load_local, self.btn_manual):
            button.config(state='normal')
        if self.current_metadata:
            self._update_ui_state(self.current_metadata)
        self.btn_cd_mode.config(state='normal' if getattr(self, 'local_files', None) is not None else 'disabled')

    def on_reselect_meta(self):
        if getattr(self, '_busy', False): return
        if self.last_candidates or getattr(self, '_saved_versions', []):
            self.handle_search_results(self.last_candidates, self.last_track_count)

    def handle_search_results(self, candidates, track_count):
        if getattr(self, '_closing', False): return
        self._remember_edited_version()
        signature = next((c.get('_disc_signature') for c in candidates if c.get('_disc_signature')),
                         getattr(self, '_pending_disc_signature', None))
        if hasattr(self, 'track_tree'):
            candidates = copy.deepcopy(candidates)
            duration = sum(float(t.get('duration') or 0) for t in self.current_metadata.get('tracks', [])) if self.current_metadata else 0
            for candidate in candidates:
                source = candidate.get('source', '')
                candidate['_match_basis'] = '音長估算' if '音長估算' in source else '關鍵字' if any(x in source for x in ('關鍵字', '自訂', 'iTunes')) else '實體 CD'
                candidate['_track_delta'] = len(candidate.get('tracks', [])) - track_count
                lengths = [float(t.get('duration') or 0) for t in candidate.get('tracks', [])]
                candidate['_duration_delta'] = sum(lengths)-duration if duration and lengths and all(lengths) else None
            candidates.sort(key=lambda c: (abs(c['_track_delta']), abs(c['_duration_delta']) if c['_duration_delta'] is not None else float('inf')))
        is_local = getattr(self, 'local_files', None) is not None
        self.last_candidates = candidates
        self.last_track_count = track_count
        
        meta = None
        selected = False
        choices = self._saved_choices(signature, track_count) + candidates
        if not choices:
            if is_local:
                self.log_message("⚠️ 未找到專輯資料，保留目前的本機音檔資訊；可修改關鍵字再搜尋。")
                self.btn_reselect.config(state="disabled")
                self._update_ui_state(self.current_metadata)
                return
            meta = self._create_blank_meta(track_count)
            if signature: meta['_disc_signature'] = signature
            self.log_message("⚠️ 未找到資料，使用空白模板")
        else:
            dialog = CandidateSelectionDialog(self.root, choices)
            if not self._wait_dialog(dialog): return
            if dialog.selected_data and dialog.selected_data.get('_saved_edit'):
                self._restore_saved_version(dialog.selected_data)
                return
            if dialog.selected_data:
                # 完整拷貝選取的資料，防止修改操作污染原始候選清單
                meta = copy.deepcopy(dialog.selected_data)
                selected = True
                self.log_message(f"✅ 已選擇來源: {meta.get('source')}")
            else:
                if is_local or self.current_metadata:
                    self.log_message("已取消選擇，保留目前的資料。")
                    if self.current_metadata: self._update_ui_state(self.current_metadata)
                    return
                meta = self._create_blank_meta(track_count)
                if signature: meta['_disc_signature'] = signature
                self.log_message("⚠️ 使用者取消選擇，使用空白模板")

        cover_request = copy.deepcopy(meta)
        if is_local:
            mapping = TrackMappingDialog(self.root, self.current_metadata, meta)
            if not self._wait_dialog(mapping): return
            if mapping.result_data is None:
                self.log_message('已取消曲目對應，保留目前本機資訊。')
                return
            meta = mapping.result_data
            meta['cover_path'] = self.current_metadata.get('cover_path')
            meta['cover_action'] = self.current_metadata.get('cover_action', 'keep')
        initial = self.current_metadata.get('genre', '') if is_local else ''
        if selected and self._discogs_ready():
            # 先到 Discogs 查曲風，完成後再決定是否需要詢問曲風。
            self._lookup_discogs(meta, lambda result: self._finish_selection(
                meta, cover_request, is_local, initial, selected, result))
            return
        self._finish_selection(meta, cover_request, is_local, initial, selected, None)

    def _finish_selection(self, meta, cover_request, is_local, initial, selected, discogs=None):
        if getattr(self, '_closing', False): return
        if discogs: self._apply_discogs(meta, discogs)
        if selected and not self._resolve_genre(meta, prompt_empty=True, initial=initial):
            self.log_message('已取消設定曲風；保留原有資料，未套用此次來源。')
            return
        self.current_metadata = meta
        self._mark_applied(meta)
        self._update_ui_state(meta)
        if is_local:
            self.log_message('📝 已套用專輯資訊，請先按「編輯資訊」核對，再按「預覽並寫入標籤」或「預覽並另存轉檔」。')
        if selected:
            self._load_selected_cover(meta, cover_request, is_local)

    def _restore_saved_version(self, version):
        """換回先前保存的編輯版本：資料、曲目對應與封面設定原樣還原，不重新下載封面。"""
        meta = copy.deepcopy(version)
        for key in ('_saved_edit', '_match_basis', '_track_delta', '_duration_delta'):
            meta.pop(key, None)
        cover = meta.get('cover_path')
        if cover and not os.path.isfile(cover):
            meta['cover_path'] = None
            if meta.get('cover_action') == 'replace_front': meta['cover_action'] = 'keep'
            self.log_message('⚠️ 這個版本的封面暫存檔已不存在，改為保留原圖。')
        self.current_metadata = meta
        self._mark_applied(meta)
        self._update_ui_state(meta)
        self.log_message(f"✅ 已換回：{meta.get('source')}")

    def _load_selected_cover(self, meta, request, is_local, allow_fallback=True, automatic=True):
        event = getattr(self.meta_mgr, 'cancel_event', None)
        if event is not None: event.clear()
        token = object()
        self._cover_request_id = token
        self._cover_request_source = request.get('source', '')
        self._cover_request_automatic = automatic
        self.cover_loading = True
        self._set_busy(True)
        self.btn_stop.config(state='normal')
        for button in (self.btn_read, self.btn_load_local, self.btn_manual, self.btn_cd_mode,
                       self.btn_edit, self.btn_start, self.btn_cover, self.btn_reselect, self.btn_inherit):
            button.config(state='disabled')
        self.log_message('🖼️ 正在取得所選版本的專輯封面...')

        def task():
            path = None
            try:
                with query_context(getattr(self.meta_mgr, 'cancel_event', threading.Event())):
                    path = self.meta_mgr.resolve_cover(request)
            except Exception as error:
                self.log_message(f'⚠️ 封面取得失敗，保留原有封面: {error}')
            self.root.after(0, self._finish_selected_cover, token, meta, path, is_local, allow_fallback)
        self._start_worker(task)

    def _finish_selected_cover(self, token, meta, path, is_local, allow_fallback):
        if getattr(self, '_closing', False): return
        if self._cover_request_id is not token:
            return
        self.cover_loading = False
        if self.current_metadata is not meta:
            self._restore_search_controls()
            return
        if path:
            # 直接套用找到的封面；同時保留來源資訊，「封面 › 比較」仍可對照原圖或改回保留原圖。
            meta['cover_path'] = path
            meta['cover_action'] = 'replace_front'
            meta['_candidate_cover_path'] = path
            meta['_candidate_cover_origin'] = getattr(self.meta_mgr, 'cover_origin', '') or self._cover_request_source
            if hasattr(self, 'var_cover_action'): self.var_cover_action.set('替換正面')
            self.update_cover_preview(path)
            self.log_message('✅ 已套用資料來源的封面（寫入時替換正面封面）；如要保留原圖，可在「封面處理」改回「保留原圖」。')
            # 自動帶入的封面屬於這個來源版本，不算使用者編輯。
            snapshot = getattr(self, '_applied_snapshot', None)
            if snapshot is not None and meta is self.current_metadata and getattr(self, '_cover_request_automatic', True):
                self._mark_applied(meta)
        else:
            self.log_message('🖼️ 未取得可用的新封面，保留原有封面。')
        self._restore_search_controls()
        # 保留原本光碟模式的 iTunes 封面選擇器作為補查（預設關閉）；本機查無封面時保留原圖。
        if (getattr(self, 'cover_fallback_prompt', False) and not path and not is_local and allow_fallback and not meta.get('cover_path')
                and meta.get('artist') != 'Unknown Artist' and meta.get('album') != 'Unknown Album'):
            dialog = CoverSelectionDialog(self.root, meta['artist'], meta['album'])
            if not self._wait_dialog(dialog): return
            if dialog.selected_url:
                self._load_selected_cover(meta, {'cover_url': dialog.selected_url}, is_local, allow_fallback=False, automatic=False)

    def _create_blank_meta(self, track_count):
        return {
            "source": "Manual",
            "artist": "Unknown Artist", "album": "Unknown Album", "year": "", "genre": "",
            "disc": "1", "total_discs": "1", "cover_path": None,
            "tracks": [{"num": str(i+1), "title": f"Track {i+1:02d}", "artist": "Unknown Artist"} for i in range(track_count)]
        }

    def on_inherit_meta(self):
        """ [新功能] 沿用上一張的設定 """
        if getattr(self, '_busy', False): return
        if not self.last_metadata or not self.current_metadata:
            messagebox.showwarning("無法沿用", "沒有上一張的紀錄，或目前尚未讀取光碟結構。")
            return
            
        # 複製全域欄位
        self.current_metadata["artist"] = self.last_metadata["artist"]
        self.current_metadata["album"] = self.last_metadata["album"]
        self.current_metadata["genre"] = self.last_metadata["genre"]
        self.current_metadata["year"] = self.last_metadata["year"]
        self.current_metadata["total_discs"] = self.last_metadata["total_discs"]
        self.current_metadata["cover_path"] = self.last_metadata["cover_path"]
        self.current_metadata['cover_action'] = self.last_metadata.get('cover_action', 'keep')
        self.current_metadata['_apply_album_fields'] = True
        
        # 自動增加碟號
        try:
            last_disc = int(self.last_metadata.get("disc", "1"))
            self.current_metadata["disc"] = str(last_disc + 1)
        except: pass
        
        # 注意：不複製曲目列表 (tracks)，因為 Disc 2 的曲目數和名稱通常不同
        # 我們只更新每軌的 Artist (如果是合輯可能需要，但通常繼承 Album Artist 即可)
        for t in self.current_metadata["tracks"]:
            t["artist"] = self.current_metadata["artist"]
            t['disc'] = self.current_metadata['disc']
            t['total_discs'] = self.current_metadata['total_discs']

        self.log_message("✅ 已沿用上一張專輯的資訊 (Artist, Album, Cover...)")
        self._update_ui_state(self.current_metadata)

    def _update_ui_state(self, meta):
        self._show_album(meta)
        self.update_cover_preview(meta.get("cover_path"))
        if hasattr(self, 'var_cover_action'):
            self.var_cover_action.set({'keep': '保留原圖', 'replace_front': '替換正面', 'remove_front': '移除正面'}.get(meta.get('cover_action', 'keep'), '保留原圖'))
        
        self.btn_edit.config(state="normal")
        self.btn_start.config(state="normal")
        self.btn_cover.config(state="normal")
        
        # 如果有上一張的紀錄，啟用沿用按鈕
        if self.last_metadata:
            self.btn_inherit.config(state="normal")
            
        if self.last_candidates or getattr(self, '_saved_versions', []):
            self.btn_reselect.config(state="normal")
        if hasattr(self, 'track_tree'):
            self.refresh_track_table()
            self._apply_mode_state()

    def on_edit_meta(self):
        if getattr(self, '_busy', False): return
        if not self.current_metadata: return
        editor = TrackEditorDialog(self.root, self.current_metadata)
        if not self._wait_dialog(editor): return
        if editor.result_data:
            self.current_metadata = editor.result_data
            self._show_album(self.current_metadata, modified=True)
            self.update_cover_preview(self.current_metadata.get("cover_path"))
            self.log_message("✅ 資訊已更新")
            if hasattr(self, 'track_tree'): self.refresh_track_table()

    def on_cover_action(self, event=None):
        if self.current_metadata and not getattr(self, '_busy', False):
            self.current_metadata['cover_action'] = {'保留原圖': 'keep', '替換正面': 'replace_front', '移除正面': 'remove_front'}[self.var_cover_action.get()]
            if self.current_metadata['cover_action'] == 'replace_front' and not self.current_metadata.get('cover_path'):
                candidate = self.current_metadata.get('_candidate_cover_path')
                if candidate: self.current_metadata['cover_path'] = candidate

    def on_filename_settings(self):
        if getattr(self, '_busy', False): return
        values, extension = None, self.combo_format.get() or 'flac'
        if self.current_metadata:
            meta = sorted_track_metadata(self.current_metadata)
            track = next((t for t in meta['tracks'] if not t.get('_skip')), None)
            if track:
                values = filename_values(meta, track)
                extension = Path(track.get('source_path', '')).suffix.lstrip('.') or extension
        dialog = FilenameFormatDialog(self.root, self.var_filename_template.get(), values, extension)
        if not self._wait_dialog(dialog): return
        if dialog.result_template is not None:
            self.var_filename_template.set(dialog.result_template)

    def _set_busy(self, busy):
        busy = busy or getattr(self, '_closing', False)
        self._busy = busy
        for name in ('btn_read', 'btn_load_local', 'btn_manual', 'btn_cd_mode', 'btn_inherit',
                     'btn_edit', 'btn_start', 'btn_cover', 'btn_reselect', 'btn_restore', 'btn_filename'):
            button = getattr(self, name, None)
            if button is not None:
                button.config(state='disabled' if busy else 'normal')
        if not busy:
            if not self.current_metadata:
                for name in ('btn_edit', 'btn_start', 'btn_cover'):
                    getattr(self, name).config(state='disabled')
            if not self.last_candidates and not getattr(self, '_saved_versions', []): self.btn_reselect.config(state='disabled')
            if not self.last_metadata: self.btn_inherit.config(state='disabled')
            if getattr(self, 'local_files', None) is None: self.btn_cd_mode.config(state='disabled')
        for name in ('btn_folder', 'btn_compare_cover', 'btn_find_cover', 'btn_network', 'btn_queue_add', 'btn_queue_run', 'btn_retry', 'btn_verification'):
            button = getattr(self, name, None)
            if button is not None: button.config(state='disabled' if busy else 'normal')
        if hasattr(self, 'var_mode'): self._apply_mode_state()

    def _start_worker(self, task):
        self._pending_jobs = getattr(self, '_pending_jobs', 0) + 1
        def run():
            try:
                task()
            except Exception as exc:
                self.log_message(f'作業失敗：{exc}')
                self.root.after(0, self._restore_search_controls)
            finally:
                self.root.after(0, self._worker_finished)
        threading.Thread(target=run, daemon=False).start()

    def _wait_dialog(self, dialog):
        self.root.wait_window(dialog)
        return not getattr(self, '_closing', False)

    def _worker_finished(self):
        self._pending_jobs -= 1

    def on_start_rip(self):
        if getattr(self, '_busy', False): return
        if hasattr(self, 'var_mode') and self.var_mode.get() == 'CD 健康檢測':
            self._start_current_job()
            return
        if not self.current_metadata:
            return
        if hasattr(self, 'var_mode'):
            self._start_current_job()
            return
        is_local = getattr(self, 'local_files', None) is not None
        metadata = copy.deepcopy(self.current_metadata)
        if not self._resolve_genre(metadata): return
        if metadata.get('genre') != self.current_metadata.get('genre'):
            self.current_metadata['genre'] = metadata.get('genre')
            self._update_ui_state(self.current_metadata)
        drive, out, fmt = self.combo_drives.get(), self.var_output.get(), self.combo_format.get()
        freac_enc, auto_eject = self.combo_freac.get(), self.var_auto_eject.get()
        rename = self.var_rename.get()
        conflict = 'number' if self.var_conflict.get() == '自動加流水號' else 'skip'
        filename_template = self.var_filename_template.get()
        try:
            rows = (self.engine.plan_local_files(self.local_files, metadata, rename, conflict, filename_template) if is_local else
                    self.engine.plan_rip(drive, out, fmt, metadata, conflict, filename_template))
            if not any(row['status'] == 'pending' for row in rows):
                messagebox.showinfo('沒有待處理檔案', '所有項目均未變更、被略過或存在衝突，沒有檔案需要寫入。', parent=self.root)
                return
            preview = WritePreviewDialog(self.root, rows, metadata, is_local)
            if not self._wait_dialog(preview): return
            if not preview.confirmed:
                return
            if rename or not is_local:
                try:
                    save_filename_template(filename_template)
                except OSError as exc:
                    self.log_message(f'命名設定未能儲存，但本次仍使用已核對的格式：{exc}')
        except Exception as exc:
            messagebox.showerror('無法開始', str(exc), parent=self.root)
            return
        self._set_busy(True)
        self.btn_stop.config(state='normal')
        self.engine.stop_flag = False
        self.last_metadata = copy.deepcopy(metadata)
        paths = self.local_files[:] if is_local else None
        def task():
            result_paths, loaded = None, None
            try:
                if is_local:
                    result_paths = self.engine.process_local_files(paths, metadata, rename=rename, conflict=conflict,
                                                                   filename_template=filename_template)
                    loaded = self.engine.read_local_metadata(result_paths)
                else:
                    self.engine.start_rip(drive, out, fmt, metadata, freac_enc, auto_eject, conflict=conflict,
                                          filename_template=filename_template, verification=self.verification_settings)
            except Exception as exc:
                self.log_message(f'無法完成：{exc}')
            finally:
                self.root.after(0, self._finish_write, result_paths, loaded)
        self._start_worker(task)

    def _finish_write(self, paths, loaded):
        if getattr(self, '_closing', False): return
        self._remember_result_genres(getattr(self, 'last_metadata', None), self.engine.last_result)
        if paths is not None:
            self.local_files = paths
            self.current_metadata = loaded
            self._saved_metadata = copy.deepcopy(loaded)
            self._reset_versions(loaded)
        self.reset_ui()
        if self.engine.last_backup:
            self.log_message('已保留 JSON 檔名紀錄，不保留完整音檔；可從紀錄還原名稱，標籤及封面不會復原。')

    def on_stop(self):
        self.engine.request_stop()
        if hasattr(self, 'source_vars'): self.meta_mgr.request_stop()
        self.log_message('已要求取消；正在執行的工具會停止，檔案提交中會先完成或還原。')
        self.btn_stop.config(state='disabled')

    def reset_ui(self):
        self._set_busy(False)
        if self.current_metadata:
            self._update_ui_state(self.current_metadata)
        self.btn_stop.config(state='disabled')
        self.log_message('--- 作業結束，請核對成功／失敗／略過／取消數量 ---')

    def on_restore_backup(self):
        if getattr(self, '_busy', False): return
        path = filedialog.askopenfilename(title='選擇檔名紀錄或舊備份 manifest.json',
                                          initialdir=str(user_data_dir() / 'backups'),
                                          filetypes=[('CDRipperPro 備份清單', '*.json')])
        if not path: return
        try:
            data = json.loads(Path(path).read_text(encoding='utf-8'))
            if data.get('format') not in ('CDRipperPro-backup-1', 'CDRipperPro-rename-1'):
                raise ValueError('不是有效的備份清單')
            preview = '\n'.join(item['source'] for item in data['items'])
            names_only = (data['format'] == 'CDRipperPro-rename-1'
                          and data.get('restore_mode') != 'originals'
                          and (data.get('restore_mode') == 'names' or data.get('status') in ('completed', 'restored')))
            scope = '僅還原檔名，保留目前標籤與封面；JSON 無法復原已刪除的音檔。' if names_only else '從原始備份／未完成的工作檔還原內容與檔名。'
            if not messagebox.askyesno('核對還原', f'{scope}\n\n還原以下 {len(data["items"])} 個項目：\n{preview}\n\n若檔案已被其他程式修改，將停止以避免覆寫。', parent=self.root):
                return
        except Exception as exc:
            messagebox.showerror('無法讀取備份', str(exc), parent=self.root)
            return
        self._set_busy(True)
        def task():
            try:
                paths = restore_backup(path)
                loaded = self.engine.read_local_metadata(paths)
                self.log_message('已還原原始檔名，標籤與封面維持寫入後內容。' if names_only else '已還原原始檔案與檔名。')
                self.root.after(0, self._restored_files, paths, loaded)
            except Exception as exc:
                self.log_message(f'還原未完成，請保留備份與工作檔：{exc}')
                self.root.after(0, self.reset_ui)
        self._start_worker(task)

    def _restored_files(self, paths, loaded):
        self.local_files = paths
        self.handle_local_files_result(loaded)
        self.reset_ui()

    def on_close(self):
        if getattr(self, '_closing', False): return
        pending = getattr(self, '_pending_jobs', 0)
        if pending or self.engine.running:
            if not messagebox.askyesno('作業進行中', '取消目前工作並等候安全結束後關閉？標籤提交或還原階段會先完成。', parent=self.root):
                return
            self._closing = True
            self.engine.request_stop()
            if hasattr(self.meta_mgr, 'request_stop'): self.meta_mgr.request_stop()
            self._set_busy(True)
            self.log_message('正在等候工作釋放檔案；請勿強制結束程式。')
            self.root.after(100, self._wait_to_close)
        elif self._confirm_discard():
            if any(job['state'] == '待執行' for job in getattr(self, '_jobs', [])) and not messagebox.askyesno(
                    '尚有待執行工作', '關閉後不會保留工作佇列，確定關閉？', parent=self.root): return
            self._close_now()

    def _wait_to_close(self):
        if self._pending_jobs or self.engine.running:
            self.root.after(100, self._wait_to_close)
        else:
            self._close_now()

    def _close_now(self):
        self._closing = True
        self.meta_mgr.close()
        self.root.destroy()
