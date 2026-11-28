from __future__ import annotations

import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from rag.build import DOCUMENT_SPECS
from tools.fetch_task_materials import (
    MaterialsError,
    install_archive,
    resolve_download_url,
)


class FetchTaskMaterialsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.root = Path(self.temporary.name) / "project"
        self.root.mkdir()
        self.archive = Path(self.temporary.name) / "materials.zip"

    def tearDown(self):
        self.temporary.cleanup()

    def make_archive(self):
        nested_archive = Path(self.temporary.name) / "mock.zip"
        with zipfile.ZipFile(nested_archive, "w") as bundle:
            bundle.writestr("mock/data/vehicles.json", '{"vehicles": []}')
            bundle.writestr("mock/data/fault_types.json", '{"faults": []}')
        with zipfile.ZipFile(self.archive, "w") as bundle:
            for spec in DOCUMENT_SPECS:
                bundle.writestr(f"manuals/{spec.filename}", spec.filename)
            bundle.write(nested_archive, "mock.zip")

    def test_installs_manuals_and_mock_data(self):
        self.make_archive()

        installed = install_archive(self.archive, self.root)

        self.assertEqual(len(installed), 9)
        for spec in DOCUMENT_SPECS:
            target = self.root / "data" / "manuals" / spec.filename
            self.assertEqual(target.read_text(encoding="utf-8"), spec.filename)
        self.assertEqual(
            (self.root / "data" / "vehicles.json").read_bytes(),
            (self.root / "stubs" / "data" / "vehicles.json").read_bytes(),
        )
        self.assertTrue((self.root / "stubs" / "data" / "fault_types.json").is_file())

    def test_rejects_duplicate_mock_data_before_installation(self):
        self.make_archive()
        with zipfile.ZipFile(self.archive, "a") as bundle:
            bundle.writestr("copy/vehicles.json", "{}")

        with self.assertRaises(MaterialsError):
            install_archive(self.archive, self.root)

        self.assertFalse((self.root / "data" / "manuals").exists())

    def test_rejects_path_traversal(self):
        with zipfile.ZipFile(self.archive, "w") as bundle:
            bundle.writestr("../outside.pdf", "forbidden")

        with self.assertRaises(MaterialsError):
            install_archive(self.archive, self.root)

    def test_direct_download_url_does_not_use_resolver_api(self):
        url = "https://storage.example.test/materials.zip"
        self.assertEqual(resolve_download_url(url), url)


if __name__ == "__main__":
    unittest.main()
