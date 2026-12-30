#!/usr/bin/env python3
"""Tests for storebuild.py, no network. python -I thunderstore/storebuild.test.py"""
import importlib.util
import io
import json
import pathlib
import unittest
import zipfile

spec = importlib.util.spec_from_file_location("storebuild", pathlib.Path(__file__).with_name("storebuild.py"))
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)


def package(**files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(name.replace("__", "."), data)
    return out.getvalue()


class Version(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(store.package_version("1.2.3", None), "1.2.3")
        self.assertEqual(store.package_version("1.2.3", "1.2.1"), "1.2.3")
        self.assertEqual(store.package_version("1.2.3", "1.2.3"), "1.2.4")
        self.assertIsNone(store.package_version("1.2.3", "1.2.4"))
        with self.assertRaises(ValueError):
            store.package_version("1.2.3", "1.3.0")


class Plan(unittest.TestCase):
    def test_reads_the_release_workflow(self):
        ref = "a" * 40
        plan = store.release_plan(f"""
          repository: ${{{{ github.repository_owner }}}}/ScheduleOne-Workspace
          ref: {ref}
          # dotnet build Old.csproj --configuration Release
          run: dotnet build X.csproj --configuration Debug -f net6.0
          run: dotnet build X.csproj --configuration Release -f net6.0 /p:WorkspaceLibPath="${{{{ github.workspace }}}}/Workspace/lib/il2cpp" /p:BuildEditor=false
          run: dotnet build X.csproj --configuration Release /p:StoreBuild=thunderstore
        """)
        self.assertEqual(plan, {"projects": ["X.csproj"], "lib": "lib/il2cpp", "workspace_ref": ref, "stash": False,
                                "args": ["-f", "net6.0", "/p:BuildEditor=false"]})
        with self.assertRaises(ValueError):
            store.release_plan("nothing")


class Package(unittest.TestCase):
    def test_the_update_check_is_found(self):
        self.assertEqual(store.problems(package(A__dll=b"clean")), [])
        self.assertTrue(store.problems(package(A__dll=b"..MelonLoaderCheck..")))
        self.assertTrue(store.problems(package(A__dll="DooDesch-Nudge/1.0".encode("utf-16-le"))))
        self.assertTrue(store.problems(package(README__md=b"no dll")))

    def test_repackage_swaps_dll_and_version_and_drops_the_badge(self):
        src = package(A__dll=b"old", Other__dll=b"third party", manifest__json=json.dumps({"version_number": "1.0.0"}),
                      README__md="# A\n[![MLVScan](x)](y)\ntext\n")
        with zipfile.ZipFile(io.BytesIO(store.repackage(src, {"A.dll": b"new"}, "1.0.1"))) as z:
            self.assertEqual(z.read("A.dll"), b"new")
            self.assertEqual(z.read("Other.dll"), b"third party")
            self.assertEqual(json.loads(z.read("manifest.json"))["version_number"], "1.0.1")
            self.assertEqual(z.read("README.md"), b"# A\ntext\n")
        with self.assertRaises(ValueError):
            store.repackage(src, {"Missing.dll": b""}, "1.0.1")


if __name__ == "__main__":
    unittest.main()
