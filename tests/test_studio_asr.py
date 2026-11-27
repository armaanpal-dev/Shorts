import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock

import numpy as np


class StudioASRTests(unittest.TestCase):
    def test_pcm_is_normalized_and_word_timestamps_are_preserved(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'vendor' / 'peakcut'))
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'PEAKCUT_DATA':temporary}):
            from studio import transcribe
            model = MagicMock()
            model.transcribe.return_value = (iter([SimpleNamespace(end=1,
                words=[SimpleNamespace(word=' Hello',start=0.1,end=0.8)])]), None)
            with patch.object(transcribe, '_whisper_model', model):
                words = transcribe._whisper_words(np.array([-32768,0,16384], dtype=np.int16))
            np.testing.assert_array_equal(model.transcribe.call_args.args[0], [-1,0,.5])
            self.assertTrue(model.transcribe.call_args.kwargs['word_timestamps'])
            self.assertEqual(words, [{'w':'Hello','s':0.1,'e':0.8}])


if __name__ == '__main__':
    unittest.main()
