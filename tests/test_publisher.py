"""Regression checks for exact CSP authorization of storyboard inline styles."""
import base64
import hashlib
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('rickfiles_publisher', Path(__file__).resolve().parents[1] / 'server/publish_rickfiles.py')
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)


class PublisherTests(unittest.TestCase):
    def test_style_attribute_hash_uses_decoded_value(self):
        parser = publisher.InlineHashes()
        parser.feed('<input style="font-family: &quot;Example&quot;">')
        expected = base64.b64encode(hashlib.sha256(b'font-family: "Example"').digest()).decode()
        self.assertEqual(parser.hashes['style_attributes'], {"'sha256-" + expected + "'"})

    def test_event_handlers_still_require_separate_script(self):
        with self.assertRaisesRegex(ValueError, 'event handlers'):
            publisher.InlineHashes().feed('<button onclick="return false">Example</button>')

    def test_release_preserves_html_and_excludes_notes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'source'
            source.mkdir()
            html = b'<style>body { margin: 0 }</style>\r\n<input style="flex:0 1 150px"><script>document.title="Example";</script>'
            (source / 'index.html').write_bytes(html)
            (source / 'README.md').write_text('Private deployment notes')
            def git(*args):
                subprocess.run(['git', '-C', str(source), *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            git('init', '--initial-branch=main')
            git('config', 'user.name', 'Test author')
            git('config', 'user.email', 'test@example.invalid')
            git('add', '.')
            git('commit', '-m', 'Fixture')
            release = publisher.prepare(source, root / 'release')
            self.assertEqual((release / 'site/index.html').read_bytes(), html)
            self.assertEqual([p.name for p in (release / 'site').iterdir()], ['index.html'])
            config = (release / 'rickfiles.caddy').read_text()
            expected = base64.b64encode(hashlib.sha256(b'flex:0 1 150px').digest()).decode()
            self.assertIn("style-src-attr 'unsafe-hashes' 'sha256-" + expected + "'", config)
            self.assertNotIn("'unsafe-inline'", config)


if __name__ == '__main__':
    unittest.main()
