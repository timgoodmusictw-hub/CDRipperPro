"""經驗證的音訊輸出設定；ALAC 與 AAC 使用相同容器、不同編碼器。"""
PROFILES = {'m4a': ('ALAC／M4A（無損）', 'm4a', 'alac'),
            'aac': ('AAC／M4A（有損）', 'm4a', 'aac'),
            'flac': ('FLAC（無損）', 'flac', 'flac'),
            'mp3': ('MP3（有損）', 'mp3', 'libmp3lame'),
            'wav': ('WAV／PCM（未壓縮）', 'wav', 'pcm_s16le')}
DEFAULT_ENCODING = dict(flac_level=5, mp3_mode='cbr', mp3_bitrate=320, mp3_quality=2,
                        aac_bitrate=256, sample_rate=0, channels=0, bit_depth=0)
RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000, 88200, 96000, 176400, 192000)


def validate_encoding(profile, options=None):
    if profile not in PROFILES: raise ValueError('不支援的輸出編碼')
    value = dict(DEFAULT_ENCODING)
    if options is not None and not isinstance(options, dict): raise ValueError('編碼設定必須是欄位集合')
    if options:
        if not isinstance(options, dict) or set(options) - set(value): raise ValueError('不支援的編碼設定欄位')
        value.update(options)
    for key in value:
        if key != 'mp3_mode' and (isinstance(value[key], bool) or not isinstance(value[key], int)):
            raise ValueError('編碼數值必須是整數')
    if not 0 <= value['flac_level'] <= 12: raise ValueError('FLAC 壓縮等級須為 0–12')
    if value['mp3_mode'] not in ('cbr', 'vbr'): raise ValueError('MP3 模式須為 CBR 或 VBR')
    if value['mp3_bitrate'] not in (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320):
        raise ValueError('不支援的 MP3 CBR 位元率')
    if not 0 <= value['mp3_quality'] <= 9: raise ValueError('MP3 VBR 品質須為 0–9（0 最高）')
    if not 32 <= value['aac_bitrate'] <= 512: raise ValueError('AAC 位元率須為 32–512 kbps')
    rate = value['sample_rate']
    if rate not in (0,) + RATES: raise ValueError('不支援的取樣率')
    if profile == 'mp3' and rate > 48000: raise ValueError('MP3 取樣率不可超過 48 kHz')
    if profile == 'aac' and rate > 96000: raise ValueError('AAC 取樣率不可超過 96 kHz')
    if value['channels'] not in (0, 1, 2): raise ValueError('聲道請選保留來源、單聲道或立體聲')
    if value['bit_depth'] not in (0, 16, 24, 32): raise ValueError('PCM 深度須為保留來源、16、24 或 32 bit')
    if profile in ('flac', 'm4a') and value['bit_depth'] == 32:
        raise ValueError('目前 FLAC／ALAC 僅提供 16 或 24 bit 輸出')
    return value


def encoder_arguments(profile, options=None, source=None):
    value = validate_encoding(profile, options)
    source = source or {}
    rate = value['sample_rate'] or source.get('sample_rate', 0)
    channels = value['channels'] or source.get('channels', 0)
    if profile == 'mp3' and ((rate and rate > 48000) or (channels and channels > 2)):
        raise ValueError('來源規格超過 MP3 能力，請明確選擇不超過 48 kHz 及最多雙聲道')
    if profile == 'aac' and rate and rate > 96000:
        raise ValueError('來源取樣率超過 AAC 能力，請明確選擇不超過 96 kHz')
    depth = value['bit_depth'] or source.get('bits_per_sample', 0) or 16
    if profile in ('flac', 'm4a') and depth > 24:
        if value['bit_depth'] == 0: raise ValueError('來源超過 24 bit，請明確選擇 FLAC／ALAC 的輸出深度')
    codec = PROFILES[profile][2]
    if profile == 'wav':
        if depth not in (8, 16, 24, 32): raise ValueError('來源 PCM 深度不支援，請明確選擇輸出深度')
        codec = {8: 'pcm_u8', 16: 'pcm_s16le', 24: 'pcm_s24le', 32: 'pcm_s32le'}[depth]
    args = ['-c:a', codec]
    if profile == 'flac': args += ['-compression_level', str(value['flac_level'])]
    if profile in ('flac', 'm4a'):
        depth = 16 if depth <= 16 else 24
        args += ['-sample_fmt', ('s32' if depth == 24 else 's16') + ('p' if profile == 'm4a' else ''),
                 '-bits_per_raw_sample', str(depth)]
    if profile == 'mp3':
        args += (['-b:a', f"{value['mp3_bitrate']}k"] if value['mp3_mode'] == 'cbr' else ['-q:a', str(value['mp3_quality'])])
        args += ['-id3v2_version', '3']
    if profile == 'aac': args += ['-b:a', f"{value['aac_bitrate']}k"]
    if value['sample_rate']: args += ['-ar', str(value['sample_rate'])]
    if value['channels']: args += ['-ac', str(value['channels'])]
    return args


def encoding_summary(profile, options=None):
    value = validate_encoding(profile, options)
    detail = {'flac': f"壓縮 {value['flac_level']}（不影響音質）", 'wav': f"{value['bit_depth'] or '來源'} bit PCM",
              'm4a': 'Apple Lossless', 'aac': f"{value['aac_bitrate']} kbps",
              'mp3': f"CBR {value['mp3_bitrate']} kbps" if value['mp3_mode'] == 'cbr' else f"VBR 品質 {value['mp3_quality']}"}[profile]
    return f"{PROFILES[profile][0]}｜{detail}｜取樣率 {value['sample_rate'] or '保留'}｜聲道 {value['channels'] or '保留'}"
