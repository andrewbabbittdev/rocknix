#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

import importlib.util
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "prepare_peanuts.py"
spec = importlib.util.spec_from_file_location("prepare_peanuts", SCRIPT)
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)
TITLE = "0100000011D94000"


class CustomProfileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.config = root / "config"
        self.profiles = root / "built"
        self.tools = root / "tools"
        for name, value in (("CONFIG", self.config), ("PROFILES", self.profiles), ("TOOLS", self.tools)):
            patcher = mock.patch.object(prepare, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.profile = self.config / "profiles" / TITLE
        self.profile.mkdir(parents=True)
        self.game = self.profile / "game.tsv"
        self.game.write_text(
            f"title_id\t{TITLE}\nprogram_id\t{TITLE}\nname\tCustom\n"
            "modules\tmain sdk\nbuild\tv393216\t1.3.0\tmain=0123456789abcdef0123456789abcdef\n"
        )
        self.profiles.mkdir()
        (self.profiles / (TITLE + ".profile.bin")).write_bytes(b"builtin")
        builtin = self.tools / "dm/games" / TITLE
        builtin.mkdir(parents=True)
        (builtin / "game.tsv").write_text("name\tBuilt-in\nbuild\tv0\t1.0\n")

    def test_custom_overrides_builtin_and_removal_restores_builtin(self):
        self.assertEqual(prepare.profile_builds(TITLE), {393216: "1.3.0"})
        with self.assertRaisesRegex(RuntimeError, "does not match"):
            prepare.check_version(TITLE, 0)
        self.game.unlink()
        self.profile.rmdir()
        self.assertEqual(prepare.profile_builds(TITLE), {0: "1.0"})

    def test_invalid_identity_and_missing_game_are_rejected(self):
        self.game.write_text(f"title_id\t{TITLE}\nprogram_id\t0100000011D90000\n")
        with self.assertRaisesRegex(RuntimeError, "must match"):
            prepare.custom_profile(TITLE)
        self.game.unlink()
        with self.assertRaisesRegex(RuntimeError, "game.tsv is missing"):
            prepare.custom_profile(TITLE)

    def test_python_and_symlink_are_rejected(self):
        (self.profile / "patches.py").write_text("raise RuntimeError('must not execute')\n")
        with self.assertRaisesRegex(RuntimeError, "Python files"):
            prepare.custom_profile(TITLE)
        (self.profile / "patches.py").unlink()
        (self.profile / "patches.tsv").symlink_to(self.game)
        with self.assertRaisesRegex(RuntimeError, "symlinks are not supported"):
            prepare.custom_profile(TITLE)

    def test_snapshot_and_identity_change_when_a_table_changes(self):
        files = prepare.custom_profile(TITLE)
        digest = prepare.custom_signature(files)
        snapshot = Path(self.tmp.name) / "snapshot" / TITLE
        prepare.snapshot_custom(files, snapshot)
        self.assertEqual((snapshot / "game.tsv").read_bytes(), self.game.read_bytes())
        (self.profile / "patches.tsv").write_text("rule\texample\n")
        updated = prepare.custom_profile(TITLE)
        self.assertNotEqual(digest, prepare.custom_signature(updated))
        prepare.snapshot_custom(updated, snapshot)
        (snapshot / "game.tsv").write_text("changed")
        with self.assertRaisesRegex(RuntimeError, "Cached custom profile changed"):
            prepare.snapshot_custom(updated, snapshot)

    def test_direct_input_selects_the_custom_profile_version(self):
        rom = Path(self.tmp.name) / "game.nsp"
        supported = Path(self.tmp.name) / "update.nsp"
        unsupported = Path(self.tmp.name) / "newer.nsp"
        probed = {rom: [(TITLE, TITLE, "base", 0)]}
        updates = {
            supported: [(TITLE, TITLE, "update", 393216)],
            unsupported: [(TITLE, TITLE, "update", 458752)],
        }
        with (mock.patch.object(prepare, "probe_inputs", return_value=probed),
              mock.patch.object(prepare, "adjacent_update_candidates", return_value=[supported, unsupported]),
              mock.patch.object(prepare, "external_candidates", return_value=[]),
              mock.patch.object(prepare, "indexed_probes", return_value=updates)):
            self.assertEqual(
                prepare.select_direct_inputs(rom, [rom], None, {}, experimental=True),
                (TITLE, 393216, [rom, supported]),
            )

    def test_module_builds_must_match_the_selected_version(self):
        exe = Path(self.tmp.name) / "exefs"
        exe.mkdir()
        build_id = "0123456789abcdef0123456789abcdef"
        for module in ("main", "sdk"):
            (exe / module).write_bytes(b"NSO0" + bytes(0x3c) + bytes.fromhex(build_id))
        profile = types.SimpleNamespace(
            words=lambda _: ["main", "sdk"],
            builds=lambda: {"v393216": {"main": build_id, "sdk": build_id}},
        )
        game = types.SimpleNamespace(Game=lambda _: profile)
        pack_dump = types.SimpleNamespace(
            scan=lambda _: (int(TITLE, 16), {393216: None}, set()),
            version_part=lambda *args: exe,
            program_id=lambda _: int(TITLE, 16),
        )
        with mock.patch.dict("sys.modules", {"game": game}):
            prepare.validate_custom(self.profile, exe, TITLE, 393216, pack_dump)
            (exe / "sdk").write_bytes(b"NSO0" + bytes(0x3c) + bytes.fromhex("ff" * 16))
            with self.assertRaisesRegex(RuntimeError, "build ID differs for sdk"):
                prepare.validate_custom(self.profile, exe, TITLE, 393216, pack_dump)
            profile.builds = lambda: {"v393216": {"main": build_id}}
            with self.assertRaisesRegex(RuntimeError, "specify the sdk build ID"):
                prepare.validate_custom(self.profile, exe, TITLE, 393216, pack_dump)

    def test_plan_rebuilds_for_changes_and_falls_back_after_removal(self):
        root = Path(self.tmp.name)
        rom = root / "game.nup"
        rom.write_bytes(b"game")
        (self.tools / "dm/games" / TITLE / "game.tsv").write_text("build\tv393216\t1.3.0\n")
        pack_dump = types.SimpleNamespace(scan=lambda _: (int(TITLE, 16), {393216: None}, set()))
        provisional = types.SimpleNamespace(
            profile_signature=lambda p: prepare.custom_signature({x.name: x.read_bytes() for x in p.glob("*.tsv")})
        )
        built = []

        def fake_build(source, title, version, pack, env, profile, custom):
            built.append((custom, env.get("DM_GAMES_FIRST")))
            (pack / "pack.tsv").write_text(
                f"format\t1\ntarget\tandroid\ntitle_id\t{title}\nversion\t{version}\n"
                "packer\t0123456789ab\nmodules\tmain sdk\n"
            )
            for name in ("main.patched.bin", "main.android.key", "sdk.patched.bin", "sdk.android.key"):
                (pack / name).write_bytes(b"x")
            if custom:
                (pack / "profile.bin").write_bytes(b"builtin")
                (pack / "profile.seed").write_bytes(b"")
                (pack / "game.tsv").write_bytes((profile / "game.tsv").read_bytes())
                (pack / "rocknix-custom").write_text(provisional.profile_signature(profile))

        with (mock.patch.object(prepare, "DATA", root / "data"),
              mock.patch.object(prepare, "first_source_commit", return_value="0123456789ab" + "0" * 28),
              mock.patch.object(prepare, "validate_custom"),
              mock.patch.object(prepare, "build_pack", side_effect=fake_build),
              mock.patch.dict("sys.modules", {"pack_dump": pack_dump, "nsp_romfs": types.ModuleType("nsp_romfs"),
                                              "provisional_peanuts": provisional}),
              mock.patch.dict(os.environ, {}, clear=True)):
            first = prepare.plan(rom, None)[2]
            self.assertEqual(first, prepare.plan(rom, None)[2])
            self.game.write_text(self.game.read_text() + "name\tUpdated\n")
            second = prepare.plan(rom, None)[2]
            self.assertNotEqual(first, second)
            self.game.unlink()
            self.profile.rmdir()
            fallback = prepare.plan(rom, None)[2]
        self.assertNotIn(fallback, (first, second))
        self.assertEqual(built, [(True, "1"), (True, "1"), (False, None)])


if __name__ == "__main__":
    unittest.main()
