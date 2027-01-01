"""Проверки путей и доступов Workspace без запуска сервера на Windows."""
import ast
import sqlite3
import tempfile
import unittest
import unicodedata
from pathlib import Path


class HTTPException(Exception):
    """Минимальная ошибка API для проверки изолированных функций."""

    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code


source = Path(__file__).resolve().parents[1] / "app.py"
tree = ast.parse(source.read_text(encoding="utf-8"))
names = {"workspace_area", "workspace_relative", "workspace_file", "workspace_permission"}
functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
scope = {"HTTPException": HTTPException, "Path": Path, "unicodedata": unicodedata, "WORKSPACE_AREAS": {"files", "photos", "videos"}}
exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), scope)


class WorkspaceAccessTests(unittest.TestCase):
    def test_paths_stay_inside_user_area(self):
        """Относительный путь не проходит через родителя или служебный каталог."""
        normalize = scope["workspace_relative"]
        for value in ("../secret", "folder//file", "folder\\file", ".git/config", "file:stream", "name."):
            with self.subTest(value=value), self.assertRaises(HTTPException):
                normalize(value)
        self.assertEqual(normalize("папка/файл.txt"), "папка/файл.txt")

    def test_share_inherits_only_within_folder(self):
        """Получатель видит вложенные файлы, но не соседнюю папку."""
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.execute("create table workspace_shares(owner_id integer,recipient_id integer,area text,path text,mode text)")
        con.execute("insert into workspace_shares values(1,2,'files','Проект','view')")
        permission = scope["workspace_permission"]
        self.assertEqual(permission(con, 1, "files", "Проект/документ.txt", 2), "view")
        self.assertEqual(permission(con, 1, "files", "Проекты/секрет.txt", 2), "")
        self.assertEqual(permission(con, 1, "photos", "Проект/фото.jpg", 2), "")
        self.assertEqual(permission(con, 1, "files", "Проекты/секрет.txt", 1), "edit")

    def test_symlink_cannot_escape_area(self):
        """Ссылка внутри личной папки не выводит запрос за пределы тома."""
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            base = scope["workspace_file"](root, 1, "files", "", True)
            outside = root / "outside"
            outside.mkdir()
            try:
                (base / "shortcut").symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("Создание ссылок запрещено системой")
            with self.assertRaises(HTTPException):
                scope["workspace_file"](root, 1, "files", "shortcut/data.txt")


if __name__ == "__main__":
    unittest.main()
