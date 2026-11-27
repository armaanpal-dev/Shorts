import unittest
from unittest import mock

import requests

from service import handles


class NormalizeTests(unittest.TestCase):
    def test_strips_at_and_lowercases(self):
        self.assertEqual(handles.normalize('@My.Channel'), 'my.channel')

    def test_too_short_is_invalid(self):
        self.assertIsNone(handles.normalize('ab'))

    def test_too_long_is_invalid(self):
        self.assertIsNone(handles.normalize('a' * 31))
        self.assertEqual(handles.normalize('a' * 30), 'a' * 30)

    def test_disallowed_characters_are_invalid(self):
        self.assertIsNone(handles.normalize('bad handle!'))

    def test_leading_or_trailing_dot_is_invalid(self):
        self.assertIsNone(handles.normalize('.abc'))
        self.assertIsNone(handles.normalize('abc.'))

    def test_leading_or_trailing_dash_is_allowed(self):
        self.assertEqual(handles.normalize('-abc_'), '-abc_')

    def test_trailing_newline_is_invalid(self):
        self.assertIsNone(handles.normalize('abc\n'))

    def test_non_string_is_invalid(self):
        self.assertIsNone(handles.normalize(None))


def fake_response(status):
    resp = mock.MagicMock()
    resp.status_code = status
    return resp


class CheckTests(unittest.TestCase):
    def test_404_means_appears_free(self):
        with mock.patch('service.handles.requests.get', return_value=fake_response(404)) as get:
            result = handles.check('@My.Channel')
        self.assertEqual(result, {'handle': 'my.channel', 'status': 'appears_free'})
        get.assert_called_once_with('https://www.youtube.com/@my.channel', timeout=6, allow_redirects=False)

    def test_200_means_taken(self):
        with mock.patch('service.handles.requests.get', return_value=fake_response(200)):
            self.assertEqual(handles.check('my.channel')['status'], 'taken')

    def test_other_status_means_unknown(self):
        with mock.patch('service.handles.requests.get', return_value=fake_response(302)):
            self.assertEqual(handles.check('my.channel')['status'], 'unknown')

    def test_timeout_means_unknown(self):
        with mock.patch('service.handles.requests.get', side_effect=requests.Timeout('slow')):
            self.assertEqual(handles.check('my.channel')['status'], 'unknown')

    def test_any_exception_means_unknown(self):
        with mock.patch('service.handles.requests.get', side_effect=OSError('offline')):
            self.assertEqual(handles.check('my.channel')['status'], 'unknown')

    def test_invalid_handle_is_unknown_without_network(self):
        with mock.patch('service.handles.requests.get') as get:
            result = handles.check('bad handle!')
        self.assertEqual(result['status'], 'unknown')
        get.assert_not_called()


if __name__ == '__main__':
    unittest.main()
