import datetime
import os
import unittest
from unittest import mock

from service import youtube_scan

NOW = datetime.datetime(2026, 11, 27, tzinfo=datetime.timezone.utc).timestamp()


def entry(vid='a', views=10000, days=10, duration=45, **kw):
    date = None if days is None else (datetime.date(2026, 11, 27) - datetime.timedelta(days=days)).strftime('%Y%m%d')
    e = {'id': vid, 'title': 't' + vid, 'url': 'https://www.youtube.com/watch?v=' + vid, 'channel': 'C',
         'channel_url': 'https://www.youtube.com/channel/X', 'view_count': views, 'duration': duration, 'upload_date': date}
    e.update(kw)
    return e


def fake_ydl(entries=None, exc=None):
    inst = mock.MagicMock()
    inst.__enter__.return_value = inst
    if exc:
        inst.extract_info.side_effect = exc
    else:
        inst.extract_info.return_value = {'entries': entries}
    return mock.MagicMock(return_value=inst)


class ScanTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {}, clear=False)
        p.start(); self.addCleanup(p.stop)
        os.environ.pop('YOUTUBE_API_KEY', None)

    def run_scan(self, entries, **kw):
        with mock.patch('yt_dlp.YoutubeDL', fake_ydl(entries)) as y:
            out = youtube_scan.scan('cats', now=NOW, **kw)
        return out, y

    def test_views_per_day(self):
        out, _ = self.run_scan([entry(views=10000, days=10)])
        self.assertEqual(out[0]['views_per_day'], 1000.0)
        self.assertEqual(out[0]['upload_date'], '2026-11-17')

    def test_is_short(self):
        out, _ = self.run_scan([entry('a', duration=45), entry('b', duration=300)])
        d = {i['video_id']: i['is_short'] for i in out}
        self.assertTrue(d['a']); self.assertFalse(d['b'])

    def test_sort_none_last(self):
        out, _ = self.run_scan([entry('n', days=None), entry('lo', views=100), entry('hi', views=90000)])
        self.assertEqual([i['video_id'] for i in out], ['hi', 'lo', 'n'])
        self.assertIsNone(out[-1]['views_per_day'])

    def test_query_validation(self):
        for q in ('', '   ', 'x' * 121):
            with self.assertRaises(ValueError):
                youtube_scan.scan(q)

    def test_ytdlp_failure_returns_empty(self):
        with mock.patch('yt_dlp.YoutubeDL', fake_ydl(exc=RuntimeError('boom'))):
            self.assertEqual(youtube_scan.scan('cats', now=NOW), [])

    def test_flat_extraction_no_download(self):
        _, y = self.run_scan([entry()], limit=5)
        opts = y.call_args[0][0]
        self.assertEqual(opts['extract_flat'], 'in_playlist')
        inst = y.return_value
        self.assertEqual(inst.extract_info.call_args_list[0][0][0], 'ytsearch5:cats')
        self.assertIs(inst.extract_info.call_args_list[0][1].get('download'), False)

    def test_store_cache(self):
        store = mock.MagicMock()
        store.cached_research.return_value = [{'video_id': 'cached'}]
        with mock.patch('yt_dlp.YoutubeDL') as y:
            self.assertEqual(youtube_scan.scan('cats', store=store), [{'video_id': 'cached'}])
            y.assert_not_called()
        store.cached_research.return_value = None
        with mock.patch('yt_dlp.YoutubeDL', fake_ydl([entry()])):
            out = youtube_scan.scan('cats', now=NOW, store=store)
        store.save_research.assert_called_once_with('yt-scan:cats', out)

    def test_api_key_path(self):
        os.environ['YOUTUBE_API_KEY'] = 'k'
        search = mock.Mock(); search.json.return_value = {'items': [{'id': {'videoId': 'v1'}}]}
        vids = mock.Mock(); vids.json.return_value = {'items': [{
            'id': 'v1', 'snippet': {'title': 'T', 'channelTitle': 'Ch', 'channelId': 'UC1', 'publishedAt': '2026-11-17T00:00:00Z'},
            'contentDetails': {'duration': 'PT45S'}, 'statistics': {'viewCount': '10000'}}]}
        with mock.patch('requests.get', side_effect=[search, vids]) as g, mock.patch('yt_dlp.YoutubeDL') as y:
            out = youtube_scan.scan('cats', now=NOW)
        y.assert_not_called()
        self.assertEqual(out[0]['views'], 10000)
        self.assertEqual(out[0]['duration'], 45)
        self.assertTrue(out[0]['is_short'])
        self.assertEqual(out[0]['views_per_day'], 1000.0)
        self.assertEqual(out[0]['channel_url'], 'https://www.youtube.com/channel/UC1')

    def test_checked_at(self):
        out, _ = self.run_scan([entry()])
        self.assertEqual(out[0]['checked_at'], '2026-11-27T00:00:00Z')

    def test_enrichment_gives_views_per_day(self):
        flat = entry('f', views=5000, days=None)
        inst = mock.MagicMock(); inst.__enter__.return_value = inst
        inst.extract_info.side_effect = [{'entries': [flat]}, {'upload_date': '20261117', 'duration': 30, 'view_count': 5000}]
        with mock.patch('yt_dlp.YoutubeDL', mock.MagicMock(return_value=inst)):
            out = youtube_scan.scan('cats', now=NOW)
        self.assertEqual(out[0]['upload_date'], '2026-11-17')
        self.assertEqual(out[0]['views_per_day'], 500.0)
        self.assertFalse(inst.extract_info.call_args_list[1][1]['download'])

    def test_enrichment_failure_keeps_item(self):
        inst = mock.MagicMock(); inst.__enter__.return_value = inst
        inst.extract_info.side_effect = [{'entries': [entry('f', days=None)]}, RuntimeError('x')]
        with mock.patch('yt_dlp.YoutubeDL', mock.MagicMock(return_value=inst)):
            out = youtube_scan.scan('cats', now=NOW)
        self.assertEqual(len(out), 1); self.assertIsNone(out[0]['views_per_day'])

    def test_api_403_returns_empty_and_not_cached(self):
        import requests
        os.environ['YOUTUBE_API_KEY'] = 'k'
        r = mock.Mock(status_code=403); r.json.return_value = {'error': {'message': 'quota'}}
        r.raise_for_status.side_effect = requests.HTTPError('403')
        store = mock.MagicMock(); store.cached_research.return_value = None
        with mock.patch('requests.get', return_value=r):
            self.assertEqual(youtube_scan.scan('cats', now=NOW, store=store), [])
        store.save_research.assert_not_called()

    def test_api_failure_returns_empty(self):
        os.environ['YOUTUBE_API_KEY'] = 'k'
        with mock.patch('requests.get', side_effect=RuntimeError('x')):
            self.assertEqual(youtube_scan.scan('cats', now=NOW), [])


if __name__ == '__main__':
    unittest.main()
