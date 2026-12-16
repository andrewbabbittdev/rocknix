#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later

. /etc/profile

host=/usr/bin/nxhost_peanuts
shared=/usr/share/peanuts-native
config=/storage/.config/peanuts-native
data_root=/storage/.local/share/peanuts-native
error() { echo "Peanuts Native: $*" >&2; exit 2; }

if [ "${1:-}" = "--selftest" ]; then
  exec "${host}" --vk-selftest "${2:-60}"
fi
if [ "${1:-}" = "--list" ]; then
  for f in "${shared}"/profiles/*.profile.bin; do
    [ -f "$f" ] && basename "$f" .profile.bin
  done
  exit 0
fi

[ "$#" -gt 0 ] || error "Pass an NSP, XCI, NSZ, XCZ or NUP."
if [ -d "$1" ]; then
  pack_override="$(realpath "$1")"
  rom="${2:-}"
else
  rom="$1"
  pack_override=
fi
[ -f "${rom}" ] || error "Game file not found: ${rom}"
rom="$(realpath "${rom}")"
GAME="$(basename "${rom}")"
PLATFORM="$(basename "${2:-switch}")"
[ -n "${pack_override}" ] && PLATFORM=switch
if [ -z "${ROCKNIX_PEANUTS_EXPERIMENTAL+x}" ] && type get_setting >/dev/null 2>&1; then
  export ROCKNIX_PEANUTS_EXPERIMENTAL="$(get_setting peanuts_experimental_games "${PLATFORM}" "${GAME}")"
fi
mkdir -p "${config}" "${data_root}/logs" || exit 2
if [ ! -e "${config}/data" ] && [ ! -L "${config}/data" ]; then
  ln -s "${data_root}" "${config}/data" || error "Cannot expose Peanuts data in config"
fi
[ -L "${config}/data" ] && [ "$(readlink "${config}/data")" = "${data_root}" ] ||
  error "${config}/data already exists and does not point to Peanuts data"
result="$(mktemp "${data_root}/.launch.XXXXXX")" || exit 2
prepare_pid=
cleanup() {
  if [ -n "${prepare_pid}" ]; then
    kill -TERM "${prepare_pid}" 2>/dev/null
    wait "${prepare_pid}" 2>/dev/null
  fi
  rm -f "${result}"
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
prepare_log="${data_root}/logs/prepare-$(date +%Y%m%d-%H%M%S)-$$.log"
echo "Peanuts Native: prepare/check pack; log ${prepare_log}"
PYTHONPATH="${shared}/prepare/python" PYTHONDONTWRITEBYTECODE=1 \
  peanuts-prepare-progress "${prepare_log}" python3 -u "${shared}/prepare_peanuts.py" "${rom}" "${result}" "${pack_override}" &
prepare_pid=$!
wait "${prepare_pid}"
prepare_status=$?
prepare_pid=
if [ "${prepare_status}" -ne 0 ]; then
  tail -n 15 "${prepare_log}" >&2
  error "Preparation failed: ${prepare_log}"
fi
mapfile -d '' -t launch < "${result}"
rm -f "${result}"
trap - EXIT TERM INT
[ "${#launch[@]}" -ge 5 ] || error "Invalid preparation result"
id="${launch[0]}"
pack="${launch[2]}"
profile="${shared}/profiles/${id}.profile.bin"
seed="${shared}/profiles/${id}.seed"
game_profile="${shared}/prepare/tools/dm/games/${id}/game.tsv"
if [ -f "${pack}/rocknix-provisional" ]; then
  [ "${ROCKNIX_PEANUTS_EXPERIMENTAL:-0}" = "1" ] || error "Experimental mode is disabled"
  profile="${pack}/profile.bin"
  seed="${pack}/profile.seed"
  game_profile="${pack}/game.tsv"
  key="$(basename "$(dirname "$(dirname "${pack}")")")"
  [[ "${key}" =~ ^[0-9a-f]{64}$ ]] || error "Invalid experimental pack path"
  capture_cache="${data_root}/experimental-packs/${key}"
  [ "${pack}" = "${capture_cache}/${id}-work/android-pack" ] || error "Invalid experimental pack location"
  data="${data_root}/experimental-saves/${id}/${key}"
  echo "Peanuts Native: experimental profile, isolated save and logs"
elif [ -f "${pack}/rocknix-custom" ]; then
  profile="${pack}/profile.bin"
  seed="${pack}/profile.seed"
  game_profile="${pack}/game.tsv"
  data="${data_root}/${id}"
else
  [ -s "${profile}" ] || error "No supported profile for ${id}"
  if [ -s "${pack}/profile.bin" ]; then profile="${pack}/profile.bin"; fi
  data="${data_root}/${id}"
fi
[ -s "${profile}" ] || error "Missing runtime profile for ${id}"
mkdir -p "${data}"/{save,temp,root,aoc,home,tmp,logs} || exit 2

# Read NAME=VALUE only; never source arbitrary shell code from settings.
loadenv() {
  [ -r "$1" ] || return 0
  local line key val
  while IFS= read -r line || [ -n "${line}" ]; do
    [[ "${line}" == *=* ]] || continue
    key="${line%%=*}"
    val="${line#*=}"
    val="${val%$'\r'}"
    [[ "${key}" =~ ^(DM_|NX_|SDL_)[A-Za-z0-9_]+$ ]] || continue
    [[ -v "${key}" ]] || export "${key}=${val}"
  done < "$1"
}
loadenv "${config}/${id}.env"
loadenv "${config}/settings.env"
fps_cap= console_mode= framegen= framegen_target= framegen_mult= framegen_flow=
if type get_setting >/dev/null 2>&1; then
  fps_cap="$(get_setting peanuts_fps_cap "${PLATFORM}" "${GAME}")"
  console_mode="$(get_setting peanuts_console_mode "${PLATFORM}" "${GAME}")"
  framegen="$(get_setting peanuts_frame_generation "${PLATFORM}" "${GAME}")"
  framegen_target="$(get_setting peanuts_frame_generation_target "${PLATFORM}" "${GAME}")"
  framegen_mult="$(get_setting peanuts_frame_generation_multiplier "${PLATFORM}" "${GAME}")"
  framegen_flow="$(get_setting peanuts_frame_generation_motion "${PLATFORM}" "${GAME}")"
fi
case "${framegen}" in
  "") ;;
  0|1) export DM_LSFG="${framegen}" ;;
  *) error "Unknown frame generation setting: ${framegen}" ;;
esac
case "${framegen_target}" in
  "") ;;
  0|60|90|120) export DM_LSFG_TARGET="${framegen_target}" ;;
  *) error "Unknown frame generation target: ${framegen_target}" ;;
esac
case "${framegen_mult}" in
  "") ;;
  2|3|4) export DM_LSFG_MULT="${framegen_mult}" ;;
  *) error "Unknown frame generation multiplier: ${framegen_mult}" ;;
esac
case "${framegen_flow}" in
  "") ;;
  25|50|75|100) export DM_LSFG_FLOW="${framegen_flow}" ;;
  *) error "Unknown frame generation motion resolution: ${framegen_flow}" ;;
esac
if [ "${DM_LSFG:-0}" = "1" ]; then
  export DM_LSFG_MULT="${DM_LSFG_MULT:-2}" DM_LSFG_TARGET="${DM_LSFG_TARGET:-0}"
  export DM_LSFG_FLOW="${DM_LSFG_FLOW:-50}"
  if [ -z "${DM_LSFG_DLL:-}" ]; then
    for dll in "/storage/roms/bios/Lossless.dll" "/storage/.local/share/Steam/steamapps/common/Lossless Scaling/Lossless.dll"; do
      if [ -f "${dll}" ] && [ -r "${dll}" ]; then export DM_LSFG_DLL="${dll}"; break; fi
    done
  fi
  [ -f "${DM_LSFG_DLL:-}" ] && [ -r "${DM_LSFG_DLL:-}" ] ||
    error "Frame generation requires your Lossless.dll in /storage/roms/bios/ or the Steam Lossless Scaling folder"
fi
if [ -n "${fps_cap}" ] || [ -n "${console_mode}" ]; then
  refresh=60
  if type output_refresh >/dev/null 2>&1; then
    detected_refresh="$(output_refresh)"
    if [[ "${detected_refresh}" =~ ^[0-9]+$ ]] && [ "${detected_refresh}" -ge 30 ] && [ "${detected_refresh}" -le 240 ]; then
      refresh="${detected_refresh}"
    else
      echo "Peanuts Native: cannot read display refresh; using 60 Hz for FPS choices" >&2
    fi
  fi
  result="$(mktemp "${data_root}/.options.XXXXXX")" || error "Cannot create Peanuts settings result"
  trap cleanup EXIT
  trap 'exit 143' TERM
  trap 'exit 130' INT
  python3 "${shared}/peanuts_options.py" "${game_profile}" "${pack}" "${fps_cap}" "${console_mode}" "${refresh}" > "${result}" ||
    error "Cannot apply Peanuts settings for ${id}"
  mapfile -d '' -t option_env < "${result}"
  [ $((${#option_env[@]} % 2)) -eq 0 ] || error "Invalid Peanuts settings result"
  for ((i=0; i<${#option_env[@]}; i+=2)); do
    [[ "${option_env[i]}" =~ ^DM_[A-Z0-9_]+$ ]] || error "Invalid Peanuts setting name"
    export "${option_env[i]}=${option_env[i+1]}"
  done
  rm -f "${result}"
  trap - EXIT TERM INT
fi
unset ROCKNIX_PEANUTS_FILL
screen=
if type get_setting >/dev/null 2>&1; then
  screen="$(get_setting peanuts_screen "${PLATFORM}" "${GAME}")"
fi
case "${screen}" in
  "") ;;
  fit|stretch|fill)
    unset DM_VK_PICTURE_ASPECT DM_ASPECT_PLAN
    export DM_VK_STRETCH=0
    if [ "${screen}" = stretch ]; then
      export DM_VK_STRETCH=1
    elif [ "${screen}" = fill ]; then
      main_build="$(awk -F '\t' '
        $1 == "build" && $2 ~ /^main=/ { count++; build = substr($2, 6) }
        END { if (count != 1 || length(build) != 32 || build ~ /[^0-9a-f]/) exit 1; print build }
      ' "${pack}/pack.tsv")" || error "Cannot determine main build for screen fill"
      aspect_plan="$(awk -F '\t' -v build="${main_build}" '
        $1 == "aspect_plan" && $2 == build {
          if (NF != 5 || $3 !~ /^(ratio_f32|width_movz|width_u32|area_width_u32|area_height_u32|nop|ratio_fmov|ratio_movz|ratio_movk)$/ ||
              $4 !~ /^m0x[0-9a-f]+$/ || length($5) != 8 || $5 ~ /[^0-9a-f]/) exit 1
          printf "%s%s,%s,%s,%s", sep, $2, $3, $4, $5
          sep = ";"
        }
      ' "${game_profile}")" || error "Invalid screen fill plan for ${id}"
      if [ -n "${aspect_plan}" ]; then
        export DM_ASPECT_PLAN="${aspect_plan}" ROCKNIX_PEANUTS_FILL=1
        echo "Peanuts Native: screen fill uses profile aspect rows; these may be untested" >&2
      else
        echo "Peanuts Native: screen fill is not supported for this build; using fit" >&2
      fi
    fi
    ;;
  *) error "Unknown screen setting: ${screen}" ;;
esac
unset DM_ROCKNIX_NVN_CAPTURE
if [ -f "${pack}/rocknix-provisional" ]; then
  exec 8>"${capture_cache}/.prepare.lock"
  flock -sn 8 || error "Experimental pack is being prepared"
  [ -f "${capture_cache}/ready.json" ] || error "Experimental pack is incomplete; launch again"
  mkdir -p "${capture_cache}/glslc_capture" "${capture_cache}/nvn_shdump" || exit 2
  export DM_GLSLC_CAPTURE="${capture_cache}/glslc_capture"
  if grep -Fxq $'rocknix_capture_only\tglslc' "${pack}/pack.tsv"; then
    echo "Peanuts Native: capture-only GLSLC run (no shader library); exit and relaunch after capture."
  fi
  # Capture at ProgramSetShaders, while control/code are readable. The old
  # debug dumper retains every control section forever; do not enable it here.
  if [ "${DM_NVN_SHDUMP:-1}" != "0" ]; then
    export DM_ROCKNIX_NVN_CAPTURE="${capture_cache}/nvn_shdump"
  fi
  unset DM_NVN_SHDUMP
fi
unset DM_GUEST_VULKAN
guest_build="$(awk -F '\t' '$1 == "guest_vulkan" {print $2}' "${game_profile}")" || error "Cannot read game profile for ${id}"
if [ -n "${guest_build}" ]; then
  [[ "${guest_build}" =~ ^[0-9a-f]{32}$ ]] || error "Invalid guest Vulkan build for ${id}"
  awk -F '\t' -v build="${guest_build}" '
    $1 == "build" && $2 ~ /^main=/ { count++; match_build = ($2 == "main=" build) }
    $1 == "mod_build" && $2 ~ /^main=/ { modified = 1 }
    END { exit !(count == 1 && match_build && !modified) }
  ' "${pack}/pack.tsv" || error "Pack is not for the registered guest Vulkan build"
  export DM_GUEST_VULKAN="${id}"
fi
export DM_LANG="${DM_LANG:-en}"
export DM_PROFILE_PATH="${profile}"
export DM_PROFILE_SEED="${seed}"
export DM_FONT_DIR="${shared}/fonts"
export DM_ROMFS="${launch[3]}"
if [ -n "${launch[4]}" ]; then export DM_NX_KEYS="${launch[4]}"; fi
export DM_SAVE="${data}/save" DM_TEMP="${data}/temp" DM_ROOT="${data}/root" DM_AOC_DIR="${data}/aoc" TMPDIR="${data}/tmp"
export HOME="${data}/home"
if [ -r /usr/share/turnip/turnip-env.sh ]; then
  . /usr/share/turnip/turnip-env.sh
  rocknix_turnip_apply peanuts-native "$(get_setting turnip_driver "${PLATFORM}" "${GAME}")"
fi

exec 9>"${data}/.running"
flock -n 9 || error "Game is already running."
find "${data}/aoc" -maxdepth 1 -type l \( -name '*.nup' -o -name '*.nsp' \) -delete
for ((i=5; i+1<${#launch[@]}; i+=2)); do
  [[ "${launch[i]}" =~ ^[0-9]+\.(nup|nsp)$ ]] || error "Invalid DLC index"
  ln -sfn "${launch[i+1]}" "${data}/aoc/${launch[i]}"
done
if type set_kill >/dev/null 2>&1; then set_kill set "-9 nxhost_peanuts"; fi
cd "${pack}" || exit 2
log="${data}/logs/$(date +%Y%m%d-%H%M%S).log"
echo "Peanuts Native: ${id}, log ${log}"
exec "${host}" "${pack}" > "${log}" 2>&1
