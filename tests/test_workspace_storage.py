"""Проверки разделения томов MediaHUB и личного пространства."""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

if os.name == "nt":
    sys.modules.setdefault("fcntl", types.ModuleType("fcntl"))
import system_setup


class WorkspaceStorageTests(unittest.TestCase):
    def test_missing_or_changed_volume_stays_unavailable(self):
        """Подмена источника или маркера не даёт готового файлового тома."""
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            marker = root / ".mediahub-workspace"
            marker.write_text("expected", encoding="utf-8")
            cfg = root / "config.json"
            cfg.write_text(json.dumps({"root":str(root), "mount":str(root), "source":"/dev/files", "marker":"expected"}), encoding="utf-8")
            source = "/dev/files"
            def mount(path):
                return (str(root), source) if path == root else ("/", "/dev/media")
            with patch.object(system_setup, "WORKSPACE_STORAGE_FILE", cfg), patch.object(system_setup, "_disk_rows", return_value=[]), patch.object(system_setup, "media_root", return_value=Path("/mnt/media")):
                with patch.object(system_setup, "_workspace_mount", side_effect=mount):
                    self.assertTrue(system_setup.workspace_storage_status()["ready"])
                    source = "/dev/other"
                    self.assertFalse(system_setup.workspace_storage_status()["ready"])
                    source = "/dev/files"
                    marker.write_text("other", encoding="utf-8")
                    self.assertFalse(system_setup.workspace_storage_status()["ready"])

    def test_relative_path_is_rejected(self):
        """Относительный путь не может стать корнем личных файлов."""
        with self.assertRaises(ValueError):
            system_setup.configure_workspace_storage("workspace")


if __name__ == "__main__":
    unittest.main()
