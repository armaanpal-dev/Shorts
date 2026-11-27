import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import engine


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.segments = [{'start': i*5., 'end': (i+1)*5., 'text': text} for i, text in enumerate([
            'Why does this simple mistake cost you time?', 'Here are three steps to solve the problem.',
            'First write down the task you want to finish.', 'Then turn off distractions and set a timer.',
            'Finally take a short break after your work.', 'This helps you focus on one thing at a time.',
            'How can you make the next session better?', 'Review what worked and repeat that tomorrow.',
            'Keep your plan small and make it specific.', 'Now you have a practical routine to try.',
            'The most useful habit is starting consistently.', 'Choose one task and start today.'
        ])]

    def test_url_normalization(self):
        for link in ['https://youtu.be/abcdefghijk?t=2', 'https://www.youtube.com/shorts/abcdefghijk',
                     'https://youtube.com/watch?v=abcdefghijk&list=example']:
            self.assertEqual(engine.youtube_url(link), 'https://www.youtube.com/watch?v=abcdefghijk')

    def test_download_selects_and_merges_separate_audio_video(self):
        from yt_dlp import YoutubeDL
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            def extract(ydl, url, download):
                formats = [
                    {'format_id':'137', 'ext':'mp4', 'height':1080, 'vcodec':'avc1', 'acodec':'none', 'url':'https://example.test/video'},
                    {'format_id':'140', 'ext':'m4a', 'vcodec':'none', 'acodec':'aac', 'url':'https://example.test/audio'},
                ]
                selected = list(ydl.build_format_selector(ydl.params['format'])({'formats':formats, 'has_merged_format':False, 'incomplete_formats':False}))
                self.assertEqual([f['format_id'] for f in selected[0]['requested_formats']], ['137', '140'])
                self.assertTrue(Path(ydl.params['ffmpeg_location']).is_file())
                (folder/'source.mp4').write_bytes(b'merged-test-output')
                return {'id':'abcdefghijk', 'title':'Trailer', 'ext':'mp4', 'duration':120}
            with patch.object(YoutubeDL, 'extract_info', extract):
                source, info = engine.download('https://youtu.be/abcdefghijk', folder)
            self.assertEqual(source, folder/'source.mp4')
            self.assertEqual(info['duration'], 120)

    def _capture_options(self, **kwargs):
        from yt_dlp import YoutubeDL
        seen = {}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            def extract(ydl, url, download):
                seen.update(ydl.params)
                (folder/'source.mp4').write_bytes(b'x')
                return {'id':'abcdefghijk', 'title':'T', 'ext':'mp4', 'duration':120}
            with patch.object(YoutubeDL, 'extract_info', extract):
                engine.download('https://youtu.be/abcdefghijk', folder, **kwargs)
        return seen

    def test_download_low_quality_section_options(self):
        params = self._capture_options(max_height=480, section_seconds=1200)
        self.assertEqual(params['format'], 'bv*[height<=480]+ba/b[height<=480]/worst')
        self.assertTrue(callable(params['download_ranges']))
        self.assertIs(params['force_keyframes_at_cuts'], False)

    def test_download_default_options_unchanged(self):
        params = self._capture_options()
        self.assertTrue(params['format'].startswith('bestvideo[ext=mp4][vcodec^=avc1][height<=1080]'))
        self.assertNotIn('download_ranges', params)
        self.assertNotIn('force_keyframes_at_cuts', params)
        self.assertEqual(self._capture_options(audio_only=True)['format'], 'bestaudio[ext=m4a]/bestaudio/best')

    def test_download_preserves_duration_rejection(self):
        from yt_dlp import YoutubeDL
        def extract(ydl, url, download):
            ydl.params['match_filter']({'duration':1800})
        with tempfile.TemporaryDirectory() as tmp, patch.object(YoutubeDL, 'extract_info', extract):
            with self.assertRaisesRegex(ValueError, 'up to 15 minutes'):
                engine.download('https://youtu.be/abcdefghijk', Path(tmp), max_duration=900)

    def test_analysis_download_selects_audio_and_enables_available_runtime(self):
        from yt_dlp import YoutubeDL
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            def extract(ydl, url, download):
                formats = [
                    {'format_id':'137','ext':'mp4','height':1080,'vcodec':'avc1','acodec':'none','url':'https://example.test/video'},
                    {'format_id':'140','ext':'m4a','vcodec':'none','acodec':'aac','url':'https://example.test/audio'},
                ]
                selected = list(ydl.build_format_selector(ydl.params['format'])({'formats':formats,'has_merged_format':False,'incomplete_formats':False}))
                self.assertEqual(selected[0]['format_id'], '140')
                self.assertIn('node', ydl.params['js_runtimes'])
                self.assertTrue(ydl.params['noresizebuffer'])
                self.assertGreaterEqual(ydl.params['buffersize'], 1024*1024)
                (folder/'source.m4a').write_bytes(b'audio-only')
                return {'id':'abcdefghijk','title':'Speech','ext':'m4a','duration':120}
            with patch.object(YoutubeDL,'extract_info',extract), patch('engine.shutil.which', side_effect=lambda name:'C:/tools/node.exe' if name=='node' else None):
                source, _ = engine.download('https://youtu.be/abcdefghijk', folder, audio_only=True)
            self.assertEqual(source.suffix, '.m4a')

    def test_download_stops_when_no_more_bytes_arrive(self):
        from yt_dlp import YoutubeDL
        clock = [0]
        def extract(ydl, url, download):
            hook = ydl.params['progress_hooks'][0]
            clock[0] = 1
            hook({'status':'downloading','filename':'source.mp4','downloaded_bytes':1024,'total_bytes':1000000})
            clock[0] = 65
            hook({'status':'downloading','filename':'source.mp4','downloaded_bytes':1024,'total_bytes':1000000})
        with tempfile.TemporaryDirectory() as tmp, patch.object(YoutubeDL,'extract_info',extract), patch('engine.time.monotonic',side_effect=lambda:clock[0]):
            with self.assertRaisesRegex(ValueError, 'stopped transferring data'):
                engine.download('https://youtu.be/abcdefghijk', Path(tmp))

    def test_download_does_not_treat_new_audio_track_as_a_stalled_video(self):
        from yt_dlp import YoutubeDL
        clock = [0]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            def extract(ydl, url, download):
                hook=ydl.params['progress_hooks'][0]
                hook({'status':'finished','filename':'video.mp4','downloaded_bytes':1000000})
                clock[0]=100
                hook({'status':'downloading','filename':'audio.m4a','downloaded_bytes':1024})
                (folder/'source.mp4').write_bytes(b'merged')
                return {'id':'abcdefghijk','title':'Speech','ext':'mp4'}
            with patch.object(YoutubeDL,'extract_info',extract),patch('engine.time.monotonic',side_effect=lambda:clock[0]):
                self.assertTrue(engine.download('https://youtu.be/abcdefghijk',folder)[0].is_file())

    def test_local_transcription_passes_normalized_pcm_samples(self):
        import wave
        import numpy as np
        from types import SimpleNamespace
        def extract(args):
            with wave.open(str(args[-1]), 'wb') as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(np.array([-32768, 0, 16384], dtype='<i2').tobytes())
        with tempfile.TemporaryDirectory() as tmp, patch('engine.run_media', side_effect=extract), patch('faster_whisper.WhisperModel') as model:
            model.return_value.transcribe.return_value = (iter([SimpleNamespace(start=0, end=1, text='Speech test.')]), None)
            engine.transcribe(Path(tmp)/'source.mp4', Path(tmp))
            samples = model.return_value.transcribe.call_args.args[0]
            np.testing.assert_array_equal(samples, np.array([-1, 0, .5], dtype=np.float32))

    def test_reject_non_video_and_lookalike_domains(self):
        for link in ['file:///etc/passwd', 'https://youtube.com.evil.test/watch?v=abcdefghijk',
                     'https://youtube.com/playlist?list=x', 'http://localhost/test', 'https://youtu.be/no']:
            with self.subTest(link=link), self.assertRaises(ValueError):
                engine.youtube_url(link)

    def test_selection_has_real_bounds_and_no_overlaps(self):
        clips = engine.select_clips(self.segments, 'Focus', 3, 15, 25)
        self.assertGreaterEqual(len(clips), 2)
        for i, c in enumerate(clips):
            self.assertTrue(15 <= c['end']-c['start'] <= 25)
            self.assertIn(c['start'], [s['start'] for s in self.segments])
            for other in clips[i+1:]:
                self.assertLessEqual(min(c['end'],other['end']), max(c['start'],other['start']))

    def test_no_speech_does_not_invent_a_clip(self):
        with self.assertRaises(ValueError):
            engine.validate_segments([])
        with self.assertRaises(ValueError):
            engine.select_clips(self.segments[:1], 'Tiny', 1, 20, 60)

    def test_reject_bad_transcript_times(self):
        for start, end in [(float('nan'), 2), (0, float('inf')), (-1, 4), (3, 2)]:
            with self.assertRaises(ValueError):
                engine.validate_segments([{'start': start, 'end': end, 'text':'hello'}])

    def test_score_is_bounded_and_responds_to_metadata(self):
        clip = engine.select_clips(self.segments, 'Focus', 1, 20, 30)[0]
        good = engine.score(clip['text'], clip['metadata'], clip['end']-clip['start'])
        bad = engine.score(clip['text'], {'title':'x', 'caption':'', 'description':'', 'tags':[]}, clip['end']-clip['start'])
        self.assertGreater(good['total'], bad['total'])
        self.assertEqual(good['total'], sum(good['factors'].values()))
        self.assertTrue(0 <= good['total'] <= 100)

    def test_subtitles_clip_and_reset_timestamps(self):
        events = engine.subtitle_events(self.segments, 12, 27)
        self.assertEqual(events[0][0], 0)
        self.assertEqual(events[-1][1], 15)
        for start, end, text in events:
            self.assertTrue(0 <= start < end <= 15)
            self.assertLessEqual(len(text.split()), 7)

    def test_timestamp_rollover(self):
        self.assertEqual(engine.timestamp(59.9998), '00:01:00,000')
        self.assertEqual(engine.timestamp(3599.9998, True), '1:00:00.00')

    def test_render_builds_safe_command_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = engine.select_clips(self.segments, 'Focus', 1, 20, 30)[0]
            with patch('engine.run_media') as run:
                engine.render(folder/'source.mp4', folder, clip, self.segments, 'Fit', True)
                args = run.call_args.args[0]
                self.assertIn('-t', args)
                self.assertIn('subtitles=captions.ass', args[args.index('-vf')+1])
            (folder/'short.mp4').write_bytes(b'test-video-placeholder')
            archive = engine.save_package(folder, clip, {'title':'Focus','url':'https://example.test'})
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(set(z.namelist()), {'short.mp4','captions.srt','metadata.json','publish.txt'})
                payload = json.loads(z.read('metadata.json'))
                self.assertEqual(payload['score']['total'], clip['score']['total'])
            self.assertTrue((folder/'captions.ass').is_file())

    def test_rate_limits_are_actionable(self):
        class Response:
            ok = False
            status_code = 429
        with self.assertRaisesRegex(RuntimeError, 'quota'):
            engine.http_json(Response())


if __name__ == '__main__':
    unittest.main()
