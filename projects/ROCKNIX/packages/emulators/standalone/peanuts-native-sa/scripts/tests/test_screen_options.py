#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "start_peanuts-native.sh"
BUILD = "94ceae325c205c4b9d6f7235552f28fd"
PLAN = f"aspect_plan\t{BUILD}\twidth_movz\tm0xe99f44\t01f080d2\n"


class ScreenOptionsTest(unittest.TestCase):
    def run_option(self, mode, profile=PLAN, pack=f"build\tmain={BUILD}\n", extra_env=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pack.tsv").write_text(pack)
            (root / "game.tsv").write_text(profile)
            text = SCRIPT.read_text()
            block = "unset ROCKNIX_PEANUTS_FILL\n" + text.split("unset ROCKNIX_PEANUTS_FILL\n", 1)[1]
            block = block.split("unset DM_ROCKNIX_NVN_CAPTURE\n", 1)[0]
            env = dict(os.environ, MODE=mode, PACK=tmp, GAME_PROFILE=str(root / "game.tsv"),
                       ROCKNIX_PEANUTS_FILL="1", **(extra_env or {}))
            return subprocess.run(
                ["bash", "-c", """
                get_setting() { printf '%s' "$MODE"; }
                error() { echo "$*" >&2; exit 2; }
                PLATFORM=switch GAME=game id=123 pack=$PACK game_profile=$GAME_PROFILE
                """ + block + """
                printf '%s|%s|%s|%s' "${DM_VK_STRETCH-unset}" "${DM_VK_PICTURE_ASPECT-unset}" \
                  "${DM_ASPECT_PLAN-unset}" "${ROCKNIX_PEANUTS_FILL-unset}"
                """],
                env=env, text=True, capture_output=True,
            )

    def test_default_uses_fill(self):
        result = self.run_option("")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, f"0|unset|{BUILD},width_movz,m0xe99f44,01f080d2|1")

    def test_default_preserves_explicit_environment(self):
        result = self.run_option("", extra_env={"DM_VK_STRETCH": "7", "DM_VK_PICTURE_ASPECT": "3:2",
                                                "DM_ASPECT_PLAN": "existing"})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "7|3:2|existing|unset")

    def test_fit_and_stretch_override_existing_shape(self):
        for mode, stretch in (("fit", "0"), ("stretch", "1")):
            with self.subTest(mode=mode):
                result = self.run_option(mode)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, f"{stretch}|unset|unset|unset")

    def test_fill_uses_only_the_matching_build(self):
        other = "0" * 32
        result = self.run_option("fill", profile=f"aspect_plan\t{other}\tnop\tm0x10\t00000094\n" + PLAN)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, f"0|unset|{BUILD},width_movz,m0xe99f44,01f080d2|1")
        self.assertIn("may be untested", result.stderr)

    def test_unsupported_build_falls_back_to_fit_with_notice(self):
        result = self.run_option("", profile=PLAN.replace(BUILD, "0" * 32))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "0|unset|unset|unset")
        self.assertIn("not supported", result.stderr)

    def test_invalid_build_or_plan_is_rejected(self):
        for kwargs in ({"pack": "mod_build\tmain=" + BUILD + "\n"},
                       {"profile": PLAN.replace("width_movz", "invalid")}):
            with self.subTest(kwargs=kwargs):
                result = self.run_option("fill", **kwargs)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(result.stderr)

    def test_unknown_screen_option_is_rejected(self):
        result = self.run_option("invalid")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unknown screen setting", result.stderr)


if __name__ == "__main__":
    unittest.main()
