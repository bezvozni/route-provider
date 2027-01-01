"""D-158: every downloaded executable ships pinned license/source distribution notices."""
import hashlib
import json
import unittest

from tests.support import ROOT


class DistributionTests(unittest.TestCase):
    def test_downloaded_executables_keep_their_pins_and_license_notices(self):
        manifest = json.loads((ROOT / 'third_party/manifest.json').read_text(encoding='utf-8'))
        self.assertEqual({item['name'] for item in manifest['executables']},
                         {'opera-proxy', 'psiphon', 'wireproxy', 'usque'})
        for item in manifest['executables']:
            with self.subTest(name=item['name']):
                license_bytes = (ROOT / item['license_file']).read_bytes()
                self.assertEqual(hashlib.sha256(license_bytes).hexdigest(), item['license_sha256'])
                self.assertGreater(len(license_bytes), 200)
                docker = (ROOT / item['dockerfile']).read_text(encoding='utf-8')
                self.assertIn(item['binary_url'], docker)
                self.assertIn(item['binary_sha256'], docker)
                self.assertIn('COPY third_party/* /usr/share/doc/route-provider/', docker)
                self.assertTrue(item['source_url'].startswith('https://github.com/'))
        self.assertIn('!third_party/*', (ROOT / '.dockerignore').read_text(encoding='utf-8'))

    def test_psiphon_delivers_exact_corresponding_source_in_the_image(self):
        manifest = json.loads((ROOT / 'third_party/manifest.json').read_text(encoding='utf-8'))
        item = next(item for item in manifest['executables'] if item['name'] == 'psiphon')
        self.assertEqual(item['source_commit'], '97c7eb11de4e7f5ebb3cfe7ee4c823764ca6aa21')
        self.assertEqual(item['license'], 'GPL-3.0')
        docker = (ROOT / item['dockerfile']).read_text(encoding='utf-8')
        self.assertIn(item['source_archive_url'], docker)
        self.assertIn(item['source_archive_sha256'], docker)
        self.assertIn('/usr/share/doc/route-provider/psiphon-source.tar.gz', docker)
