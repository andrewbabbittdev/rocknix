# SPDX-License-Identifier: GPL-3.0-or-later

PKG_NAME="peanuts-native-sa"
PKG_VERSION="cd676cc6d68df43675f784ad2942ad8f6ce42a57"
PKG_LICENSE="GPL-3.0-or-later"
PKG_SITE="https://github.com/igawa6/peanuts-native"
PKG_URL="${PKG_SITE}.git"
PKG_GIT_CLONE_BRANCH="main"
PKG_DEPENDS_TARGET="toolchain llvm:host Python3:host Python3 SDL3 libxcb zlib vulkan-loader spirv-tools openssl icu ffmpeg qt6"
PKG_LONGDESC="Peanuts Native ARM64 Linux host and on-device game preparation"
PKG_TOOLCHAIN="manual"

make_target() {
  local build_dir clang_flags game profiles module
  build_dir="${PKG_BUILD}/.${TARGET_NAME}"
  clang_flags="$(printf '%s\n' "${CFLAGS}" | sed -E 's/(^|[[:space:]])-mabi=lp64([[:space:]]|$)/ /g')"
  local -a cross_opts=(
    -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_SYSTEM_NAME=Linux \
    -DCMAKE_SYSTEM_PROCESSOR=aarch64 \
    -DCMAKE_SYSROOT="${SYSROOT_PREFIX}" \
    -DCMAKE_FIND_ROOT_PATH="${SYSROOT_PREFIX}" \
    -DCMAKE_FIND_ROOT_PATH_MODE_PROGRAM=NEVER \
    -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY \
    -DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY \
    -DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=ONLY \
    -DCMAKE_C_COMPILER="${TOOLCHAIN}/bin/clang" \
    -DCMAKE_C_COMPILER_TARGET=aarch64-rocknix-linux-gnu \
    -DCMAKE_CXX_COMPILER="${TOOLCHAIN}/bin/clang++" \
    -DCMAKE_CXX_COMPILER_TARGET=aarch64-rocknix-linux-gnu \
    -DCMAKE_ASM_COMPILER="${TOOLCHAIN}/bin/clang" \
    -DCMAKE_ASM_COMPILER_TARGET=aarch64-rocknix-linux-gnu \
    -DCMAKE_AR="${TOOLCHAIN}/bin/llvm-ar" \
    -DCMAKE_RANLIB="${TOOLCHAIN}/bin/llvm-ranlib" \
    -DCMAKE_EXE_LINKER_FLAGS="-fuse-ld=lld" \
    -DCMAKE_C_FLAGS="${clang_flags}" \
    -DCMAKE_CXX_FLAGS="${clang_flags}" \
    -DCMAKE_ASM_FLAGS="${clang_flags}"
  )
  cp "${PKG_DIR}/scripts/text_input.c" "${PKG_BUILD}/linux/host/rocknix_text_input.c" || return 1
  cmake "${cross_opts[@]}" -S "${PKG_BUILD}/linux/host" -B "${build_dir}" \
    -DGAME=generic -DNX_SYSROOT="${SYSROOT_PREFIX}/usr" -DNX_LSFG=ON || return 1
  ninja -C "${build_dir}" -j"${CONCURRENCY_MAKE_LEVEL:-4}" || return 1

  cmake "${cross_opts[@]}" -S "${PKG_DIR}/scripts/text-input" -B "${build_dir}/text-input" \
    -DCMAKE_CXX_COMPILER="${TOOLCHAIN}/bin/clang++" \
    -DCMAKE_CXX_COMPILER_TARGET=aarch64-rocknix-linux-gnu \
    -DCMAKE_CXX_FLAGS="${clang_flags}" || return 1
  ninja -C "${build_dir}/text-input" -j"${CONCURRENCY_MAKE_LEVEL:-4}" || return 1

  cmake "${cross_opts[@]}" -S "${PKG_BUILD}/engine/peanuts/import" -B "${build_dir}/import" || return 1
  ninja -C "${build_dir}/import" -j"${CONCURRENCY_MAKE_LEVEL:-4}" nximport nximport_cli || return 1

  local -a cc=("${TOOLCHAIN}/bin/clang" "--target=${TARGET_NAME}" "--sysroot=${SYSROOT_PREFIX}" -fuse-ld=lld)
  local -a cxx=("${TOOLCHAIN}/bin/clang++" "--target=${TARGET_NAME}" "--sysroot=${SYSROOT_PREFIX}" -fuse-ld=lld)
  local native="${build_dir}/native"
  local rw="${PKG_BUILD}/packer/rwspin_native/rwspin.c"
  local spv="${PKG_BUILD}/packer/vk_android_spv_native/spvn.c"
  mkdir -p "${native}"
  "${cc[@]}" -shared -fPIC -O2 -std=gnu11 -fvisibility=hidden \
    "-DRWS_SOURCE=\"$(sha256sum "${rw}" | cut -d' ' -f1)\"" -o "${native}/libdmsh_rwspin.so" "${rw}" || return 1
  "${cc[@]}" -shared -fPIC -O2 -std=gnu11 -fvisibility=hidden \
    "-DSPVN_SOURCE=\"$(sha256sum "${spv}" | cut -d' ' -f1)\"" -o "${native}/libdmsh_spvn.so" "${spv}" || return 1
  for module in nxaes nxyaz0; do
    "${cc[@]}" -shared -fPIC -O2 -I"${SYSROOT_PREFIX}/usr/include/python3.14" \
      -o "${native}/_${module}.so" "${PKG_BUILD}/engine/peanuts/pack_worker/${module}.c" || return 1
  done
  sh "${PKG_BUILD}/third_party/ooz/build.sh" "${native}/unoodle" "${cxx[@]}" || return 1

  python3 "${PKG_DIR}/scripts/stage_prepare.py" "${PKG_BUILD}" "${build_dir}/prepare" "${SOURCES}/${PKG_NAME}/runtime" || return 1

  profiles="${build_dir}/profiles"
  mkdir -p "${profiles}"
  while IFS= read -r game; do
    [[ "${game}" =~ ^[0-9A-F]{16}$ ]] || return 1
    python3 "${PKG_BUILD}/engine/peanuts/profile/gen_runtime_profile.py" profile "${game}" "${profiles}/${game}.profile.bin" || return 1
    python3 "${PKG_BUILD}/engine/peanuts/profile/gen_runtime_profile.py" seed "${game}" "${profiles}/${game}.seed" || return 1
  done < "${PKG_BUILD}/release/release-titles.txt"
}

makeinstall_target() {
  local build_dir="${PKG_BUILD}/.${TARGET_NAME}"
  install -Dm755 "${build_dir}/nxhost_generic" "${INSTALL}/usr/bin/nxhost_peanuts" || return 1
  for module in "${build_dir}"/libpn_mod_*.so; do
    install -Dm755 "${module}" "${INSTALL}/usr/lib/$(basename "${module}")" || return 1
  done
  install -Dm755 "${build_dir}/text-input/peanuts-text-input" "${INSTALL}/usr/bin/peanuts-text-input" || return 1
  install -Dm755 "${build_dir}/text-input/peanuts-prepare-progress" "${INSTALL}/usr/bin/peanuts-prepare-progress" || return 1
  local shared="${INSTALL}/usr/share/peanuts-native"
  install -Dm755 "${build_dir}/import/nximport_cli" "${shared}/bin/nximport_cli" || return 1
  install -Dm755 "${build_dir}/import/libnximport.so" "${shared}/lib/libnximport.so" || return 1
  install -Dm755 "${build_dir}/native/unoodle" "${shared}/bin/unoodle" || return 1
  install -Dm755 "${build_dir}/native/libdmsh_rwspin.so" "${shared}/lib/libdmsh_rwspin.so" || return 1
  install -Dm755 "${build_dir}/native/libdmsh_spvn.so" "${shared}/lib/libdmsh_spvn.so" || return 1
  mkdir -p "${shared}/prepare"
  cp -a "${build_dir}/prepare/." "${shared}/prepare/" || return 1
  install -Dm755 "${build_dir}/native/_nxaes.so" "${shared}/prepare/python/_nxaes.so" || return 1
  install -Dm755 "${build_dir}/native/_nxyaz0.so" "${shared}/prepare/python/_nxyaz0.so" || return 1
  install -Dm644 "${PKG_DIR}/scripts/prepare_peanuts.py" "${shared}/prepare_peanuts.py" || return 1
  install -Dm644 "${PKG_DIR}/scripts/provisional_peanuts.py" "${shared}/provisional_peanuts.py" || return 1
  install -Dm644 "${PKG_DIR}/scripts/peanuts_options.py" "${shared}/peanuts_options.py" || return 1
  install -Dm755 "${PKG_DIR}/scripts/start_peanuts-native.sh" "${INSTALL}/usr/bin/start_peanuts-native.sh" || return 1
  mkdir -p "${INSTALL}/usr/share/peanuts-native/profiles"
  cp -a "${build_dir}/profiles/." "${INSTALL}/usr/share/peanuts-native/profiles/"
  install -Dm644 "${PKG_BUILD}/third_party/fonts/NotoSans-Regular-subset.ttf" "${INSTALL}/usr/share/peanuts-native/fonts/standard.ttf" || return 1
  install -Dm644 "${PKG_BUILD}/third_party/fonts/OFL.txt" "${INSTALL}/usr/share/peanuts-native/fonts/OFL.txt" || return 1
  install -Dm644 "${PKG_BUILD}/third_party/zerofg/LICENSE" "${shared}/licenses/zerofg/LICENSE" || return 1
  install -Dm644 "${PKG_BUILD}/third_party/zerofg/ATTRIBUTION.md" "${shared}/licenses/zerofg/ATTRIBUTION.md" || return 1
  printf 'commit %s\nversion 0.2.3-1\n' "${PKG_VERSION}" > "${INSTALL}/usr/share/peanuts-native/source"
}
