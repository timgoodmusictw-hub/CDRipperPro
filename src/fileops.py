"""JSON 檔名紀錄、暫存副本提交及可重試還原；相容舊版完整備份。"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone

from utils import user_data_dir, replace_json_file


def digest(path):
    value = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def path_key(path):
    return os.path.normcase(str(Path(path).absolute()))


def sync_file(path):
    with open(path, 'r+b') as stream:
        os.fsync(stream.fileno())


def copy_with_hash(source, target, cancelled):
    """在工作副本複製中計算原檔雜湊，提交前仍再次核對原檔。"""
    value = hashlib.sha256()
    before = Path(source).stat()
    with open(source, 'rb') as src, open(target, 'wb') as dst:
        while True:
            if cancelled():
                raise InterruptedError('已取消複製，原檔未變更')
            block = src.read(1024 * 1024)
            if not block: break
            dst.write(block)
            value.update(block)
        dst.flush()
        os.fsync(dst.fileno())
    after = Path(source).stat()
    if (before.st_size, before.st_mtime_ns, before.st_ctime_ns, before.st_ino) != (
            after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_ino):
        raise RuntimeError('複製期間原檔被修改，已停止')
    shutil.copystat(source, target)
    return value.hexdigest()


def publish(source, target):
    """Windows rename 不取代目的檔；其他平台也使用不覆寫的提交。"""
    if os.name == 'nt':
        os.rename(source, target)
    else:
        os.link(source, target)
        os.unlink(source)


def temporary_file(parent, suffix):
    fd, name = tempfile.mkstemp(prefix='.cdripper-', suffix=suffix, dir=parent)
    os.close(fd)
    return Path(name)


def save_manifest(path, data):
    temp = path.with_suffix('.tmp')
    with open(temp, 'w', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    replace_json_file(temp, path)


def check_space(directory, needed):
    if shutil.disk_usage(directory).free < needed + 16 * 1024 * 1024:
        raise OSError(f'可用空間不足：{directory}（需含 16 MiB 保留空間）')


class FileTransaction:
    def __init__(self, rows):
        self.rows = rows
        root = user_data_dir() / 'backups'
        root.mkdir(parents=True, exist_ok=True)
        required = {}
        for row in rows:
            if row.get('tag_write', True):
                parent = Path(row['source']).parent
                required[parent] = required.get(parent, 0) + Path(row['source']).stat().st_size
        # 只預留 JSON 與實際需編輯的工作副本，不建立完整音檔備份。
        record_size = max(65536, sum(len(str(row)) * 6 for row in rows))
        volumes = {os.stat(root).st_dev: [root, record_size]}
        for parent, size in required.items():
            volume = os.stat(parent).st_dev
            if volume in volumes:
                volumes[volume][1] += size
            else:
                volumes[volume] = [parent, size]
        for parent, size in volumes.values():
            check_space(parent, size)
        self.folder = root / (datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:12])
        self.folder.mkdir()
        self.path = self.folder / 'manifest.json'
        self.data = {'format': 'CDRipperPro-rename-1', 'created': datetime.now(timezone.utc).isoformat(),
                     'restore_scope': 'filenames_only', 'status': 'preparing', 'items': []}
        save_manifest(self.path, self.data)

    def prepare(self, edit, verify, cancelled, progress=None):
        for i, row in enumerate(self.rows):
            if cancelled():
                raise InterruptedError('已取消，原檔未變更')
            source = Path(row['source'])
            if progress: progress(i + 1, len(self.rows), source.name)
            stage = temporary_file(source.parent, source.suffix) if row.get('tag_write', True) else None
            hold = source.parent / ('.cdripper-' + uuid.uuid4().hex + '.original')
            item = {'source': str(source), 'target': row['target'],
                    'before': None, 'stage': str(stage) if stage else None, 'hold': str(hold), 'after': None}
            self.data['items'].append(item)
            save_manifest(self.path, self.data)
            item['before'] = copy_with_hash(source, stage, cancelled) if stage else digest(source)
            save_manifest(self.path, self.data)
            if stage:
                if digest(stage) != item['before']:
                    raise RuntimeError(f'工作副本驗證失敗：{source.name}')
                edit(stage, row)
                verify(source, stage, row)
                item['after'] = digest(stage)
                sync_file(stage)
            else:
                item['after'] = item['before']
            save_manifest(self.path, self.data)
        self.data['status'] = 'prepared'
        save_manifest(self.path, self.data)

    def commit(self):
        for item in self.data['items']:
            if digest(item['source']) != item['before']:
                raise RuntimeError('原檔在預備後被修改，已停止提交')
        self.data['status'] = 'committing'
        save_manifest(self.path, self.data)
        try:
            for item in self.data['items']:
                publish(item['source'], item['hold'])
            for item in self.data['items']:
                if digest(item['hold']) != item['before'] or (item['stage'] and digest(item['stage']) != item['after']):
                    raise RuntimeError('提交期間檔案被修改，保留工作檔供還原')
            for item in self.data['items']:
                publish(item['stage'] or item['hold'], item['target'])
            for item in self.data['items']:
                if digest(item['target']) != item['after']:
                    raise RuntimeError('提交後檔案驗證失敗，保留原始工作檔')
            self.data['status'] = 'completed'
            save_manifest(self.path, self.data)
        except Exception:
            try:
                restore_backup(self.path, final_status='rolled_back')
            except Exception as recovery_error:
                # 還原過程可能已有恢復紀錄，不能以提交前的舊清單覆蓋。
                current = json.loads(self.path.read_text(encoding='utf-8'))
                current['status'] = 'needs_recovery'
                save_manifest(self.path, current)
                raise RuntimeError(f'提交失敗，需還原；請保留 JSON 紀錄與工作檔：{self.path}；{recovery_error}')
            raise
        self.cleanup_workfiles()

    def cleanup_workfiles(self):
        pending = []
        for item in self.data['items']:
            for key in ('stage', 'hold'):
                if not item.get(key): continue
                path = Path(item[key])
                if path.exists():
                    if key == 'hold' and digest(path) != item['before']:
                        self.data['status'] = 'needs_recovery'
                        save_manifest(self.path, self.data)
                        raise RuntimeError(f'原檔工作副本被其他程式修改，已保留：{path}')
                    try:
                        path.unlink()
                    except OSError:
                        pending.append(str(path))
        if pending:
            self.data['cleanup_pending'] = pending
            save_manifest(self.path, self.data)

    def abandon(self, status):
        self.data['status'] = status
        save_manifest(self.path, self.data)
        self.cleanup_workfiles()


def read_backup(manifest_path):
    path = Path(manifest_path).resolve()
    if path.name != 'manifest.json' or path.parent.parent != (user_data_dir() / 'backups').resolve():
        raise ValueError('備份清單必須位於目前資料目錄的 backups 工作資料夾內')
    data = json.loads(path.read_text(encoding='utf-8'))
    if data.get('format') == 'CDRipperPro-rename-1':
        validate_rename_record(data)
        return path, data
    if data.get('format') != 'CDRipperPro-backup-1' or not data.get('items'):
        raise ValueError('不是有效的 CDRipperPro 備份清單，或尚無可還原檔案')
    sources = set()
    for item in data['items']:
        source, target, backup = (Path(item[k]) for k in ('source', 'target', 'backup'))
        if (source.suffix.lower() not in ('.mp3', '.flac', '.m4a', '.wav')
                or target.suffix.lower() != source.suffix.lower() or backup.suffix.lower() != source.suffix.lower()):
            raise ValueError('備份清單僅能還原原格式的音檔')
        if (not source.is_absolute() or not target.is_absolute() or source.is_symlink() or target.is_symlink()
                or target.parent.resolve() != source.parent.resolve()
                or backup.parent.resolve() != (path.parent / 'originals').resolve()
                or backup.is_symlink() or source in sources):
            raise ValueError('備份清單含不合法或重複的路徑')
        sources.add(source)
        for key in ('hold', 'stage'):
            work = Path(item[key])
            if (not work.is_absolute() or work.is_symlink() or work.parent.resolve() != source.parent.resolve()
                    or not work.name.startswith('.cdripper-')):
                raise ValueError('工作檔不在原檔目錄內')
        if digest(backup) != item['before']:
            raise ValueError(f'備份檔已損毀或被修改：{backup.name}')
    return path, data


def validate_rename_record(data):
    if data.get('restore_scope') != 'filenames_only' or not data.get('items'):
        raise ValueError('不是有效的 JSON 檔名紀錄')
    sources, targets, workfiles = set(), set(), set()
    for item in data['items']:
        source, target = (Path(item[k]) for k in ('source', 'target'))
        if (source.suffix.lower() not in ('.mp3', '.flac', '.m4a', '.wav')
                or target.suffix.lower() != source.suffix.lower()):
            raise ValueError('檔名紀錄僅能還原原格式的音檔')
        if (not source.is_absolute() or not target.is_absolute() or source.is_symlink() or target.is_symlink()
                or target.parent.resolve() != source.parent.resolve()
                or path_key(source) in sources or path_key(target) in targets):
            raise ValueError('檔名紀錄含不合法或重複的路徑')
        sources.add(path_key(source))
        targets.add(path_key(target))
        for key in ('before', 'after'):
            value = item.get(key)
            if not (isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)):
                if key == 'after' and value is None and data.get('status') in ('preparing', 'failed', 'cancelled', 'restoring', 'needs_recovery'):
                    continue
                raise ValueError('檔名紀錄的雜湊損毀或尚未完成，不可還原')
        for key in ('hold', 'stage'):
            if key == 'stage' and item.get(key) is None: continue
            work = Path(item[key])
            if (not work.is_absolute() or work.is_symlink() or work.parent.resolve() != source.parent.resolve()
                    or not work.name.startswith('.cdripper-') or path_key(work) in workfiles):
                raise ValueError('工作檔不在原檔目錄內或有重複')
            workfiles.add(path_key(work))
    if workfiles & (sources | targets):
        raise ValueError('工作檔不可與來源或目的檔重複')


def restore_names(path, data, final_status):
    # 未提交完成的工作用暫留原檔回復；成功工作只能還原檔名。
    mode = data.get('restore_mode')
    if mode is None:
        mode = 'names' if data['status'] in ('completed', 'restored') else 'originals'
    if mode not in ('names', 'originals'):
        raise ValueError('不支援的還原模式')
    allowed, affected = {}, {}
    for item in data['items']:
        for key, expected in [('source', item['before']), ('target', item.get('after')),
                              ('hold', item['before']), ('stage', item.get('after'))]:
            if not item.get(key): continue
            filename = path_key(item[key])
            allowed.setdefault(filename, set())
            if expected: allowed[filename].add(expected)
            if key != 'stage': affected[filename] = Path(item[key])
        if mode == 'names': allowed[path_key(item['source'])].add(item['after'])
    moves = data.get('restore_moves', [])
    temporary_paths = set()
    for move in moves:
        temporary, original = Path(move['temporary']), Path(move['path'])
        key = path_key(temporary)
        if (path_key(original) not in affected or temporary.parent != original.parent
                or not temporary.name.startswith('.cdripper-') or key in allowed or key in temporary_paths):
            raise ValueError('不合法的還原暫存路徑')
        temporary_paths.add(key)
    for move in moves:
        allowed[path_key(move['temporary'])] = set(allowed[path_key(move['path'])])
    present = {}
    for filename, hashes in allowed.items():
        current = Path(filename)
        if current.is_symlink(): raise ValueError('還原路徑不可為連結')
        if current.exists():
            value = digest(current)
            if value not in hashes:
                raise RuntimeError(f'檔案已被其他程式修改或尚未驗證，停止還原：{filename}')
            present[filename] = value
    selected, used = [], set()
    for item in data['items']:
        expected = item['after'] if mode == 'names' else item['before']
        keys = ('target', 'source', 'hold') if mode == 'names' else ('hold', 'source', 'target')
        candidates = [path_key(item[k]) for k in keys]
        candidates += [path_key(m['temporary']) for m in reversed(moves) if path_key(m['path']) in candidates]
        candidate = next((p for p in candidates if p not in used and present.get(p) == expected), None)
        if candidate is None:
            raise RuntimeError(f'找不到可還原的音檔，JSON 不包含音訊內容：{item["source"]}')
        selected.append((candidate, Path(item['source']), expected))
        used.add(candidate)
    data['restore_mode'], data['status'] = mode, 'restoring'
    data.setdefault('restore_moves', [])
    save_manifest(path, data)
    relocated = {}
    try:
        for filename, current in affected.items():
            if current.exists():
                temporary = current.parent / ('.cdripper-' + uuid.uuid4().hex + '.undo')
                data['restore_moves'].append({'path': str(current), 'temporary': str(temporary)})
                save_manifest(path, data)
                publish(current, temporary)
                relocated[filename] = temporary
                if digest(temporary) not in allowed[filename]:
                    raise RuntimeError('還原期間檔案被修改，已保留工作檔')
        for candidate, source, expected in selected:
            current = relocated.get(candidate, Path(candidate))
            if digest(current) != expected:
                raise RuntimeError('還原來源被修改，已保留工作檔')
            publish(current, source)
        for _, source, expected in selected:
            if digest(source) != expected:
                raise RuntimeError('還原後檔案驗證失敗')
        data['status'] = final_status
        data.pop('cleanup_pending', None)
        save_manifest(path, data)
        for move in data['restore_moves']:
            temporary = Path(move['temporary'])
            if temporary.exists():
                if digest(temporary) not in allowed[path_key(move['path'])]:
                    raise RuntimeError('還原暫存檔被修改，已保留')
                temporary.unlink()
        for item in data['items']:
            if item.get('stage') and Path(item['stage']).exists():
                if digest(item['stage']) != item['after']:
                    raise RuntimeError('工作副本被修改，已保留')
                Path(item['stage']).unlink()
        return [item['source'] for item in data['items']]
    except Exception:
        data['status'] = 'needs_recovery'
        save_manifest(path, data)
        raise


def restore_backup(manifest_path, final_status='restored'):
    path, data = read_backup(manifest_path)
    if data.get('format') == 'CDRipperPro-rename-1':
        return restore_names(path, data, final_status)
    allowed = {}
    for item in data['items']:
        for key, expected in [('source', item['before']), ('target', item.get('after')),
                              ('hold', item['before']), ('stage', item.get('after'))]:
            if expected:
                allowed.setdefault(path_key(item[key]), set()).add(expected)
    for move in data.get('restore_moves', []):
        temporary = Path(move['temporary'])
        original = Path(move['path'])
        if (path_key(original) not in allowed or temporary.parent != original.parent
                or not temporary.name.startswith('.cdripper-')):
            raise ValueError('不合法的還原暫存路徑')
        allowed[path_key(temporary)] = set(allowed[path_key(original)])
    for filename, hashes in allowed.items():
        current = Path(filename)
        if current.is_symlink() or (current.exists() and digest(current) not in hashes):
            raise RuntimeError(f'檔案已被其他程式修改，為避免覆寫而停止還原：{filename}')
    stages = []
    try:
        for item in data['items']:
            source = Path(item['source'])
            check_space(source.parent, Path(item['backup']).stat().st_size)
            stage = temporary_file(source.parent, source.suffix)
            stages.append((stage, source))
            shutil.copy2(item['backup'], stage)
            if digest(stage) != item['before']:
                raise RuntimeError('還原副本驗證失敗')
        data['status'] = 'restoring'
        data.setdefault('restore_moves', [])
        save_manifest(path, data)
        # 先挪開所有核對過的輸出，才能還原互換名稱的批次。
        affected = set()
        for item in data['items']:
            affected.update((item['source'], item['target'], item['hold']))
        for filename in sorted(affected):
            current = Path(filename)
            if current.exists():
                temporary = current.parent / ('.cdripper-' + uuid.uuid4().hex + '.undo')
                data['restore_moves'].append({'path': filename, 'temporary': str(temporary)})
                save_manifest(path, data)
                publish(current, temporary)
                if digest(temporary) not in allowed[path_key(filename)]:
                    raise RuntimeError('還原期間檔案被修改，已保留工作檔與備份')
        for stage, source in stages:
            publish(stage, source)
        for item in data['items']:
            if digest(item['source']) != item['before']:
                raise RuntimeError('還原後檔案被修改，已保留恢復紀錄')
        data['status'] = final_status
        save_manifest(path, data)
        for move in data['restore_moves']:
            temporary = Path(move['temporary'])
            if temporary.exists():
                if digest(temporary) not in allowed[path_key(move['path'])]:
                    raise RuntimeError('還原暫存檔被修改，已保留供人工檢查')
                temporary.unlink()
        for item in data['items']:
            stage = Path(item['stage'])
            if stage.exists():
                stage.unlink()
        return [item['source'] for item in data['items']]
    except Exception:
        data['status'] = 'needs_recovery'
        save_manifest(path, data)
        raise
    finally:
        for stage, _ in stages:
            if stage.exists():
                stage.unlink()
