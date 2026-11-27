import unittest
from unittest.mock import patch

import engine
from service import llm
from service.moments import clean_moment, windows


class MomentTests(unittest.TestCase):
    def setUp(self):
        self.segments = [{'start': i*5, 'end': (i+1)*5, 'text': f'A real passage with setup and payoff number {i}.'} for i in range(140)]
        self.factors = {'hook': 20, 'payoff': 25, 'coherence': 25, 'audience_fit': 10}

    def moment(self, a, b):
        return {'start_id': a, 'end_id': b, 'factors': self.factors, 'reason': 'Specific source payoff.'}

    def test_discovery_can_find_passages_that_rules_would_have_excluded(self):
        def completion(prompt, data, **kwargs):
            if 'transcript' in data:
                ids = {s['id'] for s in data['transcript']}
                return {'moments': [self.moment(20, 23)] if 20 in ids else []}
            return {'ranked_ids': [0]}
        with patch('engine.select_clips', side_effect=AssertionError('AI must read the transcript directly')), patch('service.llm.complete', side_effect=completion):
            clips = llm.research_clips(self.segments, 'Source', 2, 15, 30, {'audience': 'Beginners'})
        self.assertEqual([(c['start'], c['end']) for c in clips], [(100, 120)])
        self.assertIn('global comparison', clips[0]['analysis']['basis'])

    def test_invented_ids_foreign_windows_bad_lengths_and_nonfinite_scores_are_rejected(self):
        allowed = set(range(10))
        for bad in [self.moment(-1, 3), self.moment(1, 999), self.moment(20, 23), self.moment(1, 1), self.moment(1, 9),
                    {**self.moment(1, 4), 'factors': {**self.factors, 'hook': float('nan')}}]:
            self.assertIsNone(clean_moment(bad, self.segments, allowed, 15, 30))

    def test_window_overlap_preserves_full_clip_at_each_boundary(self):
        chunks = list(windows(self.segments, 60))
        self.assertGreater(len(chunks), 1)
        for a, b in zip(chunks, chunks[1:]):
            self.assertGreaterEqual(a[-1][1]['end'] - b[0][1]['start'], 60)

    def test_global_comparison_chooses_late_moment_and_removes_overlap(self):
        calls = []
        def completion(prompt, data, **kwargs):
            calls.append(data)
            if 'transcript' in data:
                ids = {s['id'] for s in data['transcript']}
                return {'moments': [self.moment(a, a+3) for a in (0, 2, 100) if a in ids and a+3 in ids]}
            return {'ranked_ids': [2, 0, 1, 999]}
        with patch('service.llm.complete', side_effect=completion):
            clips = llm.research_clips(self.segments, 'Source', 3, 15, 30)
        self.assertEqual(clips[0]['start'], 500)
        self.assertEqual(len(clips), 2)
        self.assertTrue(any('candidates' in c for c in calls))

    def test_partial_failed_window_does_not_claim_full_coverage(self):
        with patch('service.llm.complete', side_effect=[{'moments': [self.moment(0, 3)]}, llm.AIError('Quota reached')]):
            with self.assertRaises(llm.AIError):
                llm.research_clips(self.segments, 'Source', 2, 15, 30)

    def test_metadata_cannot_influence_rule_based_selection(self):
        first = engine.select_clips(self.segments[:12], 'Source', 2, 15, 25)
        with patch('engine.draft_metadata', return_value={'title': 'x', 'caption': '', 'description': '', 'tags': [], 'hashtags': []}):
            second = engine.select_clips(self.segments[:12], 'Source', 2, 15, 25)
        self.assertEqual([(c['start'],c['end']) for c in first], [(c['start'],c['end']) for c in second])


if __name__ == '__main__':
    unittest.main()
