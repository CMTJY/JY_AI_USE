#!/usr/bin/env python3
"""Behavior tests for bootstrap_memory; fixtures stay in this skill project.

Run: python -B -m unittest discover -s Skills/teampnew/scripts -p test_bootstrap_memory.py -v
Temporary projects are created only under Skills/teampnew/.agent-work/tests.
"""

import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock


sys.dont_write_bytecode = True
SCRIPT = Path(__file__).resolve().with_name("bootstrap_memory.py")
SPEC = importlib.util.spec_from_file_location("bootstrap_memory_under_test", SCRIPT)
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)
SOURCE_SKILL = SCRIPT.parents[1]
DAY = "2026-10-15"


def is_linked_directory(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def project_temporary_directory():
    """Choose the fixed project-local location, rejecting redirected directories."""
    if is_linked_directory(SOURCE_SKILL):
        raise ValueError("The skill directory must not be a symbolic link or junction")
    skill = SOURCE_SKILL.resolve(strict=True)
    parent = skill
    for name in (".agent-work", "tests"):
        parent = parent / name
        if is_linked_directory(parent) or not parent.resolve().is_relative_to(skill):
            raise ValueError(f"Refusing linked or escaping test fixture directory: {parent}")
        parent.mkdir(exist_ok=True)
    return tempfile.TemporaryDirectory(prefix="teampnew-test-", dir=parent)


def snapshot(root):
    """Record temp-fixture entries and bytes without following directory links."""
    entries = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                entries[relative] = ("link", os.readlink(path))
            elif path.is_dir():
                entries[relative] = ("directory",)
            else:
                entries[relative] = ("file", path.read_bytes(), path.stat().st_mtime_ns)
    return entries


class BootstrapMemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = project_temporary_directory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.skill = self.root / "skill"
        shutil.copytree(SOURCE_SKILL / "assets", self.skill / "assets")

    def install(self, **kwargs):
        return bootstrap.install(self.project, self.skill, DAY, **kwargs)

    def original_protocol(self):
        return (self.skill / "assets/wiki-memory-agent/template/AGENTS.md").read_bytes()

    def legacy_protocol(self):
        original = self.original_protocol()
        self.assertIn(bootstrap.STORAGE_START, original)
        return original.split(bootstrap.STORAGE_START, 1)[0].rstrip() + b"\n"

    def legacy_agent(self, marked=False, crlf=False, modified=False):
        legacy = self.legacy_protocol()
        if modified:
            legacy += b"\n# Unknown modification inside the old protocol\n"
        if marked:
            agent = (b"\xef\xbb\xbf# Keep user heading\n\n" + bootstrap.PROTOCOL_START
                     + b"\n" + legacy + b"\n" + bootstrap.PROTOCOL_END
                     + b"\n\n# Keep user footer after the protocol\n")
        else:
            agent = legacy
        agent += (b"\n\n" + bootstrap.ROUTE_START + b"\n" + bootstrap.ROUTING_SUPPLEMENT
                  + b"\n" + bootstrap.ROUTE_END + b"\n\n# Keep final user notes\n")
        return agent.replace(b"\n", b"\r\n") if crlf else agent

    def assert_legacy_upgrade(self, marked=False, crlf=False):
        before = self.legacy_agent(marked=marked, crlf=crlf)
        target = self.project / "AGENTS.md"
        target.write_bytes(before)

        self.install()

        current = target.read_bytes()
        self.assertTrue(current.startswith(before))
        self.assertEqual(current.count(bootstrap.STORAGE_START), 1)
        self.assertEqual(current.count(bootstrap.STORAGE_END), 1)
        self.assertEqual(current.count(bootstrap.PROTOCOL_START), int(marked))
        self.assertEqual(current.count(bootstrap.PROTOCOL_END), int(marked))
        self.assertEqual(current.count(bootstrap.ROUTE_START), 1)
        self.assertEqual(current.count(bootstrap.ROUTE_END), 1)
        normalized_current = current.replace(b"\r\n", b"\n")
        self.assertEqual(normalized_current.count(self.legacy_protocol().strip()), 1)
        self.assertEqual(normalized_current.count(bootstrap.ROUTING_SUPPLEMENT), 1)
        original = self.original_protocol()
        storage = original[original.index(bootstrap.STORAGE_START):
                           original.index(bootstrap.STORAGE_END) + len(bootstrap.STORAGE_END)]
        self.assertEqual(current[len(before):].strip(), storage)
        installed = snapshot(self.project)

        result = bootstrap.install(self.project, self.skill, "2026-10-16")

        self.assertEqual(snapshot(self.project), installed)
        self.assertEqual({item["action"] for item in result["files"]}, {"preserved"})

    def make_link(self, link, target, directory=False):
        try:
            link.symlink_to(target, target_is_directory=directory)
        except OSError as error:
            if isinstance(error, PermissionError) or getattr(error, "winerror", None) == 1314:
                self.skipTest("Creating symlinks requires unavailable OS privileges")
            raise

    def test_fresh_install_preserves_complete_original_protocol_and_bundle(self):
        bundle_before = snapshot(self.skill / "assets/wiki-memory-agent")
        original = self.original_protocol()

        result = self.install()

        agent = (self.project / "AGENTS.md").read_bytes()
        self.assertTrue(agent.startswith(original))
        self.assertEqual(agent.count(original), 1)
        self.assertEqual(snapshot(self.skill / "assets/wiki-memory-agent"), bundle_before)
        self.assertTrue((self.project / "memory/INDEX.md").is_file())
        policy = (self.project / "memory/workflows/route-first.md").read_bytes()
        self.assertIn(DAY.encode("ascii"), policy)
        self.assertNotIn(b"{{DATE}}", policy)
        self.assertEqual(result["status"], "memory_scaffold_ready")
        self.assertEqual({item["action"] for item in result["files"]}, {"created"})

    def test_existing_agent_case_variants_keep_name_and_original_bytes(self):
        for number, name in enumerate(("agents.md", "AgEnTs.Md", "AGENTS.md")):
            with self.subTest(name=name):
                project = self.root / f"case-{number}"
                project.mkdir()
                old = b"\xef\xbb\xbf# Existing user rules\r\n" + "保留用户规则。\r\n".encode("utf-8")
                (project / name).write_bytes(old)

                bootstrap.install(project, self.skill, DAY)

                matches = [path for path in project.iterdir() if path.name.casefold() == "agents.md"]
                self.assertEqual([path.name for path in matches], [name])
                current = matches[0].read_bytes()
                self.assertTrue(current.startswith(old))
                self.assertIn(self.original_protocol(), current)

    def test_existing_index_and_memory_contents_are_preserved(self):
        index = self.project / "memory/INDEX.md"
        index.parent.mkdir()
        old_index = b"\xef\xbb\xbf# Existing index\r\n\r\n[Existing](projects/existing.md)\r\n"
        index.write_bytes(old_index)
        existing = self.project / "memory/projects/existing.md"
        existing.parent.mkdir()
        old_memory = "# 已有记忆\n飞书链接和用户项目知识。\n".encode("utf-8")
        existing.write_bytes(old_memory)
        policy = self.project / "memory/workflows/route-first.md"
        policy.parent.mkdir()
        old_policy = b"# Existing project-specific routing policy\r\n"
        policy.write_bytes(old_policy)

        self.install()

        self.assertTrue(index.read_bytes().startswith(old_index))
        self.assertEqual(existing.read_bytes(), old_memory)
        self.assertEqual(policy.read_bytes(), old_policy)
        self.assertIn(b"(workflows/route-first.md)", index.read_bytes())

    def test_existing_complete_original_protocol_is_not_duplicated(self):
        original = self.original_protocol()
        old = b"# User heading\n\n" + original + b"\n# User footer\n"
        (self.project / "AGENTS.md").write_bytes(old)

        self.install()

        current = (self.project / "AGENTS.md").read_bytes()
        self.assertTrue(current.startswith(old))
        self.assertEqual(current.count(original), 1)

    def test_repeated_install_changes_neither_bytes_nor_timestamps(self):
        self.install()
        before = snapshot(self.project)

        result = bootstrap.install(self.project, self.skill, "2026-10-16")

        self.assertEqual(snapshot(self.project), before)
        self.assertEqual({item["action"] for item in result["files"]}, {"preserved"})

    def test_dry_run_empty_project_creates_no_entries(self):
        before = snapshot(self.project)

        result = self.install(dry_run=True)

        self.assertEqual(snapshot(self.project), before)
        self.assertEqual(result["status"], "dry_run")
        self.assertEqual({item["action"] for item in result["files"]}, {"created"})

    def test_dry_run_existing_project_changes_nothing(self):
        (self.project / "agents.md").write_bytes(b"# Existing\r\n")
        (self.project / "memory").mkdir()
        (self.project / "memory/INDEX.md").write_bytes(b"# Existing index\n")
        before = snapshot(self.project)

        result = self.install(dry_run=True)

        self.assertEqual(snapshot(self.project), before)
        self.assertEqual(result["status"], "dry_run")

    def test_corrupt_bundle_is_rejected_without_project_writes(self):
        for corruption in ("changed", "missing", "extra", "invalid_manifest"):
            with self.subTest(corruption=corruption):
                skill = self.root / ("corrupt-" + corruption)
                shutil.copytree(self.skill, skill)
                original = skill / "assets/wiki-memory-agent/template/AGENTS.md"
                if corruption == "changed":
                    original.write_bytes(original.read_bytes() + b"\ncorruption\n")
                elif corruption == "missing":
                    original.unlink()
                elif corruption == "extra":
                    (skill / "assets/wiki-memory-agent/unexpected.txt").write_bytes(b"extra")
                else:
                    (skill / "assets/wiki-memory-agent.manifest.json").write_text("{", encoding="utf-8")
                (self.project / "agents.md").write_bytes(b"# Existing user instructions\n")
                before = snapshot(self.project)

                with self.assertRaises((ValueError, OSError, KeyError)):
                    bootstrap.install(self.project, skill, DAY)

                self.assertEqual(snapshot(self.project), before)

    def test_directory_symlink_escape_is_rejected_without_any_writes(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "existing.md").write_bytes(b"Do not change\n")
        self.make_link(self.project / "memory", outside, directory=True)
        project_before = snapshot(self.project)
        outside_before = snapshot(outside)

        with self.assertRaises(ValueError):
            self.install()

        self.assertEqual(snapshot(self.project), project_before)
        self.assertEqual(snapshot(outside), outside_before)

    def test_agent_symlink_escape_is_rejected_without_any_writes(self):
        outside = self.root / "outside-AGENTS.md"
        outside.write_bytes(b"# External instructions\n")
        self.make_link(self.project / "agents.md", outside)
        before = snapshot(self.project)
        outside_bytes = outside.read_bytes()

        with self.assertRaises(ValueError):
            self.install()

        self.assertEqual(snapshot(self.project), before)
        self.assertEqual(outside.read_bytes(), outside_bytes)

    def test_bundled_symlink_is_rejected_without_project_writes(self):
        bundled = self.skill / "assets/wiki-memory-agent/template/AGENTS.md"
        outside = self.root / "external-template.md"
        outside.write_bytes(bundled.read_bytes())
        bundled.unlink()
        self.make_link(bundled, outside)
        before = snapshot(self.project)

        with self.assertRaises(ValueError):
            self.install()

        self.assertEqual(snapshot(self.project), before)

    def test_skill_nested_inside_target_project_is_supported(self):
        nested_skill = self.project / "Skills/teampnew"
        shutil.copytree(self.skill, nested_skill)
        skill_before = snapshot(nested_skill)

        result = bootstrap.install(self.project, nested_skill, DAY)

        self.assertEqual(result["status"], "memory_scaffold_ready")
        self.assertIn(self.original_protocol(), (self.project / "AGENTS.md").read_bytes())
        self.assertEqual(snapshot(nested_skill), skill_before)

    def test_target_inside_skill_package_is_rejected_without_writes(self):
        project = self.skill / "nested-project"
        project.mkdir()
        before = snapshot(self.skill)

        with self.assertRaises(ValueError):
            bootstrap.install(project, self.skill, DAY)

        self.assertEqual(snapshot(self.skill), before)

    def test_invalid_date_is_rejected_before_project_writes(self):
        before = snapshot(self.project)

        with self.assertRaises(ValueError):
            bootstrap.install(self.project, self.skill, "2026-02-30")

        self.assertEqual(snapshot(self.project), before)

    def test_legacy_unmarked_protocol_upgrade_only_appends_storage_once(self):
        self.assert_legacy_upgrade()

    def test_legacy_marked_protocol_upgrade_preserves_all_user_bytes(self):
        self.assert_legacy_upgrade(marked=True)

    def test_legacy_crlf_unmarked_protocol_upgrade_preserves_original_line_endings(self):
        self.assert_legacy_upgrade(crlf=True)

    def test_legacy_crlf_marked_protocol_upgrade_preserves_original_line_endings(self):
        self.assert_legacy_upgrade(marked=True, crlf=True)

    def test_unknown_edit_in_legacy_marked_protocol_is_rejected_without_writes(self):
        for crlf in (False, True):
            with self.subTest(crlf=crlf):
                old = self.legacy_agent(marked=True, crlf=crlf, modified=True)
                (self.project / "AGENTS.md").write_bytes(old)
                before = snapshot(self.project)

                with self.assertRaises(ValueError):
                    self.install()

                self.assertEqual(snapshot(self.project), before)

    def test_custom_agent_with_storage_only_gets_protocol_without_duplicate_storage(self):
        original = self.original_protocol()
        storage = original[original.index(bootstrap.STORAGE_START):
                           original.index(bootstrap.STORAGE_END) + len(bootstrap.STORAGE_END)]
        before = b"# Keep custom user heading\n\n" + storage + b"\n\n# Keep custom user footer\n"
        target = self.project / "AGENTS.md"
        target.write_bytes(before)

        self.install()

        current = target.read_bytes()
        self.assertTrue(current.startswith(before))
        self.assertEqual(current.count(bootstrap.STORAGE_START), 1)
        self.assertEqual(current.count(bootstrap.STORAGE_END), 1)
        self.assertEqual(current.count(storage), 1)
        self.assertEqual(current.replace(b"\r\n", b"\n").count(self.legacy_protocol().strip()), 1)
        installed = snapshot(self.project)

        result = bootstrap.install(self.project, self.skill, "2026-10-16")

        self.assertEqual(snapshot(self.project), installed)
        self.assertEqual({item["action"] for item in result["files"]}, {"preserved"})

    def test_unknown_edit_in_existing_storage_is_rejected_without_writes(self):
        original = self.original_protocol()
        storage = original[original.index(bootstrap.STORAGE_START):
                           original.index(bootstrap.STORAGE_END) + len(bootstrap.STORAGE_END)]
        modified = storage.replace(bootstrap.STORAGE_END,
                                   b"\n# Unknown change to storage policy\n" + bootstrap.STORAGE_END)
        old = b"# Keep user heading\n\n" + modified + b"\n\n# Keep user footer\n"
        (self.project / "AGENTS.md").write_bytes(old)
        before = snapshot(self.project)

        with self.assertRaises(ValueError):
            self.install()

        self.assertEqual(snapshot(self.project), before)

    def test_dry_run_legacy_migration_changes_nothing(self):
        for marked in (False, True):
            with self.subTest(marked=marked):
                (self.project / "AGENTS.md").write_bytes(self.legacy_agent(marked=marked, crlf=True))
                before = snapshot(self.project)

                result = self.install(dry_run=True)

                self.assertEqual(snapshot(self.project), before)
                self.assertEqual(result["status"], "dry_run")
                self.assertEqual(next(item["action"] for item in result["files"]
                                      if item["path"] == "AGENTS.md"), "appended")

    def test_fixtures_stay_inside_skill_regardless_of_system_temp_settings(self):
        expected = (SOURCE_SKILL / ".agent-work/tests").resolve(strict=True)
        self.assertEqual(self.root.resolve(strict=True).parent, expected)
        redirected = self.root / "ignored-system-temp"
        with mock.patch.dict(os.environ, {"TMP": str(redirected), "TEMP": str(redirected),
                                          "TMPDIR": str(redirected)}):
            with mock.patch.object(tempfile, "tempdir", str(redirected)):
                with project_temporary_directory() as temporary:
                    created = Path(temporary).resolve(strict=True)
                    self.assertEqual(created.parent, expected)
                    self.assertTrue(created.is_relative_to(SOURCE_SKILL.resolve(strict=True)))
                    self.assertFalse(redirected.exists())
        self.assertFalse(created.exists())

    def test_fixture_directory_link_is_rejected_before_redirected_writes(self):
        fake_skill = self.root / "fixture-skill"
        fake_skill.mkdir()
        redirected = self.root / "redirected-fixtures"
        redirected.mkdir()
        self.make_link(fake_skill / ".agent-work", redirected, directory=True)
        before = snapshot(redirected)

        with mock.patch.dict(globals(), {"SOURCE_SKILL": fake_skill}):
            with self.assertRaises(ValueError):
                project_temporary_directory()

        self.assertEqual(snapshot(redirected), before)


if __name__ == "__main__":
    unittest.main()
