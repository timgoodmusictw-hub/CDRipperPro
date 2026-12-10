# CDRipperPro

**[繁體中文](#繁體中文)** ｜ **[English](#english)**

![CDRipperPro 主畫面 / Main window](assets/main-window-light.png)

<details>
<summary>深色模式 / Dark mode</summary>

![CDRipperPro 深色模式 / Dark mode](assets/main-window-dark.png)

</details>

---

## 繁體中文

**Windows 專用的 CD 擷取（抓軌）與音樂標籤工作站**：從音樂 CD 或本機音檔出發，查詢多個資料庫取得專輯資訊、曲風與封面，編輯核對後輸出成無損或有損格式，並寫入完整標籤。

- [主要功能](#主要功能)
- [下載與安裝](#下載與安裝)
- [快速上手](#快速上手)
- [完整使用說明](#完整使用說明)
- [使用元件](#使用元件)
- [從原始碼執行與打包](#從原始碼執行與打包)
- [專案結構](#專案結構)
- [隱私與網路連線](#隱私與網路連線)
- [免責聲明與法律聲明](#免責聲明與法律聲明)
- [授權](#授權)

### 主要功能

| 類別 | 功能 |
|---|---|
| **四種工作模式** | CD 擷取、CD 健康檢測、本機標籤編輯、本機音檔轉換 |
| **資料來源** | CD-Text（光碟內建）、MusicBrainz（Disc ID／關鍵字）、GnuDB、iTunes、Discogs 曲風，可自由勾選 |
| **核對與編輯** | 所有候選版本並列（含軌數差、國家、廠牌、目錄號），選定後可逐曲編輯；切換來源前自動保存「我的編輯版本」，可隨時換回 |
| **封面** | 自動從 Cover Art Archive／iTunes／GnuDB 取得並套用，可比較原圖、手動替換或匯出 |
| **曲風** | 可輸入的曲風歷史選單；來源為 Unknown 時提示；Discogs 細分風格（如 Shoegaze）自動補上 |
| **輸出** | ALAC／FLAC／MP3／AAC／WAV，可調壓縮等級、位元率、取樣率、聲道與位元深度；自訂檔名格式 |
| **擷取可靠度** | 選用雙次讀取比對、讀取偏移、讀取倍速、無損輸出 PCM 比對與 JSON／TXT 報告 |
| **整批作業** | 工作佇列、完成目前工作後停止、重試失敗項目、匯出結果（可遮蔽路徑） |
| **安全** | 本機寫入只在驗證後提交；保留 JSON 檔名紀錄可還原名稱；中斷時不留半成品 |
| **介面** | 淺色／深色／跟隨 Windows、介面大小 90%～130%、首次使用設定精靈、可拖曳版面 |

### 下載與安裝

1. 到本專案的 [Releases](../../releases) 下載最新版本的 `CDRipperPro-<版本>-win64.exe`。
2. 這是單一執行檔，放在任何資料夾都能直接執行，不需安裝；fre:ac、FFmpeg、libdiscid 都已內含。每次啟動會先解壓到暫存資料夾，需要幾秒鐘。
3. 系統需求：Windows 10／11 64 位元；CD 擷取需要光碟機（USB 外接亦可）。
4. 執行檔沒有程式碼簽章，第一次執行時 Windows SmartScreen 可能顯示警告；確認檔案來自本專案的 Releases 後，按「其他資訊 › 仍要執行」。每個版本的 SHA-256 列在 Release 說明中，可用 `Get-FileHash` 核對。

> 第一次啟動會開啟 **設定精靈**，約一分鐘即可完成外觀、輸出資料夾、格式、檔名與資料來源設定。**Discogs token** 與 **讀取偏移** 是選用步驟，精靈內附取得方式的教學，不需要的話直接按「下一步」略過。之後可從「工具 › 設定精靈…」重新執行。

### 快速上手

**把 CD 轉成音樂檔**

1. 放入音樂 CD，在上方選擇 **光碟機**。
2. 按右上角 **搜尋專輯資訊**（F5），程式會依序查詢勾選的來源。
3. 在「選擇專輯資訊版本」視窗挑選最符合的一筆（優先看「軌數差」是否為 0，再核對年份、國家、目錄號）。
4. 檢查左側專輯卡片與右側曲目表；需要修改時按 **編輯資訊…**（或在曲目上按 Enter／雙擊）。
5. 在下方「輸出設定」確認輸出資料夾、格式與檔名格式。
6. 按右下角 **預覽並擷取 CD**，核對預覽後開始。完成後可在「工作佇列」查看結果。

**編輯本機音樂的標籤**

1. 按 **載入音檔…**（Ctrl+O）或 **加入資料夾…**，模式會自動切到「本機標籤編輯」。
2. 直接編輯，或按 **搜尋專輯資訊** 套用資料庫版本（會出現曲目對應視窗，逐檔確認）。
3. 按 **預覽並寫入標籤**。預設會依檔名格式改名，可在輸出設定取消勾選「本機寫入後依格式改名」。

**轉換本機音檔格式**：切到 **本機音檔轉換** 模式，載入音檔、選擇輸出格式與資料夾，按 **預覽並另存轉檔**。原始檔案不會被修改。

### 完整使用說明

#### 介面導覽

| 區域 | 內容 |
|---|---|
| 標題列 | 四種模式切換；右側步驟指示「選擇來源 › 搜尋與核對 › 設定輸出並開始」 |
| 來源列 | 光碟機、檢測光碟、載入音檔／資料夾、自訂搜尋 iTunes、搜尋專輯資訊；下方勾選查詢來源 |
| 專輯卡片（左） | 封面（點擊可換圖）、專輯名稱、演出者、年份、曲風、碟號與來源；編輯資訊、封面選單、重新選版本、沿用上一張 |
| 曲目表（右） | 處理勾選、曲號、曲名、演出者、音長、輸出檔名、狀態；可篩選、全選處理／全部略過 |
| 下方分頁 | 輸出設定、工作佇列、作業紀錄；與曲目區之間可拖曳調整高度 |
| 動作列 | 取消目前作業、本工作完成後停止、預覽並加入佇列、預覽並開始 |

綠色（主色）按鈕永遠代表「下一步」：還沒有專輯資料時是「搜尋專輯資訊」，選好版本後換成「預覽並開始」。

#### 工作模式

- **CD 擷取**：讀取 CD 並輸出音檔，可搭配雙次讀取與報告。
- **CD 健康檢測**：不需專輯資料、不輸出音檔、不退片，只檢查光碟可讀性並保留報告；設定與擷取分開保存（按「健康檢測項目…」）。
- **本機標籤編輯**：修改既有音檔的標籤與檔名。只載入或取消預覽不會改動檔案。
- **本機音檔轉換**：另存成新格式，保留原檔。

#### 資料來源

| 來源 | 查詢方式 | 說明 |
|---|---|---|
| CD-Text | 讀取光碟 | 不需網路；部分 CD 才有，中文曲名常缺漏（以 Track NN 補位，不會少曲） |
| MusicBrainz | Disc ID／關鍵字 | 資料最完整；查詢有逾時、可取消 |
| GnuDB | CDDB Disc ID／關鍵字 | 傳統光碟資料庫 |
| iTunes | 關鍵字 | 補充資訊與高解析封面 |
| Discogs 曲風 | 條碼／目錄號／名稱 | 只補曲風；需要個人 token（見「曲風」） |
| 舊 FreeDB（HTTP） | CDDB | 未加密連線，預設關閉 |

- 「工具 › 查詢服務設定…」可填寫聯絡信箱，作為 MusicBrainz／GnuDB 的查詢識別（選填）。
- 同一張光碟 15 分鐘內重查會使用快取；有來源逾時時不快取，下次會重新查詢。CD-Text 每次都重新讀取。
- 本機音檔的「音長估算」需要同一張 CD 的完整曲目與原始順序，結果仍需人工核對。

#### 版本選擇與「我的編輯版本」

- 版本清單依「軌數差」與總音長差排序，並顯示比對依據、年份、國家、廠牌、目錄號。
- 「封面」欄顯示該版本有沒有附帶專輯封面：**✓ 有**（資料來源附帶，選定後直接套用）、**△ 可能**（選定後再補查，例如改用同專輯其他版本或 GnuDB 補查，不一定找得到）、**— 無**。選取一列時，下方會說明封面的來源。
- 編輯到一半改按「搜尋專輯資訊」或「重新選版本…」時，目前的編輯內容連同封面設定會自動保存為 **我的編輯版本**，排在清單最上方，可隨時換回（最多 5 份，依光碟區分）。
- 取消版本選擇會保留目前的資料。
- 在「編輯資訊」視窗中，按 **套用至所有曲目的演出者**，可把專輯演出者一次填入每一首的個別演出者（例如合輯改回單一演出者），套用後可按「復原」，按「儲存變更」才會生效。
- **沿用上一張**：多碟專輯可套用上一張的專輯名稱、演出者、曲風、封面，並自動把碟號加一。

#### 封面

- 資料來源找到封面時會直接套用，「封面處理」自動設為「替換正面」；想保留音檔原圖請改回「保留原圖」。
- 「封面」選單：選擇圖片…、補查 iTunes 封面…、比較／採用／匯出封面…（對照音檔內嵌圖片與新封面）。
- 點擊左側封面圖也可以直接選擇圖片。封面支援 JPEG／PNG，上限 20 MiB、3,000 萬像素。

#### 曲風

- 曲風欄位是可輸入的下拉選單，包含成功寫入過的 **曲風歷史**。
- 來源回傳 Unknown、N/A 或空白時會提示：選擇歷史曲風、自行輸入、留空或取消套用。
- **Discogs 曲風**（需要免費的 Discogs 帳號）：
  1. 「工具 › Discogs 設定…」→ 依視窗指示到 Discogs「設定 › 開發者」按「Generate new token」，複製 token 貼上，按「測試連線」後「儲存」。
  2. 在查詢來源勾選「Discogs 曲風」。
  3. 之後每次選定版本，會依條碼 → 目錄號 → 演出者＋專輯名稱到 Discogs 搜尋同一張專輯，吻合度 72% 以上才採用。來源沒有曲風時自動填入（可在設定中關閉）；已有曲風則把 Discogs 結果放進下拉選單。
  4. 也可隨時用「工具 › 從 Discogs 查詢曲風…」（Ctrl+G）列出吻合版本（含年份、國家、格式、目錄號）並手動挑選。
  - 寫入方式：風格優先（`Shoegaze`，預設）、只用大類（`Rock`）、大類＋風格（`Rock; Shoegaze`）。
  - 每秒最多 1 次、每張專輯最多 3 次請求。token 以 Windows DPAPI 加密保存，不會出現在日誌、報告或網址；換電腦或換 Windows 帳號需重新輸入。

#### 輸出格式與編碼

| 格式 | 副檔名 | 類型 | 可調整（輸出設定 › 進階編碼…） |
|---|---|---|---|
| m4a | .m4a | ALAC 無損 | 取樣率、聲道、位元深度 |
| flac | .flac | FLAC 無損 | 壓縮等級 0–12（不影響音質）、取樣率、聲道、位元深度 |
| mp3 | .mp3 | LAME 有損 | CBR 32–320 kbps 或 VBR 品質 0–9 |
| aac | .m4a | AAC 有損 | 32–512 kbps |
| wav | .wav | PCM 未壓縮 | 16／24／32 bit |

#### 檔名格式

用 `{代號}` 組合檔名，副檔名自動加上；數字欄位可補零，例如 `{track:02d}`。

| 代號 | 內容 | 代號 | 內容 |
|---|---|---|---|
| `{track}` | 曲號 | `{album}` | 專輯名稱 |
| `{title}` | 曲名 | `{disc}` | 碟號 |
| `{artist}` | 歌曲演出者 | `{year}` | 年份（前四碼） |
| `{albumartist}` | 專輯演出者 | `{date}` | 完整日期 |
| `{genre}` | 曲風 | `{total_tracks}`／`{total_discs}` | 總曲數／總碟數 |

範例：`{track:02d} - {artist} - {title}` → `03 - 演出者 - 曲名.flac`。CD 擷取會建立「格式／演出者／專輯（多碟加 CD 編號）」資料夾。檔名衝突可選「略過衝突」或「自動加流水號」。

#### CD 擷取的可靠度選項（工具 › CD 檢測／校驗設定…）

| 選項 | 預設 | 說明 |
|---|---|---|
| 雙次讀取 | 關 | 每軌讀兩次比對，不一致時列為失敗、不輸出音檔；需約兩倍時間 |
| 無損編碼比對 | 關 | 確認 ALAC／FLAC／WAV 輸出的 PCM 與擷取來源一致 |
| 報告 | 關 | 每次工作保存 JSON／TXT 報告 |
| 讀取偏移 | 0 | -2940～2940 取樣；首尾缺少音訊時補靜音、不超讀，未提供自動校準。查詢方式：在 [AccurateRip 光碟機偏移清單](http://www.accuraterip.com/driveoffsets.htm) 搜尋你的光碟機型號，填入「Correction Offset」（設定精靈會顯示偵測到的型號） |
| 讀取倍速 | 自動 | 4～48 倍；實際速度由光碟機決定 |

雙次讀取一致只代表讀取可重現，不等於通過 AccurateRip 等線上資料庫驗證。

#### 工作佇列

- 「預覽並加入佇列」會保存當下的專輯資訊、命名與編碼設定快照，可連續處理多張專輯後再「執行佇列」。
- 支援取消、本工作完成後停止、重試失敗項目，以及匯出結果 JSON（可選擇遮蔽個人路徑）。
- 佇列只保存在本次開啟的程式中。

#### 檔名紀錄與還原

本機寫入成功後保留 JSON 檔名紀錄（不保留整個音檔）。「檔案 › 從 JSON 紀錄／舊備份還原…」只能還原 **檔名**，不能還原舊標籤或舊封面。

#### 外觀與版面

- **檢視 › 外觀**：跟隨 Windows（預設）／淺色／深色，標題列也會跟著變色。
- **檢視 › 介面大小**：90%／100%／115%／130%，不影響 Windows 其他程式；視窗與版面會自動重新配置。
- 曲目區與下方設定區之間、專輯卡片與曲目表之間都可拖曳調整；「檢視 › 重設設定區高度」可還原。

#### 快捷鍵

| 按鍵 | 動作 |
|---|---|
| F5 | 搜尋專輯資訊 |
| Ctrl+O | 載入音檔 |
| Ctrl+G | 從 Discogs 查詢曲風 |
| Space | 切換選取曲目的「處理／略過」 |
| Enter／雙擊 | 編輯資訊 |

#### 資料存放位置

程式的設定與紀錄都存放在 `%LOCALAPPDATA%\CDRipperPro2`，不在程式資料夾內：

| 檔案／資料夾 | 內容 |
|---|---|
| `settings.json` | 介面、輸出、資料來源等偏好；Discogs token 以 DPAPI 加密 |
| `genre-history.json` | 曲風歷史（只有曲風名稱） |
| `backups\` | 本機寫入的 JSON 檔名紀錄 |
| `reports\cd\` | CD 擷取／健康檢測報告 |

可用環境變數 `CDRIPPERPRO_DATA_DIR` 指定其他位置。不同版本的執行檔共用同一份資料。

#### 疑難排解

| 狀況 | 處理方式 |
|---|---|
| 找不到光碟機 | 按「重新整理」；確認光碟已放入且 Windows 已辨識完成 |
| 搜尋一直沒有結果 | 查看「作業紀錄」分頁；服務無回應時約 24 秒逾時後會繼續查下一個來源，也可按「取消目前作業」 |
| 曲目數比實際少 | 請選「軌數差」為 0 的版本；CD-Text 缺漏的曲名會以 Track NN 補位 |
| CD-Text 的中文曲名是空白 | 該 CD 的 CD-Text 只存了英文；請改用其他來源或手動編輯 |
| Discogs 回應 401 | token 無效或已撤銷，請到「工具 › Discogs 設定…」重新輸入 |
| 文字太小或太大 | 「檢視 › 介面大小」 |

### 使用元件

**程式與函式庫**

| 元件 | 版本 | 用途 | 授權 |
|---|---|---|---|
| Python／Tkinter（ttk） | 3.13 | 程式語言與圖形介面 | PSF |
| [Mutagen](https://github.com/quodlibet/mutagen) | 1.47.0 | 讀寫 ID3、MP4、FLAC、Vorbis 等標籤與內嵌封面 | GPL-2.0+ |
| [Pillow](https://python-pillow.org/) | 13.0.0 | 封面讀取、驗證與縮圖 | HPND |
| [Requests](https://requests.readthedocs.io/) | 2.34.2 | HTTPS 查詢（含逾時、取消、重試） | Apache-2.0 |
| [musicbrainzngs](https://python-musicbrainzngs.readthedocs.io/) | 0.7.1 | 解析 MusicBrainz XML 回應 | BSD-2-Clause |
| [PyInstaller](https://pyinstaller.org/) | 6.20.0 | 打包成 Windows 執行檔（僅建置時） | GPL-2.0（含 bootloader 例外） |

**外部工具（`tools/`）**

| 元件 | 版本 | 用途 | 授權 |
|---|---|---|---|
| [fre:ac](https://www.freac.org/)（freaccmd、BoCA、CDRip、SndFile） | 1.1.7 | 從 CD 擷取音訊 | GPL-2.0 等 |
| [FFmpeg](https://ffmpeg.org/) | 8.0.1 | 音訊編碼、PCM 校驗與音長檢查 | LGPL／GPL（依組建） |
| [libdiscid](https://github.com/metabrainz/libdiscid) | — | 讀取 TOC、計算 MusicBrainz／CDDB Disc ID | LGPL-2.1+ |

CD-Text 透過 Windows `IOCTL_CDROM_READ_TOC_EX` 直接讀取；Discogs token 加密使用 Windows DPAPI。

**線上服務**

| 服務 | 用途 |
|---|---|
| [MusicBrainz](https://musicbrainz.org/) | 依 Disc ID 或關鍵字查詢專輯 |
| [Cover Art Archive](https://coverartarchive.org/) | MusicBrainz 版本封面 |
| [GnuDB](https://gnudb.org/) | CDDB 光碟資料庫、封面補查 |
| [iTunes Search API](https://performance-partners.apple.com/search-api) | 專輯資訊與封面 |
| [Discogs API](https://www.discogs.com/developers) | 曲風與細分風格（需個人 token） |

各 Python 套件的授權全文收錄於 [licenses/](licenses/)。

### 從原始碼執行與打包

1. **建立獨立環境並安裝套件**（Windows x64、Python 3.13，含 Tkinter）。版本固定在 `build_config/requirements*.txt`，使用獨立環境可避免影響其他專案，也能確保打包進執行檔的是已修補的版本：

   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -r build_config/requirements.txt
   ```

   以下指令請改用 `.venv\Scripts\python` 執行。

2. **準備 `tools/` 資料夾**：第三方執行檔體積大（約 176 MB）且各有授權，沒有放進版本庫。請下載 [fre:ac 1.1.7](https://github.com/enzo1982/freac/releases/tag/v1.1.7)（Windows x64）、[FFmpeg 8.0.1](https://ffmpeg.org/download.html) 的 `ffmpeg.exe`、[libdiscid](https://github.com/metabrainz/libdiscid/releases) 的 `discid.dll`，依 [build_config/tool-manifest.json](build_config/tool-manifest.json) 列出的路徑放進專案根目錄的 `tools\`。打包腳本會逐檔核對 SHA-256，不一致時停止並提示。

3. **執行**：

   ```powershell
   python main.py
   ```

4. **打包**（另需 `python -m pip install -r build_config/requirements-build.txt`）：

   ```powershell
   python build_release.py --mode onedir
   python build_release.py --mode onefile
   ```

   輸出在 `dist/phase2-onedir/`（資料夾版）與 `dist/phase2-onefile/`（單檔版，即 Releases 發布的版本）。打包後可用 `CDRipperPro.exe --self-test <報告.json>` 做自我測試。

測試程式與開發文件不包含在公開版本庫中。

### 專案結構

```text
CDRipperPro/
├─ main.py                 程式進入點（含 --self-test、--health-probe）
├─ build_release.py        打包入口（實作在 scripts/）
├─ src/
│  ├─ ui.py                主視窗、流程控制與對話框
│  ├─ workspace.py         主畫面版面配置
│  ├─ theme.py             深淺色主題、字型與介面大小
│  ├─ wizard.py            首次使用設定精靈
│  ├─ dialogs.py           編碼、校驗、健康檢測、曲風、封面比較等對話框
│  ├─ metadata.py          CD-Text、MusicBrainz、GnuDB、iTunes 查詢
│  ├─ discogs.py           Discogs 曲風查詢（視窗在 discogs_dialogs.py）
│  ├─ secret_store.py      以 Windows DPAPI 加密保存 token
│  ├─ networking.py        HTTP 逾時、取消與有限重試
│  ├─ engine.py            擷取、轉檔、標籤寫入與工作規劃
│  ├─ fileops.py           安全提交、JSON 紀錄與還原
│  ├─ verification.py      雙次讀取、報告與 TOC 驗證
│  ├─ health.py            CD 健康檢測
│  ├─ cd_offset.py         讀取偏移與倍速設定
│  ├─ cd_hardware.py       MMC 光碟機能力查詢
│  ├─ encoding.py          輸出格式與編碼參數
│  ├─ artwork.py           內嵌封面讀寫
│  ├─ genres.py            曲風清理與歷史
│  ├─ jobs.py              工作結果彙整與匯出
│  ├─ release_checks.py    打包後自我測試
│  └─ config.py／utils.py  常數、設定讀寫與工具函式
├─ build_config/           PyInstaller spec、執行檔版本資訊、相依套件、工具清單
├─ scripts/                打包與工具整理腳本
├─ assets/                 README 截圖
└─ licenses/               第三方 Python 套件授權
```

### 隱私與網路連線

- 程式 **沒有** 任何使用統計或遙測。
- 只有在你按下搜尋、選定版本或取得封面時，才會連線到你勾選的服務；送出的內容只有查詢所需的 Disc ID、TOC、演出者、專輯名稱、條碼或目錄號。
- 封面只接受 JPEG／PNG，下載時優先使用 HTTPS；全程驗證 HTTPS 憑證。
- 「查詢服務設定」中的聯絡信箱（選填）只送給 MusicBrainz 與 GnuDB；iTunes、Discogs、封面圖片主機與舊 FreeDB（HTTP）伺服器都不會收到。
- Discogs token 以 Windows DPAPI 加密保存在本機，只放在 HTTPS 驗證標頭中。
- 匯出工作結果時可選擇遮蔽個人檔案路徑。

### 免責聲明與法律聲明

**一般免責**

- 本軟體依「現狀」（AS IS）提供，不附帶任何明示或默示之擔保，包括但不限於適售性、特定目的適用性及不侵權之擔保。
- 在適用法律允許的最大範圍內，作者及貢獻者對於因使用或無法使用本軟體所生之任何直接、間接、附帶、特殊或衍生性損害，均不負賠償責任，包括但不限於資料遺失、檔案或標籤損毀、輸出結果錯誤、硬體損壞或營業中斷。
- 寫入標籤、改名或轉檔前，請自行備份重要檔案。本軟體的「JSON 檔名紀錄」只能還原檔名，不能還原標籤、封面或已刪除的檔案。
- 雙次讀取、無損編碼比對與 CD 健康檢測的結果僅供參考，不代表光碟或光碟機無損，也不等同 AccurateRip、CTDB 等線上資料庫驗證。

**著作權與合法使用**

- 本軟體僅供處理你合法擁有或已取得授權的音樂。擷取、重製或轉換受著作權保護的作品前，請自行確認並遵守所在地法律（例如中華民國《著作權法》關於合理使用之規定）。
- 不得使用本軟體重製、散布、販售或公開傳輸未經授權的音樂、封面或其他受保護內容。使用者應自行承擔其使用行為所生之法律責任。
- 本軟體不包含、也不提供規避防拷或數位權利管理（DRM）機制的功能。

**第三方資料與服務**

- 專輯資訊、曲風與封面來自 MusicBrainz、Cover Art Archive、GnuDB、iTunes、Discogs 等第三方服務，內容由各服務及其社群提供；作者不保證其正確性、完整性或持續可用性。封面等圖片之著作權屬於各權利人。
- 使用上述服務時，請遵守各服務的使用條款與查詢頻率限制（例如 Discogs API 使用條款），並妥善保管個人 token。
- 本專案與上述服務、fre:ac、FFmpeg、Apple、Discogs、MetaBrainz Foundation 等均無隸屬、合作、贊助或背書關係。文中提及之產品名稱、服務名稱與商標均屬其各自所有人。

**第三方元件**

- 隨附或於建置時使用的第三方元件（fre:ac、FFmpeg、libdiscid、Mutagen、PyInstaller 等）各依其授權條款提供，其中部分為 GPL／LGPL。散布打包後的執行檔時，散布者應自行遵守這些授權的義務（包括提供授權全文及對應原始碼的取得方式等）。

本聲明不構成法律意見；如有法律疑問，請諮詢專業人士。

### 授權

本專案原始碼以 [Apache License 2.0](LICENSE) 授權。授權條款以 `LICENSE` 檔案之英文原文為準。

作者：**tim_good_music**

---

## English

**A Windows CD ripper and music-tagging workstation.** Start from an audio CD or local files, look up album metadata, genres and cover art from multiple databases, review and edit everything, then rip/convert to lossless or lossy formats with complete tags. *The application UI is in Traditional Chinese.*

- [Features](#features)
- [Download and installation](#download-and-installation)
- [Quick start](#quick-start)
- [User guide](#user-guide)
- [Components](#components)
- [Running and building from source](#running-and-building-from-source)
- [Project layout](#project-layout)
- [Privacy and network access](#privacy-and-network-access)
- [Disclaimer and legal notices](#disclaimer-and-legal-notices)
- [License](#license)

### Features

| Area | What it does |
|---|---|
| **Four modes** | CD rip, CD health check, local tag editing, local audio conversion |
| **Metadata sources** | CD-Text (on disc), MusicBrainz (Disc ID / keywords), GnuDB, iTunes, Discogs genres — each can be toggled |
| **Review and edit** | All candidate releases side by side (track-count difference, country, label, catalog number); per-track editing; your in-progress edits are saved as "My edited version" before switching sources and can be restored |
| **Cover art** | Fetched and applied automatically from Cover Art Archive / iTunes / GnuDB; compare with embedded art, replace manually or export |
| **Genres** | Editable genre-history menu; prompts when a source says "Unknown"; fills in Discogs styles (e.g. Shoegaze) |
| **Output** | ALAC / FLAC / MP3 / AAC / WAV with adjustable compression, bitrate, sample rate, channels and bit depth; custom file-name templates |
| **Rip reliability** | Optional double read, read offset, read speed, lossless output PCM comparison and JSON / TXT reports |
| **Batch work** | Job queue, stop after current job, retry failed items, export results (with path redaction) |
| **Safety** | Local writes are committed only after verification; a JSON name log lets you restore file names; cancelled jobs leave no partial files |
| **Interface** | Light / dark / follow Windows, 90–130 % UI scale, first-run setup wizard, resizable panes |

### Download and installation

1. Download `CDRipperPro-<version>-win64.exe` from the latest [Release](../../releases).
2. It is a single portable executable — run it from any folder, no installation needed. fre:ac, FFmpeg and libdiscid are bundled. It unpacks to a temporary folder on each start, which takes a few seconds.
3. Requirements: Windows 10 / 11 (64-bit); an optical drive (USB is fine) for CD ripping.
4. The executable is not code-signed, so Windows SmartScreen may warn on first run. After confirming the file came from this project's Releases, choose *More info › Run anyway*. Each release lists the file's SHA-256 so you can check it with `Get-FileHash`.

> On first launch a **setup wizard** guides you through appearance, output folder, format, file names and metadata sources in about a minute. The **Discogs token** and **read offset** steps are optional and include how-to instructions; just click *Next* to skip them. Run the wizard again any time from *Tools › Setup wizard…*.

### Quick start

**Rip a CD**

1. Insert an audio CD and choose the **drive** at the top.
2. Click **Search album info** (F5). The selected sources are queried in turn.
3. In the version list, pick the best match (first check that the track-count difference is 0, then year, country and catalog number).
4. Check the album card (left) and track list (right); click **Edit info…** (or press Enter / double-click a track) to make changes.
5. Confirm the output folder, format and file-name template under *Output settings*.
6. Click **Preview and rip CD**, review the preview, then start. Results appear in the *Job queue* tab.

**Edit tags of local music**

1. Click **Load files…** (Ctrl+O) or **Add folder…**; the mode switches to *Local tag editing*.
2. Edit directly, or click **Search album info** to apply a database release (a track-mapping dialog lets you confirm each file).
3. Click **Preview and write tags**. Files are renamed by the template by default; untick "Rename after local write" to keep names.

**Convert local audio**: switch to *Local audio conversion*, load files, choose format and folder, then click **Preview and convert**. Source files are never modified.

### User guide

*Menu and button names in this guide are English translations of the Traditional Chinese interface.*

#### Interface overview

| Area | Contents |
|---|---|
| Header | Mode switcher; step indicator "Choose source › Search and review › Set output and start" |
| Source bar | Drive, check disc, load files / folder, custom iTunes search, search album info; metadata source checkboxes below |
| Album card (left) | Cover (click to change), album, artist, year, genre, disc number and source; edit info, cover menu, choose another version, reuse previous disc |
| Track list (right) | Process toggle, number, title, artist, length, output file name, status; filter, select all / skip all |
| Bottom tabs | Output settings, job queue, activity log; drag the divider to resize |
| Action bar | Cancel, stop after current job, preview and add to queue, preview and start |

The green (primary) button is always the next step: *Search album info* before you have metadata, *Preview and start* once a version is chosen.

#### Modes

- **CD rip**: reads the CD and writes audio files, optionally with double read and reports.
- **CD health check**: no metadata, no audio output, no eject — only checks readability and keeps a report; its settings are stored separately (*Health check items…*).
- **Local tag editing**: edits tags and names of existing files. Loading or cancelling a preview never changes files.
- **Local audio conversion**: saves new files in another format and keeps the originals.

#### Metadata sources

| Source | Lookup | Notes |
|---|---|---|
| CD-Text | Read from disc | Offline; only some CDs have it, and non-Latin titles are often missing (filled as "Track NN", no tracks are dropped) |
| MusicBrainz | Disc ID / keywords | Most complete; lookups time out and can be cancelled |
| GnuDB | CDDB Disc ID / keywords | Classic CD database |
| iTunes | Keywords | Extra metadata and high-resolution covers |
| Discogs genres | Barcode / catalog no. / title | Genres only; requires a personal token (see *Genres*) |
| Legacy FreeDB (HTTP) | CDDB | Unencrypted; off by default |

- *Tools › Lookup service settings…* lets you enter a contact e-mail used to identify queries to MusicBrainz / GnuDB (optional).
- Repeated searches for the same disc within 15 minutes use a cache; results are not cached when a source times out. CD-Text is always re-read.
- Duration-based CDDB matching for local files needs the complete track list of one CD in original order and should be reviewed manually.

#### Choosing versions and "My edited version"

- Candidates are sorted by track-count and total-duration difference and show match basis, year, country, label and catalog number.
- The *Cover* column shows whether a release comes with cover art: **✓ yes** (provided by the source, applied when chosen), **△ maybe** (looked up after you choose, e.g. from another release of the same album or via GnuDB — not guaranteed) or **— none**. Selecting a row explains where the cover comes from.
- If you search again or choose another version while editing, your current edits and cover settings are saved as **My edited version** at the top of the list (up to 5, per disc) so you can switch back.
- Cancelling the version list keeps your current data.
- In the *Edit info* window, **Apply to all track artists** copies the album artist into every track's artist field in one click (e.g. turning a compilation back into a single-artist album). Use *Undo* to revert; nothing changes until you click *Save changes*.
- **Reuse previous disc** copies album, artist, genre and cover from the previous disc of a multi-disc set and increments the disc number.

#### Cover art

- Covers found by a source are applied directly and *Cover handling* becomes "Replace front"; switch back to "Keep original" to keep embedded art.
- *Cover* menu: choose image…, find iTunes cover…, compare / adopt / export cover… (embedded art vs. new cover).
- Click the cover on the left to choose an image. JPEG / PNG up to 20 MiB and 30 megapixels.

#### Genres

- The genre field is an editable menu that includes your **genre history** (genres written successfully before).
- When a source returns Unknown, N/A or nothing, you are asked to pick a history entry, type one, leave it empty or cancel.
- **Discogs genres** (free Discogs account required):
  1. *Tools › Discogs settings…* → follow the steps to Discogs *Settings › Developers*, click *Generate new token*, paste it, click *Test connection*, then *Save*.
  2. Tick "Discogs 曲風" (Discogs genres) in the source bar.
  3. Each time you choose a version, Discogs is searched by barcode → catalog number → artist + title; only matches of 72 % or more are used. Empty source genres are filled automatically (can be turned off); otherwise Discogs results are added to the genre menu.
  4. *Tools › Look up genre on Discogs…* (Ctrl+G) lists matching releases (year, country, format, catalog number) for manual selection at any time.
  - Write mode: style first (`Shoegaze`, default), genre only (`Rock`) or genre + style (`Rock; Shoegaze`).
  - At most one request per second and three per album. The token is encrypted with Windows DPAPI and never appears in logs, reports or URLs; re-enter it on another PC or Windows account.

#### Output formats and encoding

| Format | Extension | Type | Adjustable (Output settings › Advanced encoding…) |
|---|---|---|---|
| m4a | .m4a | ALAC lossless | Sample rate, channels, bit depth |
| flac | .flac | FLAC lossless | Compression 0–12 (no quality impact), sample rate, channels, bit depth |
| mp3 | .mp3 | LAME lossy | CBR 32–320 kbps or VBR quality 0–9 |
| aac | .m4a | AAC lossy | 32–512 kbps |
| wav | .wav | Uncompressed PCM | 16 / 24 / 32-bit |

#### File-name templates

Combine `{fields}`; the extension is added automatically and numbers can be zero-padded, e.g. `{track:02d}`.

| Field | Meaning | Field | Meaning |
|---|---|---|---|
| `{track}` | Track number | `{album}` | Album |
| `{title}` | Title | `{disc}` | Disc number |
| `{artist}` | Track artist | `{year}` | Year (first four digits) |
| `{albumartist}` | Album artist | `{date}` | Full date |
| `{genre}` | Genre | `{total_tracks}` / `{total_discs}` | Track / disc count |

Example: `{track:02d} - {artist} - {title}` → `03 - Artist - Title.flac`. CD rips are placed in *format / artist / album (plus CD number for multi-disc sets)* folders. Name conflicts can be skipped or numbered automatically.

#### CD rip reliability options (Tools › CD check / verification settings…)

| Option | Default | Description |
|---|---|---|
| Double read | Off | Reads each track twice; mismatches are marked failed and no file is written; takes about twice as long |
| Lossless comparison | Off | Confirms ALAC / FLAC / WAV output PCM matches the ripped source |
| Report | Off | Saves a JSON / TXT report for each job |
| Read offset | 0 | −2940 to 2940 samples; pads silence at disc edges without overreading; no automatic calibration. To find yours, search your drive model in the [AccurateRip drive offset list](http://www.accuraterip.com/driveoffsets.htm) and use its "Correction Offset" (the setup wizard shows the detected model) |
| Read speed | Auto | 4×–48×; the actual speed is decided by the drive |

Matching double reads only show that the read was reproducible; they are not an AccurateRip-style online verification.

#### Job queue

- *Preview and add to queue* stores a snapshot of the album data, naming and encoding settings, so you can prepare several albums and then *Run queue*.
- Supports cancel, stop after current job, retry failed items and exporting results as JSON (optionally redacting personal paths).
- The queue lives only for the current session.

#### Name log and restore

After a successful local write a JSON file-name log is kept (not the audio itself). *File › Restore from JSON log / old backup…* restores **file names only**, not previous tags or covers.

#### Appearance and layout

- **View › Appearance**: follow Windows (default) / light / dark; the title bar follows too.
- **View › UI size**: 90 / 100 / 115 / 130 %, independent of Windows scaling; the window and layout re-arrange automatically.
- Drag the dividers between the track area and the settings area, and between the album card and the track list; *View › Reset settings-area height* restores the default.

#### Keyboard shortcuts

| Key | Action |
|---|---|
| F5 | Search album info |
| Ctrl+O | Load files |
| Ctrl+G | Look up genre on Discogs |
| Space | Toggle process / skip for selected tracks |
| Enter / double-click | Edit info |

#### Where data is stored

Settings and logs are kept in `%LOCALAPPDATA%\CDRipperPro2`, not in the program folder:

| File / folder | Contents |
|---|---|
| `settings.json` | Interface, output and source preferences; the Discogs token is DPAPI-encrypted |
| `genre-history.json` | Genre history (genre names only) |
| `backups\` | JSON file-name logs of local writes |
| `reports\cd\` | CD rip / health-check reports |

Set the `CDRIPPERPRO_DATA_DIR` environment variable to use another location. All versions of the executable share the same data.

#### Troubleshooting

| Problem | What to do |
|---|---|
| Drive not listed | Click *Refresh*; make sure a disc is inserted and recognised by Windows |
| Search shows nothing for a long time | Check the *Activity log* tab; an unresponsive service times out after about 24 s and the next source is queried; you can also *Cancel* |
| Fewer tracks than expected | Choose a version with track-count difference 0; missing CD-Text titles are filled as "Track NN" |
| CD-Text titles are blank | The disc's CD-Text only contains Latin-script text; use another source or edit manually |
| Discogs returns 401 | The token is invalid or revoked; re-enter it in *Tools › Discogs settings…* |
| Text too small or large | *View › UI size* |

### Components

**Runtime and libraries**

| Component | Version | Purpose | License |
|---|---|---|---|
| Python / Tkinter (ttk) | 3.13 | Language and GUI | PSF |
| [Mutagen](https://github.com/quodlibet/mutagen) | 1.47.0 | Reading / writing ID3, MP4, FLAC, Vorbis tags and embedded art | GPL-2.0+ |
| [Pillow](https://python-pillow.org/) | 13.0.0 | Cover loading, validation and thumbnails | HPND |
| [Requests](https://requests.readthedocs.io/) | 2.34.2 | HTTPS lookups (timeouts, cancellation, retry) | Apache-2.0 |
| [musicbrainzngs](https://python-musicbrainzngs.readthedocs.io/) | 0.7.1 | Parsing MusicBrainz XML responses | BSD-2-Clause |
| [PyInstaller](https://pyinstaller.org/) | 6.20.0 | Building the Windows executables (build time only) | GPL-2.0 with bootloader exception |

**External tools (`tools/`)**

| Component | Version | Purpose | License |
|---|---|---|---|
| [fre:ac](https://www.freac.org/) (freaccmd, BoCA, CDRip, SndFile) | 1.1.7 | Audio extraction from CD | GPL-2.0 and others |
| [FFmpeg](https://ffmpeg.org/) | 8.0.1 | Encoding, PCM verification and duration checks | LGPL / GPL (depends on build) |
| [libdiscid](https://github.com/metabrainz/libdiscid) | — | Reading the TOC; MusicBrainz / CDDB Disc IDs | LGPL-2.1+ |

CD-Text is read directly via Windows `IOCTL_CDROM_READ_TOC_EX`; the Discogs token is encrypted with Windows DPAPI.

**Online services**

| Service | Used for |
|---|---|
| [MusicBrainz](https://musicbrainz.org/) | Release lookup by Disc ID or keywords |
| [Cover Art Archive](https://coverartarchive.org/) | Covers for MusicBrainz releases |
| [GnuDB](https://gnudb.org/) | CDDB database and cover lookup |
| [iTunes Search API](https://performance-partners.apple.com/search-api) | Album metadata and covers |
| [Discogs API](https://www.discogs.com/developers) | Genres and styles (personal token required) |

Full license texts of the Python packages are in [licenses/](licenses/).

### Running and building from source

1. **Create an isolated environment and install packages** (Windows x64, Python 3.13 with Tkinter). Versions are pinned in `build_config/requirements*.txt`; an isolated environment avoids affecting other projects and guarantees the patched versions are what gets bundled:

   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -r build_config/requirements.txt
   ```

   Use `.venv\Scripts\python` for the commands below.

2. **Prepare the `tools/` folder.** The third-party binaries (about 176 MB, each under its own license) are not in the repository. Download [fre:ac 1.1.7](https://github.com/enzo1982/freac/releases/tag/v1.1.7) (Windows x64), `ffmpeg.exe` from [FFmpeg 8.0.1](https://ffmpeg.org/download.html) and `discid.dll` from [libdiscid](https://github.com/metabrainz/libdiscid/releases), and place them in `tools\` in the project root as listed in [build_config/tool-manifest.json](build_config/tool-manifest.json). The build script checks every SHA-256 and stops on a mismatch.

3. **Run**:

   ```powershell
   python main.py
   ```

4. **Build** (also requires `python -m pip install -r build_config/requirements-build.txt`):

   ```powershell
   python build_release.py --mode onedir
   python build_release.py --mode onefile
   ```

   Output goes to `dist/phase2-onedir/` (folder version) and `dist/phase2-onefile/` (single file, the one published in Releases). Run `CDRipperPro.exe --self-test <report.json>` on a build to self-test it.

Test code and development documents are not included in the public repository.

### Project layout

```text
CDRipperPro/
├─ main.py                 Entry point (also --self-test, --health-probe)
├─ build_release.py        Build entry point (implementation in scripts/)
├─ src/
│  ├─ ui.py                Main window, workflow and dialogs
│  ├─ workspace.py         Main window layout
│  ├─ theme.py             Light / dark themes, fonts and UI scale
│  ├─ wizard.py            First-run setup wizard
│  ├─ dialogs.py           Encoding, verification, health, genre, cover comparison dialogs
│  ├─ metadata.py          CD-Text, MusicBrainz, GnuDB, iTunes lookups
│  ├─ discogs.py           Discogs genre lookup (dialogs in discogs_dialogs.py)
│  ├─ secret_store.py      DPAPI-encrypted token storage
│  ├─ networking.py        HTTP timeouts, cancellation and limited retry
│  ├─ engine.py            Ripping, conversion, tag writing and job planning
│  ├─ fileops.py           Safe commits, JSON logs and restore
│  ├─ verification.py      Double read, reports and TOC validation
│  ├─ health.py            CD health check
│  ├─ cd_offset.py         Read offset and speed settings
│  ├─ cd_hardware.py       MMC drive capability queries
│  ├─ encoding.py          Output formats and encoder parameters
│  ├─ artwork.py           Embedded cover art
│  ├─ genres.py            Genre cleanup and history
│  ├─ jobs.py              Job result summaries and export
│  ├─ release_checks.py    Post-build self-test
│  └─ config.py / utils.py Constants, settings and helpers
├─ build_config/           PyInstaller spec, executable version info, requirements, tool manifest
├─ scripts/                Build and tool-preparation scripts
├─ assets/                 README screenshots
└─ licenses/               Third-party Python package licenses
```

### Privacy and network access

- There is **no** telemetry or usage tracking.
- The program only connects to the services you enable, and only when you search, choose a version or fetch a cover. It sends only what the lookup needs: Disc ID, TOC, artist, album title, barcode or catalog number.
- Cover images are accepted only as JPEG / PNG and fetched over HTTPS whenever possible; HTTPS certificates are always verified.
- The optional contact e-mail is sent only to MusicBrainz and GnuDB — never to iTunes, Discogs, cover-image hosts or legacy FreeDB (HTTP) servers.
- The Discogs token is stored locally, encrypted with Windows DPAPI, and sent only in the HTTPS authorization header.
- Exported job results can redact personal file paths.

### Disclaimer and legal notices

**General disclaimer**

- This software is provided "AS IS", without warranties or conditions of any kind, express or implied, including but not limited to merchantability, fitness for a particular purpose and non-infringement.
- To the maximum extent permitted by applicable law, the authors and contributors shall not be liable for any direct, indirect, incidental, special or consequential damages arising from the use of or inability to use this software, including but not limited to data loss, corrupted files or tags, incorrect output, hardware damage or business interruption.
- Back up important files before writing tags, renaming or converting. The JSON name log can restore file names only — not tags, covers or deleted files.
- Results of double reads, lossless comparison and CD health checks are for reference only. They do not prove that a disc or drive is free of defects and are not equivalent to online verification such as AccurateRip or CTDB.

**Copyright and lawful use**

- Use this software only with music you lawfully own or are authorised to use. Before ripping, copying or converting copyrighted works, check and comply with the laws of your jurisdiction (for example, the fair-use provisions of the Copyright Act of the Republic of China (Taiwan)).
- Do not use this software to copy, distribute, sell or publicly transmit unauthorised music, cover art or other protected content. Users are solely responsible for the legal consequences of their use.
- This software does not include or provide any means of circumventing copy protection or digital rights management (DRM).

**Third-party data and services**

- Album metadata, genres and covers come from third-party services such as MusicBrainz, Cover Art Archive, GnuDB, iTunes and Discogs, and are provided by those services and their communities. The authors make no guarantee of their accuracy, completeness or continued availability. Copyright in cover images belongs to their respective owners.
- When using these services, follow their terms of use and rate limits (for example, the Discogs API Terms of Use) and keep your personal token safe.
- This project is not affiliated with, sponsored or endorsed by any of the services above, fre:ac, FFmpeg, Apple, Discogs or the MetaBrainz Foundation. All product names, service names and trademarks are the property of their respective owners.

**Third-party components**

- Third-party components bundled with or used to build this software (fre:ac, FFmpeg, libdiscid, Mutagen, PyInstaller, etc.) are provided under their own licenses, some of which are GPL / LGPL. Anyone distributing the packaged executables is responsible for meeting those license obligations (including providing the license texts and access to the corresponding source code).

This notice is not legal advice; consult a qualified professional if you have legal questions.

### License

The source code of this project is licensed under the [Apache License 2.0](LICENSE). The English text in the `LICENSE` file is the authoritative version of the license terms.

Author: **tim_good_music**
