#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("peanuts_options", SCRIPTS / "peanuts_options.py")
options = importlib.util.module_from_spec(spec)
spec.loader.exec_module(options)
BUILD = "94ceae325c205c4b9d6f7235552f28fd"


class PerformanceOptionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.profile = self.root / "game.tsv"
        (self.root / "pack.tsv").write_text(f"build\tmain={BUILD}\n")

    def settings(self, profile, cap, console="", hz=120):
        self.profile.write_text(profile)
        return options.options(self.profile, self.root, cap, console, hz)

    def test_default_and_fixed_handheld(self):
        self.assertEqual(self.settings("", "", ""), {})
        self.assertEqual(self.settings("op_mode\thandheld\n", "", "handheld"), {"DM_OPMODE": "0"})
        self.assertEqual(self.settings("", "", "preferred_handheld"), {"DM_OPMODE": "0"})
        with self.assertRaisesRegex(ValueError, "requires handheld"):
            self.settings("op_mode\thandheld\n", "", "docked")
        self.assertEqual(self.settings("op_mode\thandheld\nscreen_mode_free\t1\n", "", "docked"),
                         {"DM_OPMODE": "1"})

    def test_preferred_handheld_preserves_resolution_controlled_mode(self):
        self.assertEqual(self.settings("graphics_scale\t1280x720\t2\thandheld\n", "", "preferred_handheld"), {})
        with self.assertRaisesRegex(ValueError, "resolution controls"):
            self.settings("graphics_scale\t1280x720\t2\thandheld\n", "", "handheld")

    def test_lumi_fps_plan_and_minimum(self):
        profile = (f"fps_limit\t60\nfps_limit_min\t30\nfps_limit_max\t120\n"
                   f"fps_lock\t{BUILD}\tfps_i32\t@0x10\t1\t0\tUnity targetFrameRate\n"
                   f"fpslocker\t{BUILD}\ttarget_i32\t@0x10\t1\t0\n"
                   f"fpslocker_plan\t{BUILD}\tm0x20\t1f2003d5\t68624439\n")
        env = self.settings(profile, "30")
        self.assertEqual(env["DM_FPS_LIMIT"], "30")
        self.assertEqual(env["DM_FPSLOCKER"], f"{BUILD},target_i32,@0x10,1,0")
        self.assertEqual(env["DM_FPSLOCKER_PLAN"], f"{BUILD},m0x20,1f2003d5,68624439")
        self.assertEqual(env["DM_PRESENT_HZ"], "120")
        with self.assertRaisesRegex(ValueError, "not supported"):
            self.settings(profile, "20")
        with self.assertRaisesRegex(ValueError, "display refresh"):
            self.settings(profile, "120", hz=60)

    def test_game_owned_disables_pacing(self):
        profile = f"fps_limit\t60\nfpslocker_plan\t{BUILD}\tm0x20\t1f2003d5\t68624439\n"
        env = self.settings(profile, "owned")
        self.assertEqual(env["DM_FPS_LIMIT"], "0")
        self.assertEqual(env["DM_FPSLOCKER_OWNED"], "1")
        self.assertEqual(env["DM_PRESENT_INTERVAL"], "game")
        self.assertIn("DM_FPSLOCKER_PLAN", env)

    def test_wrong_build_plan_and_variants_rejected(self):
        profile = f"fps_limit\t60\nfps_plan\t{'0' * 32}\tm0x20\t1f2003d5\t68624439\n"
        with self.assertRaisesRegex(ValueError, "no matching FPS timing plan"):
            self.settings(profile, "30")
        with self.assertRaisesRegex(ValueError, "game variant"):
            self.settings("fps_limit_present\t1\nvariant\t60\tmain\t60fps\n", "60")

    def test_modes_and_target_row_rate_restrictions(self):
        profile = "fps_limit\t30\nfps_modes\t30,60\n"
        self.assertEqual(self.settings(profile, "30")["DM_FPS_TARGET"], "30")
        with self.assertRaisesRegex(ValueError, "not supported"):
            self.settings(profile, "40")
        profile = f"fps_lock\t{BUILD}\tticks_u32\t@0x10\t1\t19200000\tFrame ticks\n"
        self.assertEqual(self.settings(profile, "30")["DM_FPS_TARGET"], "30")
        with self.assertRaisesRegex(ValueError, "not supported"):
            self.settings(profile, "45")

    def test_decoupled_profile_uses_display_pacing(self):
        env = self.settings("fps_decouple\tsead\t0x10\n", "30")
        self.assertEqual(env["DM_PRESENT_INTERVAL"], "display")
        self.assertEqual(env["DM_PRESENT_HZ"], "120")
        self.assertEqual(env["DM_FPS_LIMIT"], "30")

    def test_target_caps_follow_the_pack_fixups(self):
        (self.root / "main.fixups.tsv").write_text("# UE_CVAR:T.MAXFPS 0x10\n")
        self.assertEqual(self.settings("", "30")["DM_FPS_TARGET"], "30")
        with self.assertRaisesRegex(ValueError, "not supported"):
            self.settings("", "45")

    def test_build_120_timing_plan_only_selected_at_120(self):
        profile = (f"fps_limit\t60\nfps_limit_max\t120\nfps_modes\t30,60,120\n"
                   f"fps_plan_120\t{BUILD}\tm0x20\t1f2003d5\t68624439\n")
        self.assertEqual(self.settings(profile, "60")["DM_FPSLOCKER_PLAN"], "")
        self.assertTrue(self.settings(profile, "120")["DM_FPSLOCKER_PLAN"])

    def run_launcher_options(self, settings, extra_env=None):
        shared = self.root / "shared"
        shared.mkdir(exist_ok=True)
        shutil.copy(SCRIPTS / "peanuts_options.py", shared)
        self.profile.write_text("fps_limit\t60\nfps_limit_min\t30\n")
        text = (SCRIPTS / "start_peanuts-native.sh").read_text()
        block = "fps_cap= console_mode= framegen= framegen_target=\n"
        block += text.split(block, 1)[1].split("unset ROCKNIX_PEANUTS_FILL\n", 1)[0]
        env = dict(os.environ, ROOT=str(self.root), **(extra_env or {}))
        lines = "\n".join(f"{key}) printf '%s' '{value}' ;;" for key, value in settings.items())
        return subprocess.run(
            ["bash", "-c", f"""
            get_setting() {{ case "$1" in {lines} esac; }}
            output_refresh() {{ echo 120; }}
            error() {{ echo "$*" >&2; exit 2; }}
            cleanup() {{ rm -f "$result"; }}
            PLATFORM=switch GAME=game id=123 pack="$ROOT" game_profile="$ROOT/game.tsv"
            shared="$ROOT/shared" data_root="$ROOT" result="$ROOT/result"
            {block}
            printf '%s|%s|%s|%s|%s|%s' "${{DM_LSFG-unset}}" "${{DM_FG_BACKEND-unset}}" \
              "${{DM_LSFG_TARGET-unset}}" "${{DM_FPS_LIMIT-unset}}" "${{DM_OPMODE-unset}}" \
              "${{DM_FPSLOCKER_OWNED-unset}}"
            """],
            env=env, text=True, capture_output=True,
        )

    def test_launcher_defaults_to_zerofg_at_60_without_changing_game_cap(self):
        result = self.run_launcher_options({})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "1|zerofg|60|0|0|1")

    def test_launcher_enables_framegen_and_profile_cap(self):
        result = self.run_launcher_options(
            {"peanuts_frame_generation": "1", "peanuts_fps_cap": "30",
             "peanuts_console_mode": "handheld", "peanuts_frame_generation_target": "90"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "1|zerofg|90|30|0|0")

    def test_launcher_preserves_disabled_setting_and_migrates_fixed_target(self):
        result = self.run_launcher_options(
            {"peanuts_frame_generation": "0", "peanuts_frame_generation_target": "0"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "0|zerofg|60|0|0|1")

    def test_launcher_respects_explicit_environment(self):
        result = self.run_launcher_options(
            {}, {"DM_LSFG": "0", "DM_FG_BACKEND": "lsfg", "DM_LSFG_TARGET": "120",
                 "DM_FPS_LIMIT": "45", "DM_OPMODE": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "0|lsfg|120|45|1|unset")

    def test_launcher_respects_explicit_console_mode(self):
        result = self.run_launcher_options({"peanuts_console_mode": "docked"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "1|zerofg|60|0|1|1")

    def test_launcher_rejects_invalid_target(self):
        result = self.run_launcher_options({"peanuts_frame_generation_target": "45"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unknown frame generation target", result.stderr)


if __name__ == "__main__":
    unittest.main()
