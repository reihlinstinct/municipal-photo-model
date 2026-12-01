"""Static synthetic checks only: importing templates would run private work."""
import ast
import hashlib
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'scripts' / 'kaggle_archive'


class ArchiveTests(unittest.TestCase):
    def test_all_sources_parse_without_execution(self):
        files = list(ARCHIVE.glob('*.py'))
        self.assertEqual(len(files), 8)
        for path in files:
            with self.subTest(path=path.name):
                ast.parse(path.read_text())
                self.assertLessEqual(len(path.read_text().splitlines()), 400)

    def test_no_private_bindings_or_metadata(self):
        self.assertFalse(list(ARCHIVE.glob('*.json')))
        for path in ARCHIVE.glob('*.py'):
            text = path.read_text()
            self.assertNotIn('reihlinstinct/', text)
            self.assertNotRegex(text, r'\bmunicipal-ai-\w+')
            self.assertNotRegex(text, r'(?<![0-9])[0-9]{7,}(?![0-9])')

    def test_binding_checks_fail_closed_by_syntax(self):
        for path in ARCHIVE.glob('*.py'):
            if path.name.endswith('-worker.py'):
                continue
            text = path.read_text()
            key = ('MUNICIPAL_CHECKPOINT_SHA256' if 'eval' in path.name
                   else 'MUNICIPAL_CANDIDATE_MANIFEST_SHA256')
            self.assertIn("os.environ['" + key + "']", text)
            self.assertNotIn('os.environ.get(\'' + key, text)

    def test_extracted_worker_hashes_match(self):
        for path in ARCHIVE.glob('*-worker.py'):
            template = ARCHIVE / path.name.replace('-worker.py', '.py')
            tree = ast.parse(template.read_text())
            assignments = [n for n in ast.walk(tree)
                           if isinstance(n, ast.Assign)
                           and any(isinstance(t, ast.Name)
                                   and t.id == 'expected_runtime'
                                   for t in n.targets)]
            self.assertEqual(len(assignments), 1)
            expected = ast.literal_eval(assignments[0].value)
            self.assertEqual(expected['training_worker.py'],
                             hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertIn(path.name, template.read_text())

    def test_runtime_limits_and_no_push(self):
        for path in ARCHIVE.glob('*.py'):
            text = path.read_text()
            self.assertNotIn('kaggle kernels push', text)
            self.assertNotIn('requests.post', text)
            if not path.name.endswith('-worker.py') and 'eval' not in path.name:
                self.assertIn('timeout=2760', text)
                self.assertIn('CANDIDATE_PREPARE_ONLY', text)
                self.assertIn('SHA cross-split leakage', text)
            if 'eval' in path.name:
                self.assertIn('signal.alarm(600)', text)
                self.assertIn('weights_only=True', text)




class SafeDirTests(unittest.TestCase):
    def load(self, name):
        import os
        import shutil
        import tempfile
        from pathlib import Path
        text = (ARCHIVE / name).read_text()
        tree = ast.parse(text)
        keep = [n for n in tree.body
                if (isinstance(n, ast.FunctionDef) and n.name in {'safe_dir', 'clear_root'})
                or (isinstance(n, ast.Assign) and any(getattr(x, 'id', '') == 'MARKER' for x in n.targets))]
        ns = {'os': os, 'shutil': shutil, 'Path': Path, '__file__': str(ARCHIVE / name),
              'input_roots': lambda: [Path('/kaggle/input')]}
        exec(compile(ast.Module(body=keep, type_ignores=[]), name, 'exec'), ns)
        return ns, tempfile

    def test_rejections_and_marker(self):
        import os
        from pathlib import Path
        ns, tempfile = self.load('municipal-source-balanced-v19.py')
        self.addCleanup(os.environ.pop, 'SAFE_DIR_TEST', None)
        safe = ns['safe_dir']
        bad = ['', '.', '/', '/kaggle/working', '/etc/ssh', '/tmp', '/kaggle/input/x',
               '/kaggle/working/../etc/x', str(Path.home())]
        for value in bad:
            os.environ['SAFE_DIR_TEST'] = value
            if value == '':
                self.assertEqual(safe('SAFE_DIR_TEST', '/kaggle/working/train-root'),
                                 Path('/kaggle/working/train-root').resolve())
                continue
            with self.assertRaises(ValueError, msg=value):
                safe('SAFE_DIR_TEST', '/kaggle/working/train-root')
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            root = Path(tmp) / 'root'
            root.mkdir()
            (root / 'keep.txt').write_text('x')
            with self.assertRaises(ValueError):
                ns['clear_root'](root)
            (root / ns['MARKER']).write_text('m')
            ns['clear_root'](root)
            self.assertTrue((root / ns['MARKER']).exists())
            self.assertFalse((root / 'keep.txt').exists())
        os.environ.pop('SAFE_DIR_TEST', None)


if __name__ == '__main__':
    unittest.main()
