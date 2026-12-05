"""嵌入圖片讀取與跨容器複製；M4A 沒有正背面類型標記。"""
import copy
from pathlib import Path
from mutagen import File
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC
from mutagen import id3
from mutagen.mp4 import MP4, MP4Cover


def embedded_pictures(path):
    audio = File(path)
    if isinstance(audio, FLAC):
        return [dict(type=p.type, mime=p.mime, desc=p.desc, data=p.data) for p in audio.pictures]
    if isinstance(audio, MP4):
        return [dict(type=3 if i == 0 else 0, mime='image/png' if p.imageformat == MP4Cover.FORMAT_PNG else 'image/jpeg',
                     desc='', data=bytes(p)) for i, p in enumerate(audio.get('covr', []))]
    return [dict(type=p.type, mime=p.mime, desc=p.desc, data=p.data) for p in (audio.tags.getall('APIC') if audio.tags else [])]


def copy_tags_and_pictures(source, target):
    original, output = File(source), File(target)
    same_tags = ((isinstance(original, FLAC) and isinstance(output, FLAC))
                 or (isinstance(original, MP4) and isinstance(output, MP4))
                 or (Path(source).suffix.lower() in ('.mp3', '.wav') and Path(target).suffix.lower() in ('.mp3', '.wav')))
    if same_tags and original.tags is not None:
        if output.tags is None: output.add_tags()
        if isinstance(output, FLAC):
            output.tags.clear()
            output.tags.update(copy.deepcopy(original.tags))
        else: output.tags = copy.deepcopy(original.tags)
    if output.tags is None: output.add_tags()
    if not same_tags:
        fields = [('title', 'TIT2', '\xa9nam'), ('artist', 'TPE1', '\xa9ART'), ('albumartist', 'TPE2', 'aART'),
                  ('album', 'TALB', '\xa9alb'), ('date', 'TDRC', '\xa9day'), ('genre', 'TCON', '\xa9gen'),
                  ('composer', 'TCOM', '\xa9wrt'), ('comment', 'COMM', '\xa9cmt'),
                  ('tracknumber', 'TRCK', 'trkn'), ('discnumber', 'TPOS', 'disk')]
        for key, frame, atom in fields:
            pair = key in ('tracknumber', 'discnumber')
            if isinstance(original, FLAC):
                values = list(original.get(key, []))
                if pair and values:
                    total_key = 'tracktotal' if key == 'tracknumber' else 'disctotal'
                    total = original.get(total_key, original.get('totaltracks' if key == 'tracknumber' else 'totaldiscs', ['']))[0]
                    if total and '/' not in values[0]: values[0] += '/' + total
            elif isinstance(original, MP4):
                values = list(original.get(atom, []))
                if pair: values = [f'{n}/{total}' if total else str(n) for n, total in values]
            else:
                values = [str(v) for f in (original.tags.getall(frame) if original.tags else []) for v in f.text]
            if not values: continue
            if isinstance(output, FLAC):
                if pair:
                    num, _, total = str(values[0]).partition('/')
                    output[key] = num
                    if total: output['tracktotal' if key == 'tracknumber' else 'disctotal'] = total
                else: output[key] = [str(v) for v in values]
            elif isinstance(output, MP4):
                if pair:
                    num, _, total = str(values[0]).partition('/')
                    output[atom] = [(int(num), int(total or 0))]
                else: output[atom] = [str(v) for v in values]
            else:
                output.tags.delall(frame)
                output.tags.add(getattr(id3, frame)(encoding=3, text=[str(v) for v in values]))
    pictures = embedded_pictures(source)
    if isinstance(output, FLAC):
        output.clear_pictures()
        for item in pictures:
            picture = Picture()
            picture.type, picture.mime, picture.desc, picture.data = item['type'], item['mime'], item['desc'], item['data']
            output.add_picture(picture)
    elif isinstance(output, MP4):
        output.pop('----:com.apple.iTunes:iTunSMPB', None)
        covers = []
        for item in pictures:
            data = item['data']
            if not (data.startswith(b'\x89PNG\r\n\x1a\n') or data.startswith(b'\xff\xd8')):
                raise ValueError('M4A 封面只能使用 JPEG／PNG；來源圖片不相容，未刪除來源檔')
            covers.append(MP4Cover(data, imageformat=MP4Cover.FORMAT_PNG if data.startswith(b'\x89PNG') else MP4Cover.FORMAT_JPEG))
        if covers: output['covr'] = covers
        else: output.pop('covr', None)
    else:
        output.tags.delall('APIC')
        descriptions = set()
        for i, item in enumerate(pictures):
            desc = item['desc'] or f'Picture {i}'
            if desc in descriptions: desc += f' ({i+1})'
            descriptions.add(desc)
            output.tags.add(APIC(encoding=3, type=item['type'], mime=item['mime'],
                                 desc=desc, data=item['data']))
    output.save()
