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
    def test_workspace_disk_stays_protected_when_unmounted(self):
        """Отключённый том личных файлов не становится кандидатом на очистку."""
        with tempfile.TemporaryDirectory() as name:
            config = Path(name) / "workspace.json"
            config.write_text(json.dumps({"source":"UUID=files-uuid"}), encoding="utf-8")
            disk = {"type":"disk", "name":"sdc", "path":"/dev/sdc", "size":6*1024**4,
                    "children":[{"type":"part", "name":"sdc1", "path":"/dev/sdc1", "uuid":"files-uuid", "size":6*1024**4}]}
            with patch.object(system_setup, "WORKSPACE_STORAGE_FILE", config), patch.object(system_setup, "_lsblk_data", return_value={"blockdevices":[disk]}), patch.object(system_setup, "_system_disk_paths", return_value=set()), patch.object(system_setup, "load_storage_config", return_value={}):
                row = system_setup._disk_rows()[0]
            self.assertTrue(row["workspaceMember"])
            self.assertFalse(row["eligible"])

    def test_prepare_requires_exact_disk_and_rechecks_before_erasing(self):
        """Очистка не начинается, если выбранный диск изменился после подтверждения."""
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            row = {"path":"/dev/sdc", "size":6*1024**4, "serial":"DISK-6TB", "partitions":[],
                   "eligible":True, "sizeText":"6 TB"}
            request = root / "prepare.json"
            with patch.object(system_setup, "STATE_DIR", root), patch.object(system_setup, "WORKSPACE_STORAGE_FILE", root / "storage.json"), patch.object(system_setup, "WORKSPACE_PREPARE_FILE", request), patch.object(system_setup, "_disk_rows", return_value=[row]):
                with self.assertRaises(ValueError):
                    system_setup.queue_workspace_prepare("/dev/sdc", "/dev/sdb")
                self.assertFalse(request.exists())
                system_setup.queue_workspace_prepare("/dev/sdc", "/dev/sdc")
            changed = {**row, "size":5*1024**4}
            with patch.object(system_setup, "WORKSPACE_STORAGE_FILE", root / "storage.json"), patch.object(system_setup, "WORKSPACE_PREPARE_FILE", request), patch.object(system_setup, "LOCK_FILE", root / "lock"), patch.object(system_setup, "LOG_FILE", root / "log"), patch.object(system_setup, "ensure_state_dir"), patch.object(system_setup, "write_state"), patch.object(system_setup, "log"), patch.object(system_setup, "_disk_rows", return_value=[changed]), patch.object(system_setup.fcntl, "flock", create=True), patch.object(system_setup.fcntl, "LOCK_EX", 1, create=True), patch.object(system_setup.fcntl, "LOCK_NB", 2, create=True), patch.object(system_setup, "run") as destructive:
                self.assertEqual(system_setup.workspace_prepare_job(), 1)
                destructive.assert_not_called()
                self.assertFalse(request.exists())

    def test_inventory_shows_unmounted_disk_and_safe_mount_choice(self):
        """Видимый диск остаётся в списке, а выбрать можно только отдельный том."""
        disks = [
            {"path":"/dev/sda", "system":True, "mounted":True, "mounts":["/"], "partitions":[]},
            {"path":"/dev/sdb", "mounted":False, "mounts":[], "partitions":[]},
            {"path":"/dev/sdc", "mounted":True, "mounts":["/mnt/files"],
             "partitions":[{"path":"/dev/sdc1", "size":6*1024**4, "fstype":"ext4", "mounts":["/mnt/files"]}]},
        ]
        def mount(path):
            return {"/": ("/", "UUID=sys"), "/mnt/media": ("/mnt/media", "UUID=media"),
                    "/mnt/files": ("/mnt/files", "UUID=files")}.get(str(path).replace("\\", "/"), ("", ""))
        with patch.object(system_setup, "_workspace_mount", side_effect=mount), patch.object(system_setup, "load_storage_config", return_value={"branches":[]}):
            rows = system_setup.workspace_disk_inventory(disks, None, Path("/mnt/media"))
        self.assertEqual(rows[0]["workspaceRole"], "system")
        self.assertEqual(rows[1]["workspaceRole"], "unmounted")
        self.assertFalse(rows[1]["workspaceMounts"])
        self.assertEqual(rows[2]["workspaceMounts"][0]["mount"], "/mnt/files")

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
