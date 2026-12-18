# SPDX-License-Identifier: MPL-2.0
import unittest
from foundation_rebuild.backend import SCHEMA_VERSION
from foundation_rebuild.runtime_paths import BUILD_ID, VERSION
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
