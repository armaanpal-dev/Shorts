import unittest
from service.gateway import namespace


class NamespaceTests(unittest.TestCase):
    def test_browser_paths_regexes_and_media_are_namespaced(self):
        value = 'fetch("/api/jobs"); const video=`/media/${id}/clip.mp4`; const route=/^\\/app\\/creators/;'
        result = namespace(value, html=True)
        self.assertIn('fetch("/studio/api/jobs")', result)
        self.assertIn('`/studio/media/', result)
        self.assertIn('/^\\/studio\\/app\\/creators/', result)

    def test_external_and_protocol_relative_urls_are_unchanged(self):
        value = 'href="https://example.com/api/test"; src="//example.com/app"; href="/studio/app"'
        self.assertEqual(namespace(value, html=True), value)

    def test_root_navigation_is_scoped_and_research_link_is_expanded(self):
        value = '<a href="/">Home</a><a href="{{SHORTLIST_RESEARCH_URL}}">Research</a>'
        result = namespace(value, html=True)
        self.assertIn('href="/studio/"', result)
        self.assertNotIn('{{SHORTLIST_RESEARCH_URL}}', result)


if __name__ == '__main__':
    unittest.main()
