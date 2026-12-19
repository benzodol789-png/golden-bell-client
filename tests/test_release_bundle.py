"""Verify the downloadable bundle without building or uploading a release."""
import ast
import os
from pathlib import Path
import tempfile
import unittest
import zipfile


class ReleaseBundleTests(unittest.TestCase):
    def test_stable_bundle_contains_only_current_executables_and_server(self):
        source = Path(__file__).resolve().parents[1] / "release.py"
        nodes = ast.parse(source.read_text(encoding="utf-8-sig")).body
        start = next(i for i, node in enumerate(nodes) if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == "bundle" for target in node.targets))
        end = next(i for i in range(start, len(nodes)) if isinstance(nodes[i], ast.Expr)
                   and ast.unparse(nodes[i]) == "uploads.append(bundle)")
        code = compile(ast.Module(body=nodes[start:end + 1], type_ignores=[]), str(source), "exec")
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            files = {"golden-bell-admin.exe": b"current admin", "golden-bell-employee.exe": b"current employee"}
            for name, content in files.items():
                (folder / name).write_bytes(content)
            (folder / "private.session").write_bytes(b"must not ship")
            uploads = [str(folder / name) for name in files]
            exec(code, {"os": os, "zipfile": zipfile, "OUT": directory, "uploads": uploads})
            self.assertEqual([Path(path).name for path in uploads], [*files, "golden-bell.zip"])
            with zipfile.ZipFile(uploads[-1]) as archive:
                self.assertEqual(archive.namelist(), [*files, "server.txt"])
                for name, content in files.items():
                    self.assertEqual(archive.read(name), content)
                self.assertEqual(archive.read("server.txt"), b"https://goldenbell.jed89.com\n")


if __name__ == "__main__":
    unittest.main()
