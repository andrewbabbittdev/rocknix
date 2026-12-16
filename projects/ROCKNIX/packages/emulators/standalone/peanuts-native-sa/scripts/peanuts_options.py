#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

import re
import sys
from pathlib import Path


RATES = {15, 20, 30, 40, 45, 60, 90, 120}
VSYNC_RATES = {15, 20, 30, 60}
VSYNC_KINDS = {
    "vsyncs_i32", "min_vsyncs_i32", "extra_vsyncs_u8",
    "interval_i32", "interval_mode_u32", "ticks_u32",
}


def read_rows(path):
    rows = {}
    for line in path.read_text().splitlines():
        if line and not line.startswith("#"):
            fields = line.split("\t")
            rows.setdefault(fields[0], []).append(fields[1:])
    return rows


def first(rows, key, default=""):
    values = rows.get(key, [])
    if not values:
        return default
    if len(values) != 1 or len(values[0]) != 1:
        raise ValueError(f"invalid {key} in game profile")
    return values[0][0]


def serialized(rows, keys, count):
    out = []
    for key in keys:
        for fields in rows.get(key, []):
            if (len(fields) != count or not re.fullmatch(r"[0-9a-f]{32}", fields[0])
                    or any("," in field or ";" in field or not field for field in fields)):
                raise ValueError(f"invalid {key} in game profile")
            out.append(fields)
    return out


def fixup_keys(path):
    keys = set()
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.startswith("#"):
                words = line[1:].split()
                if len(words) >= 2:
                    keys.add(words[0].upper())
    return keys


def options(profile, pack, cap, console, display_hz):
    rows = read_rows(profile)
    env = {}
    if console not in ("", "default", "handheld", "docked", "preferred_handheld"):
        raise ValueError(f"unknown console mode: {console}")
    if console == "preferred_handheld":
        if rows.get("graphics_scale") and not rows.get("window_fn"):
            print("Peanuts Native: console mode is controlled by resolution; using profile default", file=sys.stderr)
            console = ""
        else:
            console = "handheld"
    if console in ("handheld", "docked"):
        fixed_handheld = first(rows, "op_mode") == "handheld" and first(rows, "screen_mode_free") != "1"
        if console == "docked" and fixed_handheld:
            raise ValueError("this game requires handheld mode")
        if rows.get("graphics_scale") and not rows.get("window_fn"):
            raise ValueError("this game's resolution controls its console mode")
        env["DM_OPMODE"] = "0" if console == "handheld" else "1"
    if cap in ("", "default"):
        return env
    if cap != "owned" and (not cap.isdecimal() or int(cap) not in RATES):
        raise ValueError(f"unknown FPS cap: {cap}")

    pack_rows = read_rows(pack / "pack.tsv")
    builds = [item[0][5:] for item in pack_rows.get("build", [])
              if len(item) == 1 and item[0].startswith("main=")]
    if len(builds) != 1 or not re.fullmatch(r"[0-9a-f]{32}", builds[0]):
        raise ValueError("cannot determine main build for FPS settings")
    build = builds[0]
    locks = serialized(rows, ("fps_lock",), 6)
    memory = serialized(rows, ("fpslocker", "fps_memory"), 5)
    plan = serialized(rows, ("fpslocker_plan", "fps_plan"), 4)
    plan120 = serialized(rows, ("fps_plan_120",), 4)
    join = lambda entries: ";".join(",".join(item) for item in entries)
    if locks:
        env["DM_FPS_LOCK_ROWS"] = join(locks)
    if plan and any(item[0] == build for item in plan):
        env["DM_FPSLOCKER_PLAN"] = join(plan)
    elif plan and cap != "owned":
        raise ValueError("this game build has no matching FPS timing plan")

    limited = (bool(rows.get("fps_decouple")) or first(rows, "fps_limit", "0") != "0"
               or first(rows, "fps_limit_present") == "1"
               or first(rows, "fps_owned_default") == "1")
    if cap == "owned":
        if limited or plan:
            env.update(DM_MAIN_HANDOFF_NOTIFY="0", DM_FPSLOCKER="", DM_FPSLOCKER_OWNED="1",
                       DM_FPSLOCKER_INTERVAL="0", DM_FPS_TARGET="0", DM_FPS_LIMIT="0",
                       DM_PRESENT_INTERVAL="game", DM_PRESENT_HZ="60", DM_VSYNC_HZ="60",
                       DM_FPS_DECOUPLE="0")
        else:
            env["DM_FPS_TARGET"] = "0"
        return env

    rate = int(cap)
    modes_text = first(rows, "fps_modes")
    if modes_text:
        try:
            modes = {int(value) for value in modes_text.split(",")}
        except ValueError as exc:
            raise ValueError("invalid fps_modes in game profile") from exc
        if not modes <= RATES or 60 not in modes:
            raise ValueError("invalid fps_modes in game profile")
    else:
        modes = set()
    if any(len(item) >= 3 and item[2] == f"{rate}fps" for item in rows.get("variant", [])):
        raise ValueError(f"{rate} FPS requires a game variant not supported by this launcher")

    elapsed = first(rows, "fps_step_elapsed") == "1"
    decoupled = bool(rows.get("fps_decouple"))
    fixups = fixup_keys(pack / "main.fixups.tsv")
    if limited:
        minimum = int(first(rows, "fps_limit_min", "20"))
        maximum = 60 if decoupled else int(first(rows, "fps_limit_max", "60"))
        steps = (bool(rows.get("fps_steps")) or "FPS_STATE_OFF" in fixups) and not elapsed
        steps = steps and not any(item[1] == "time_ratio_f32" for item in memory)
        steps = steps and not any(item[1:4] == ["clock", "-", "1"] for item in plan)
        allowed = modes or ({20, 30, 60} if steps or any(item[1] == "vsync_u32" for item in memory)
                            else {value for value in RATES if 20 <= value <= maximum and value >= minimum})
        if rate not in allowed:
            raise ValueError(f"{rate} FPS is not supported by this game's profile")
        if rate > max(60, display_hz):
            raise ValueError(f"{rate} FPS exceeds the current display refresh rate ({display_hz} Hz)")
        env["DM_FPSLOCKER_OWNED"] = "0"
        if plan120:
            high = rate == 120
            if high and not any(item[0] == build for item in plan120):
                raise ValueError("this game build has no matching 120 FPS timing plan")
            env.update(DM_FPSLOCKER_PLAN=join(plan120) if high else "",
                       DM_FPSLOCKER=join(memory) if high else "",
                       DM_FPSLOCKER_INTERVAL="1" if high else "0",
                       DM_FPS_TARGET="0" if high else ("30" if rate == 30 else "60"),
                       DM_FPS_LIMIT=str(rate), DM_PRESENT_INTERVAL="game",
                       DM_PRESENT_HZ="120" if high else "60",
                       DM_VSYNC_HZ="120" if high else "60")
        else:
            if memory:
                env["DM_FPSLOCKER"] = join(memory)
            if memory or plan:
                env["DM_FPSLOCKER_INTERVAL"] = "1"
            if decoupled:
                env.update(DM_PRESENT_INTERVAL="display", DM_PRESENT_HZ=str(display_hz),
                           DM_FPS_TARGET="0")
            else:
                if modes and not memory and not plan:
                    env["DM_FPS_TARGET"] = "30" if rate == 30 else "60"
                if maximum > 60 or first(rows, "fps_limit_present") == "1" and first(rows, "fps_limit", "0") == "0":
                    hz = str(max(60, min(maximum, display_hz)))
                    env.update(DM_PRESENT_HZ=hz, DM_VSYNC_HZ=hz)
                    if not elapsed:
                        env["DM_FPS_TARGET"] = "0"
                    if elapsed or first(rows, "fps_limit", "0") == "0":
                        env["DM_PRESENT_INTERVAL"] = "display"
            env["DM_FPS_LIMIT"] = str(rate)
        if elapsed:
            env["DM_FPS_ELAPSED_STEP"] = "1"
    else:
        allowed = set()
        for item in locks:
            if item[0] == build:
                allowed |= VSYNC_RATES if item[1] in VSYNC_KINDS else {15, 20, 30, 40, 45, 60}
        if "FPS_TARGET_PTR" in fixups:
            allowed |= {15, 20, 30, 40, 45, 60}
        if fixups & {"UE_CVAR:T.MAXFPS", "UE_CVAR:PROJECT.FRAMERATELIMIT",
                     "UE_CVAR:RHI.SYNCINTERVAL", "UE_CVAR:NVN.SYNCINTERVAL"}:
            allowed |= VSYNC_RATES
        if modes:
            allowed &= modes
        if rate not in allowed:
            raise ValueError(f"{rate} FPS is not supported by this game build")
        env["DM_FPS_TARGET"] = str(rate)
    return env


def main():
    if len(sys.argv) != 6:
        raise ValueError("expected profile, pack, FPS cap, console mode and display refresh")
    profile, pack, cap, console, refresh = sys.argv[1:]
    env = options(Path(profile), Path(pack), cap, console, int(refresh))
    for key, value in env.items():
        sys.stdout.buffer.write(key.encode() + b"\0" + value.encode() + b"\0")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        print(f"Peanuts Native: {exc}", file=sys.stderr)
        sys.exit(2)
