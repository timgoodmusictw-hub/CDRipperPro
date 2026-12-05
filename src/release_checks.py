"""發布環境煙霧測試，不存取 CD、不退片、不連線。"""
import json
import os
import shutil
import struct
import sys
from pathlib import Path
import tempfile
import time
import traceback
import wave
import zlib
from xml.etree import ElementTree as ET
from engine import AudioRipperEngine
from fileops import digest, restore_backup
from metadata import DiscIDWrapper
from config import UA_VER


def self_test(report_path):
    report_path = Path(report_path).resolve()
    report = dict(version=UA_VER, started=time.time(), profiles={})
    old_data = os.environ.get('CDRIPPERPRO_DATA_DIR')
    try:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        engine = AudioRipperEngine(lambda _: None)
        assert not engine.check_tools(), engine.check_tools()
        reader = DiscIDWrapper()
        try: assert reader.lib is not None, 'discid.dll could not load'
        finally: reader.close()
        engine._run_tool([engine.freac_path, '--list-drives'], timeout=25)
        with tempfile.TemporaryDirectory(prefix='release-check-', dir=report_path.parent) as temp:
            root = Path(temp); source = root/'source.wav'
            os.environ['CDRIPPERPRO_DATA_DIR'] = str(root/'settings')
            with wave.open(str(source), 'wb') as wav:
                wav.setparams((2, 2, 44100, 0, 'NONE', 'not compressed')); wav.writeframes(b'\x00\x00\x01\x00'*44100)
            before = digest(source)
            native = root/'native.wav'
            engine._run_tool([engine.freac_path, '-e', 'sndfile', '-o', str(native), str(source)], timeout=25)
            assert engine.audio_specs(native)['sample_rate'] == 44100
            meta = engine.read_local_metadata([str(source)])
            for profile in ('flac', 'm4a', 'wav', 'aac', 'mp3'):
                result = engine.convert_local_files([str(source)], str(root/'output'), profile, meta)
                assert result['success'] == 1, result
                report['profiles'][profile] = engine.audio_specs(result['items'][0]['target'])
            assert digest(source) == before
            # 發布測試使用可控 CD PCM，驗證凍結版包含新流程；不接觸實體光碟。
            real_run, real_select, real_toc = engine._run_tool, engine._select_drive_id, engine.read_disc_toc
            toc = dict(first_track=1, last_track=1, offsets=[150], leadout=225, musicbrainz_id='self-test')
            cd_meta = dict(artist='Self-test artist', album='Self-test album', tracks=[dict(num='1', title='Track', artist='Self-test artist')])
            reads, damaged = 0, False
            def simulated_cd(args, **kwargs):
                nonlocal reads
                if args[0] == engine.freac_path and '-t' in args:
                    reads += 1
                    shutil.copy2(source, args[-1])
                    if damaged and reads % 2 == 0:
                        path = Path(args[-1]); data = bytearray(path.read_bytes()); data[-1] ^= 1; path.write_bytes(data)
                    return b''
                return real_run(args, **kwargs)
            try:
                engine._run_tool = simulated_cd
                def select_drive(_):
                    engine._last_freac_drive_name = 'SELF TEST CDROM'
                    return 'self-test'
                engine._select_drive_id = select_drive
                engine.read_disc_toc = lambda _: dict(toc)
                default = engine.start_rip('Z:', root/'default', 'flac', cd_meta, auto_eject=False)
                assert default['success'] == default['read_unverified'] == 1, default
                assert 'report_paths' not in default
                assert default['items'][0]['verification']['lossless_compare'] == 'not_requested'
                checks = dict(report=True, double_read=True, lossless_compare=True)
                checked = engine.start_rip('Z:', root/'checked', 'flac', cd_meta, auto_eject=False, verification=checks)
                assert checked['success'] == 1, checked
                assert checked['read_consistent'] == 1 and checked['read_unverified'] == 0
                check = checked['items'][0]['verification']
                assert check['double_read'] == check['lossless_compare'] == 'match', checked
                assert all(Path(path).is_file() for path in checked['report_paths'])
                damaged = True
                rejected = engine.start_rip('Z:', root/'damaged', 'flac', cd_meta, auto_eject=False, verification=checks)
                assert rejected['failed'] == 1 and rejected['success'] == 0, rejected
                assert not list((root/'damaged').rglob('*.flac'))
                damaged = False
                inspected = engine.inspect_cd('Z:', toc)
                assert inspected['success'] == 1, inspected
                report['cd_verification'] = dict(simulated_cd=True, real_ffmpeg=True, double_read=True,
                                                 lossless_compare=True, standalone_inspection=True, reports=True,
                                                 opt_in_mismatch_blocked=True, defaults_optional_off=True)
                from cd_offset import cd_read_configuration, offset_configuration
                assert b'ReadOffsetDrive-7285d750' in offset_configuration('Slimtype ES1  1', 6)
                with cd_read_configuration(engine, -667, 8):
                    loaded = real_run([engine.freac_path, '--list-configs'], timeout=25)
                    assert b'CDRipperProRead' in loaded, loaded
                    assert b'CDRipperProRaw' in loaded, loaded
                    native_config = ET.fromstring((Path(engine.freac_path).parent/'freac.xml').read_bytes())
                    assert [v.text for v in native_config.findall('.//value') if v.attrib['name'].startswith('RippingSpeedDrive-')] == ['8', '8']
                    engine_args = engine._cd_config_args[:]
                shifted = engine.start_rip('Z:', root/'offset', 'flac', cd_meta, auto_eject=False,
                                          verification=dict(checks, read_offset_samples=-667))
                assert shifted['success'] == 1 and shifted['read_consistent'] == 1, shifted
                assert shifted['verification_report']['offset']['samples'] == -667
                assert shifted['verification_report']['offset']['applied']
                assert engine_args == ['--config=CDRipperProRead']
                report['read_offset'] = dict(private_native_config_loaded=True, signed_value_reported=True,
                                            simulated_cd=True, automatic_calibration=False)
                tail = engine.start_rip('Z:', root/'tail', 'flac', cd_meta, auto_eject=False,
                                        verification=dict(read_offset_samples=6, read_speed=4))
                assert tail['success'] == tail['read_unverified'] == 1, tail
                tail_check = tail['items'][0]['verification']
                assert tail_check['source_pcm']['frames'] == tail_check['source_pcm_before_offset']['frames'] == 44100
                assert tail_check['offset_padding']['tail_silence_frames'] == 6
                decoded = real_run([engine.ffmpeg_path, '-v', 'error', '-i', tail['items'][0]['target'],
                                    '-map', '0:a:0', '-f', 's16le', '-c:a', 'pcm_s16le', '-'])
                assert decoded == b'\x00\x00\x01\x00'*(44100-6)+bytes(24)
                report['read_offset']['last_track_padding_checked'] = True
                assert tail['verification_report']['read_speed']['requested_x'] == 4
                assert tail['verification_report']['read_speed']['actual_x'] is None
                single = engine.inspect_cd('Z:', toc, health_settings=dict(double_read=False, read_speed=12))
                assert single['health_status'] == 'single_read_only' and single['success'] == 1
                assert single['verification_report']['read_speed']['requested_x'] == 12
                report['cd_read_speed'] = dict(native_profiles_loaded=True, same_speed_for_raw_offset_profile=True,
                    rip_requested_x=4, health_requested_x=12, actual_drive_speed_measured=False, simulated_cd=True)
                from health import disc_ids
                count = 44100-2940-(2940-1)
                crc = ((2940+44100-2940)*count//2)*0x10000 & 0xffffffff
                ar_ref = root/'reference.bin'
                ar_ref.write_bytes(struct.pack('<BIII', 1, *disc_ids(toc))+struct.pack('<BII', 2, crc, 0))
                xml_ref = root/'reference.xml'
                crc32 = zlib.crc32(b'\x00\x00\x01\x00'*(44100-5880-(5880+44100 % 5880)))
                xml_ref.write_text(f'<ctdb><entry toc="0:75" crc32="{crc32:08x}" confidence="2" stride="5880"/></ctdb>', encoding='utf-8')
                offline = engine.inspect_cd('Z:', toc, health_settings=dict(accuraterip=True, ctdb=True, offset_samples=0,
                    accuraterip_reference=str(ar_ref), ctdb_reference=str(xml_ref)))
                for kind in ('accuraterip', 'ctdb'):
                    assert offline['verification_report'][kind]['status'] == 'offline_reference_match', offline
                    assert not offline['verification_report'][kind]['online_verified']
                reads, damaged = 0, True
                unstable = engine.inspect_cd('Z:', toc, health_settings=dict(reread=True))
                assert unstable['failed'] == 1 and reads == 4, unstable
                assert not list((root/'settings/temp').rglob('*.wav'))
                assert all(row['target'] == '' for row in unstable['items'])
                report['health_mode'] = dict(simulated_cd=True, no_audio_output=True, single_read=True,
                    bounded_rereads=True, offline_ar_ctdb=True, online_database_verified=False)
            finally:
                engine._run_tool, engine._select_drive_id, engine.read_disc_toc = real_run, real_select, real_toc
            meta['tracks'][0]['title'] = 'Self-test edited'
            meta['genre'] = '日本流行'
            paths = engine.process_local_files([str(source)], meta, rename=True, filename_template='{title}')
            assert engine.last_result['success'] == 1, engine.last_result
            assert not source.exists() and Path(paths[0]).is_file()
            edited = digest(paths[0])
            record = Path(engine.last_backup)
            assert [p.name for p in record.parent.iterdir()] == ['manifest.json']
            restore_backup(record)
            assert digest(source) == edited and not Path(paths[0]).exists()
            assert engine.read_local_metadata([str(source)])['tracks'][0]['title'] == 'Self-test edited'
            report['local_tags_and_json_restore'] = True
            import tkinter as tk
            from ui import RipperGUI
            from utils import save_settings, load_settings
            save_settings(dict(cd_verification=dict(report=True, double_read=False, lossless_compare=True)))
            gui_root = tk.Tk(); gui_root.withdraw()
            try:
                gui = RipperGUI(gui_root); gui_root.update_idletasks()
                from genres import clean_genre, load_genre_history
                from dialogs import GenreDialog
                from ui import TrackEditorDialog
                assert clean_genre('Unknown') == clean_genre('N/A') == ''
                gui._remember_result_genres(meta, engine.last_result)
                assert load_genre_history() == ['日本流行']
                assert engine.read_local_metadata([str(source)])['genre'] == '日本流行'
                editor = TrackEditorDialog(gui_root, meta)
                assert editor.genre_combo['values'] == ('日本流行',)
                editor.destroy()
                genre = GenreDialog(gui_root, value='Unknown')
                assert genre.combo['values'] == ('日本流行',)
                genre.genre.set('Rock'); genre.confirm()
                assert genre.result_genre == 'Rock'
                assert load_genre_history() == ['日本流行']
                report['genre_history'] = dict(editable_menu=True, unknown_prompt=True,
                    real_tags=True, unicode_json_roundtrip=True, uncommitted_genres_not_saved=True)
                assert [str(b.cget('value')) for b in gui.mode_buttons] == ['CD 擷取', 'CD 健康檢測', '本機標籤編輯', '本機音檔轉換']
                assert not any(gui.verification_settings[key] for key in checks)
                assert load_settings()['cd_verification_revision'] == 2
                assert gui.health_settings['double_read'] and gui.health_settings['report']
                report['cd_verification']['gui_old_preferences_migrated'] = True
                gui._job_finished(dict(mode='CD 擷取', state='有失敗', result=rejected), None, None)
                assert float(gui.progress_total['value']) == 100
                assert '雙次讀取 PCM 不一致' in gui.lbl_status['text']
                assert gui.output_settings.master == gui.notebook
                assert not any(isinstance(w, tk.Canvas) for w in gui.output_settings.winfo_children())
                report['progress_layout'] = dict(failed_final_track_progress_complete=True,
                                                 failure_reason_visible=True, output_settings_without_scroll=True)
                gui.var_mode.set('CD 健康檢測');gui.on_mode_changed()
                assert str(gui.btn_start['state']) == 'normal' and gui.current_metadata is None
                assert str(gui.combo_format['state']) == 'disabled'
                report['health_mode']['gui_mode_selection'] = True
                gui.meta_mgr.close()
            finally:
                gui_root.destroy()
            command = [sys.executable] if getattr(sys, 'frozen', False) else [sys.executable, str(Path(__file__).resolve().parents[1]/'main.py')]
            probe = root/'probe.json'
            engine._run_tool(command+['--health-probe', 'INVALID', str(probe)], timeout=25)
            assert json.loads(probe.read_text(encoding='utf-8'))['status'] == 'unavailable'
            report['health_mode']['probe_cli_rejects_non_drive'] = True
        report['passed'] = True
    except Exception:
        report['passed'], report['error'] = False, traceback.format_exc()
    finally:
        if old_data is None: os.environ.pop('CDRIPPERPRO_DATA_DIR', None)
        else: os.environ['CDRIPPERPRO_DATA_DIR'] = old_data
    report['finished'] = time.time()
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if report['passed'] else 1
