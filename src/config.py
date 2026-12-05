import os

# --- 設定區 ---
DEFAULT_OUTPUT_DIR = os.path.join(os.path.expanduser("~"), "Music", "Ripped")
DEFAULT_FILENAME_TEMPLATE = '{track:02d}. {title}'

# 工具檔名
FFMPEG_EXE = "ffmpeg.exe"
FREAC_EXE = "freaccmd.exe"
DISCID_DLL = "discid.dll"

# 格式參數
FORMAT_SETTINGS = {
    "aac": {"codec": "aac", "extra_args": ["-b:a", "256k"]},
    "m4a": {"codec": "alac", "extra_args": ["-ar", "44100"]},
    "flac": {"codec": "flac", "extra_args": ["-compression_level", "5", "-ar", "44100"]},
    "mp3": {"codec": "libmp3lame", "extra_args": ["-b:a", "320k", "-id3v2_version", "3"]},
    "wav": {"codec": "pcm_s16le", "extra_args": ["-ar", "44100"]}
}

# User Agent
UA_APP = "CDRipperPro"
UA_VER = "2.3.4-genre-history"
UA_CONTACT = os.environ.get('CDRIPPERPRO_CONTACT', '')
