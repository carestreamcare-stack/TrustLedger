# SPDX-License-Identifier: MPL-2.0
import unittest
from unittest.mock import patch
from foundation_rebuild.backend import SCHEMA_VERSION
from foundation_rebuild.runtime_paths import BUILD_ID, VERSION
from foundation_rebuild import glossary as glossary_module
from foundation_rebuild.glossary import Glossary
from pathlib import Path
from tempfile import TemporaryDirectory


class ReleaseSmokeTests(unittest.TestCase):
    def test_frozen_release_identity(self):
        self.assertEqual(SCHEMA_VERSION, 19)
        self.assertEqual(VERSION, '1.0.0')
        self.assertEqual(BUILD_ID, 'TRUSTLEDGER-1.0.0-RC2-20261210-R2')

    def test_reference_glossary_loads_without_creating_an_overlay(self):
        with TemporaryDirectory() as folder:
            glossary = Glossary(Path(folder))
            self.assertIsInstance(glossary.search('trust'), list)
            self.assertFalse(glossary.path.exists())

    def test_macos_bundle_resolves_internal_glossary_link_only(self):
        with TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            contents = base / 'TrustLedger.app/Contents'
            frameworks = contents / 'Frameworks'
            frameworks.mkdir(parents=True)
            resources = contents / 'Resources/resources'
            (resources / 'glossary').mkdir(parents=True)
            outside = base / 'outside'
            outside.mkdir()
            link = frameworks / 'resources'
            try:
                link.symlink_to(resources, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f'Symbolic links are unavailable: {exc}')
            with (patch.object(glossary_module.sys, 'platform', 'darwin'),
                  patch.object(glossary_module.sys, 'frozen', True, create=True),
                  patch.object(glossary_module.sys, '_MEIPASS', str(frameworks), create=True)):
                self.assertEqual(glossary_module.reference_path(),
                                 resources / 'glossary/glossary_reference.json')
                link.unlink()
                link.symlink_to(outside, target_is_directory=True)
                with self.assertRaisesRegex(ValueError, 'outside the application'):
                    glossary_module.reference_path()
