import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import engine

class EngineTest(unittest.TestCase):
    def test_audio_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'input.wav'
            engine.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=440:duration=3',str(source)])
            real_run = engine.run
            def fake_run(args, timeout=900):
                if args[0] == 'pymusiclooper':
                    output = Path(args[args.index('--output-dir')+1]) / 'extended.wav'
                    target = args[args.index('--extended-length')+1]
                    return real_run(['ffmpeg','-v','error','-f','lavfi','-i',f'sine=frequency=440:duration={target}','-ac','2',str(output)])
                return real_run(args, timeout)
            with patch('engine.run', side_effect=fake_run):
                out, original, actual = engine.remix(source, root, 6.25, 'exact', 'wav', 1, False, lambda _: None)
            self.assertTrue(out.exists())
            self.assertAlmostEqual(original, 3, places=2)
            self.assertAlmostEqual(actual, 6.25, places=3)
            with self.assertRaises(ValueError):
                engine.remix(source, root, 2, 'exact', 'wav', 1, False, lambda _: None)

if __name__ == '__main__': unittest.main()
