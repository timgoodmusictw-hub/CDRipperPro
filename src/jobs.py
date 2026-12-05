"""工作快照與失敗重試；報告不包含音檔內容。"""
import copy
import os
from pathlib import Path, PureWindowsPath
import re
from health import HEALTH_STATUS


def result_summary(result):
    text = '成功 {success}、失敗 {failed}、略過 {skipped}、取消 {cancelled}'.format(**result)
    if result['failed']:
        row = next(row for row in result['items'] if row['status'] == 'failed')
        text += f"｜第 {row['track']['num']} 軌：{row.get('reason', '處理失敗')}"
    if result.get('health_status'): text += '｜'+HEALTH_STATUS[result['health_status']]
    for key, label in (('accuraterip', 'AccurateRip'), ('ctdb', 'CTDB')):
        status = result.get('verification_report', {}).get(key, {}).get('status')
        if status == 'offline_reference_match': text += '｜'+label+' 離線參考符合（實驗）'
        elif status == 'offline_reference_mismatch': text += '｜'+label+' 離線參考不符（待確認）'
    return text


def retry_job(job):
    result = job.get('result') or {}
    failed = {row['source'].casefold() for row in result.get('items', []) if row['status'] == 'failed'}
    if not failed: return None
    retry = copy.deepcopy(job)
    retry.pop('result', None)
    retry['state'] = '待執行'
    if job['paths'] is not None:
        rows = {row['source'].casefold(): row for row in result['items']}
        mapping = {p.casefold(): rows[p.casefold()]['target'] if rows.get(p.casefold(), {}).get('status') == 'success'
                   and job['mode'] == '本機標籤編輯' else p for p in job['paths']}
        retry['paths'] = [mapping[p.casefold()] for p in job['paths']]
        for track in retry['metadata']['tracks']:
            source = track['source_path']
            track['_skip'] = source.casefold() not in failed
            track['source_path'] = mapping[source.casefold()]
    else:
        for track in retry['metadata']['tracks']:
            track['_skip'] = f"{job['drive']} Track {track['num']}".casefold() not in failed
    return retry


def redact_report(value):
    if isinstance(value, dict): return {key: redact_report(item) for key, item in value.items()}
    if isinstance(value, list): return [redact_report(item) for item in value]
    if isinstance(value, str):
        if re.match(r'^[A-Za-z]:[\\/]', value): return '[路徑]/' + PureWindowsPath(value).name
        if value.startswith('/') and '://' not in value: return '[路徑]/' + Path(value).name
        value = value.replace(os.path.expanduser('~'), '[使用者]')
        return re.sub(r'(?<!\w)[A-Za-z]:[\\/][^\r\n"<>|]*', '[路徑]', value)
    return value
