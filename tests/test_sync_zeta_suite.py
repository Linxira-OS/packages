#!/usr/bin/env python3
"""Regression tests for the linxira-zeta meta package sync."""

import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "sync-zeta-suite.py"
SPEC = importlib.util.spec_from_file_location("sync_zeta_suite", SCRIPT)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

SUITE = """\
pkgname=linxira-zeta
pkgver=1.5.21
pkgrel=2
depends=(
  'linxira-zeta-c-bin>=1.5.21'
  'linxira-zeta-ide>=1.5.20'
  'linxira-zeta-terminal>=1.5.21'
)
"""


def component(name: str, version: str) -> str:
    return f"pkgname={name}\npkgver={version}\npkgrel=1\n"


class SuiteSyncTests(unittest.TestCase):
    def test_repository_suite_is_current(self):
        result = MOD.sync_suite(ROOT)
        self.assertEqual("ok", result["status"], result)

    def test_auto_bump_invokes_component_and_suite_sync(self):
        workflow = (ROOT / ".github" / "workflows" / "auto-bump.yml").read_text()
        self.assertIn("scripts/sync-upstream.py --write", workflow)
        self.assertIn("scripts/sync-zeta-suite.py --write", workflow)

    def make_root(self, c_bin="1.5.21", ide="1.5.20", terminal="1.5.21", suite=SUITE):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = pathlib.Path(directory.name)
        for name, version in (
            ("linxira-zeta-c-bin", c_bin),
            ("linxira-zeta-ide", ide),
            ("linxira-zeta-terminal", terminal),
        ):
            path = root / "packages" / name
            path.mkdir(parents=True)
            (path / "PKGBUILD").write_text(component(name, version), encoding="utf-8")
        path = root / "packages" / "linxira-zeta"
        path.mkdir(parents=True)
        (path / "PKGBUILD").write_text(suite, encoding="utf-8")
        return root

    def test_bumps_suite_version_and_component_floor(self):
        root = self.make_root(c_bin="1.5.22", terminal="1.5.23")
        result = MOD.sync_suite(root, write=True)
        text = (root / "packages" / "linxira-zeta" / "PKGBUILD").read_text()

        self.assertEqual("bump", result["status"])
        self.assertEqual("1.5.23", result["newPkgver"])
        self.assertEqual("1", result["newPkgrel"])
        self.assertIn("pkgver=1.5.23\n", text)
        self.assertIn("pkgrel=1\n", text)
        self.assertIn("'linxira-zeta-terminal=1.5.23'", text)
        self.assertIn("'linxira-zeta-c-bin=1.5.22'", text)

    def test_identical_components_are_ok_and_not_rewritten(self):
        suite = (
            SUITE.replace("pkgver=1.5.21", "pkgver=1.5.23")
            .replace("pkgrel=2", "pkgrel=1")
            .replace("linxira-zeta-c-bin>=1.5.21", "linxira-zeta-c-bin=1.5.22")
            .replace("linxira-zeta-ide>=1.5.20", "linxira-zeta-ide=1.5.20")
            .replace("linxira-zeta-terminal>=1.5.21", "linxira-zeta-terminal=1.5.23")
        )
        root = self.make_root(c_bin="1.5.22", terminal="1.5.23", suite=suite)
        before = (root / "packages" / "linxira-zeta" / "PKGBUILD").read_text()
        result = MOD.sync_suite(root, write=True)
        after = (root / "packages" / "linxira-zeta" / "PKGBUILD").read_text()

        self.assertEqual("ok", result["status"])
        self.assertEqual(before, after)

    def test_dependency_only_change_bumps_pkgrel(self):
        suite = SUITE.replace("pkgver=1.5.21", "pkgver=1.5.23").replace(
            "pkgrel=2", "pkgrel=1"
        )
        root = self.make_root(c_bin="1.5.22", terminal="1.5.23", suite=suite)
        result = MOD.sync_suite(root, write=True)
        text = (root / "packages" / "linxira-zeta" / "PKGBUILD").read_text()

        self.assertEqual("bump", result["status"])
        self.assertEqual("1.5.23", result["newPkgver"])
        self.assertEqual("2", result["newPkgrel"])
        self.assertIn("pkgrel=2\n", text)

    def test_missing_component_fails_closed(self):
        root = self.make_root()
        (root / "packages" / "linxira-zeta-terminal" / "PKGBUILD").unlink()
        with self.assertRaises(ValueError):
            MOD.sync_suite(root, write=True)

    def test_advances_suite_to_exact_current_components(self):
        root = self.make_root(c_bin="1.5.22", terminal="1.5.15")
        result = MOD.sync_suite(root, write=True)
        text = (root / "packages" / "linxira-zeta" / "PKGBUILD").read_text()

        self.assertEqual("bump", result["status"])
        self.assertIn("pkgver=1.5.22\n", text)
        self.assertIn("'linxira-zeta-terminal=1.5.15'", text)


if __name__ == "__main__":
    unittest.main()
