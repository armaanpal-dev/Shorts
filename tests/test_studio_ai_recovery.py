import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'vendor' / 'peakcut'))
from studio import ai, brain


class AIRecoveryTests(unittest.TestCase):
    def test_failed_provider_is_not_retried_by_each_processing_stage(self):
        with patch.object(brain.config, 'ai_ready', return_value=True), \
             patch.object(ai, 'provider', return_value='groq'), \
             patch.object(ai, 'models', return_value=['unavailable']), \
             patch.object(ai, 'call', side_effect=RuntimeError('temporary provider failure')) as call, \
             patch.dict(ai.problem, text='', at=0):
            with self.assertRaises(RuntimeError):
                brain.ask_ai('Find moments')
            with self.assertRaises(RuntimeError):
                brain.ask_ai('Compare moments')
            self.assertEqual(call.call_count, 1)

    def test_provider_is_retried_after_backoff_and_recovers(self):
        with patch.object(brain.config, 'ai_ready', return_value=True), \
             patch.object(ai, 'provider', return_value='groq'), \
             patch.object(ai, 'models', return_value=['recovered']), \
             patch.object(ai, 'call', return_value=([], 0, 0)) as call, \
             patch.object(brain.usage, 'record'), \
             patch.dict(ai.problem, text='Previous failure', at=time.time()-121):
            self.assertEqual(brain.ask_ai('Find moments'), ([], 'recovered', 0))
            call.assert_called_once()
            self.assertEqual(ai.problem['at'], 0)


if __name__ == '__main__':
    unittest.main()
