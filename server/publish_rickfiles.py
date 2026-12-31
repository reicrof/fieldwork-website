"""Prepare a private static release from the Pi's RickFiles Git checkout."""
import argparse
import base64
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import subprocess

STATIC_SUFFIXES = {
    '.html', '.css', '.js', '.json', '.svg', '.webp', '.png', '.jpg', '.jpeg',
    '.gif', '.avif', '.ico', '.mp4', '.webm', '.ogg', '.mp3', '.wav', '.pdf',
    '.vtt', '.srt', '.woff', '.woff2',
}


class InlineHashes(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.active = None
        self.parts = []
        self.hashes = {'script': set(), 'style': set(), 'style_attributes': set()}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if any(name.startswith('on') for name in attrs):
            raise ValueError('Move inline event handlers to JavaScript before publishing.')
        if 'style' in attrs:
            digest = hashlib.sha256(attrs['style'].encode('utf-8')).digest()
            self.hashes['style_attributes'].add("'sha256-" + base64.b64encode(digest).decode('ascii') + "'")
        if tag in ('script', 'style') and 'src' not in attrs:
            self.active = tag
            self.parts = []

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == self.active:
            digest = hashlib.sha256(''.join(self.parts).encode('utf-8')).digest()
            self.hashes[tag].add("'sha256-" + base64.b64encode(digest).decode('ascii') + "'")
            self.active = None
            self.parts = []


def prepare(source, release):
    source = source.resolve(strict=True)
    release = release.absolute()
    command = ['git', '--no-optional-locks', '-c', f'safe.directory={source}', '-C', str(source)]
    tracked = subprocess.check_output([*command, 'ls-files', '-z']).decode('utf-8').split('\0')
    files = []
    for name in filter(None, tracked):
        relative = Path(name)
        if any(part.startswith('.') for part in relative.parts) or relative.suffix.lower() not in STATIC_SUFFIXES:
            continue
        path = source / relative
        if path.is_symlink() or not path.resolve().is_relative_to(source):
            raise ValueError(f'Refusing linked file outside the static checkout: {name}')
        if any(parent.is_symlink() for parent in path.parents if parent != source and source in parent.parents):
            raise ValueError(f'Refusing symlinked directory: {name}')
        if not path.is_file():
            raise ValueError(f'Missing tracked static file: {name}')
        files.append(relative)
    if Path('index.html') not in files:
        raise ValueError('The checkout must contain a tracked index.html.')

    hashes = {'script': set(), 'style': set(), 'style_attributes': set()}
    for name in files:
        if name.suffix.lower() == '.html':
            parser = InlineHashes()
            # Browsers normalize CRLF/CR to LF before applying CSP hashes.
            parser.feed((source / name).read_text(encoding='utf-8'))
            parser.close()
            for kind in hashes:
                hashes[kind].update(parser.hashes[kind])
    policy = (
        "default-src 'none'; img-src 'self'; media-src 'self'; font-src 'self'; "
        "style-src 'self' " + ' '.join(sorted(hashes['style'])) + "; "
        "script-src 'self' " + ' '.join(sorted(hashes['script'])) + "; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    if hashes['style_attributes']:
        policy += "; style-src-attr 'unsafe-hashes' " + ' '.join(sorted(hashes['style_attributes']))

    release.mkdir(parents=True, exist_ok=False)
    site = release / 'site'
    site.mkdir()
    manifest = {}
    for name in files:
        target = site / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target)
        manifest[str(name)] = hashlib.sha256(target.read_bytes()).hexdigest()
    template = Path(__file__).with_name('rickfiles.caddy.template').read_text()
    config = template.replace('__STORYBOARD_CSP__', policy).replace('__STORYBOARD_ROOT__', json.dumps(str(site)))
    (release / 'rickfiles.caddy').write_text(config)
    (release / 'manifest.json').write_text(json.dumps({
        'source_revision': subprocess.check_output([*command, 'rev-parse', 'HEAD'], text=True).strip(),
        'source_has_changes': bool(subprocess.check_output([*command, 'status', '--porcelain'])),
        'files': manifest,
    }, indent=2) + '\n')
    return release


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('release', type=Path)
    args = parser.parse_args()
    result = prepare(args.source, args.release)
    print(f'Prepared private static release: {result}')
