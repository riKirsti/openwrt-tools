#!/usr/bin/env bash
set -euo pipefail
: "${APK_DIR:?Missing APK directory}"
: "${PUBLISH_BRANCH:=main}"
case "$PUBLISH_BRANCH" in main|proton-stealth-integration) ;; *) echo 'Unexpected publishing branch' >&2; exit 1;; esac
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
test "$(git rev-parse HEAD)" = "${GITHUB_SHA:?Missing build commit}"
(
  cd "$APK_DIR"
  test "$(sed -n '1p' provenance.txt)" = "$GITHUB_SHA"
  test "$(sed -n '2p' provenance.txt)" = "${PATCH_SHA:-}"
  test ! -L toolchain.txt
  test "$(wc -l < toolchain.txt)" = 3
  sed -n '1p' toolchain.txt | grep -Ex 'ghcr[.]io/openwrt/sdk@sha256:[0-9a-f]{64}'
  sed -n '2p' toolchain.txt | grep -Ex '[0-9]+[.][0-9]+[.][0-9]+'
  sed -n '3p' toolchain.txt | grep -Ex '[0-9a-f]{40}'
  diff <(tail -n +3 provenance.txt) <(sha256sum -- *.apk)
)
shopt -s nullglob
package_names=()
for recipe in package/*/Makefile; do
  package=${recipe%/Makefile}
  package_names+=("${package##*/}")
done
if (( ${#package_names[@]} == 0 )); then
  echo 'No package recipes found' >&2
  exit 1
fi
apks=()
for package in "${package_names[@]}"; do
  matches=("$APK_DIR"/"$package"-*.apk)
  if (( ${#matches[@]} != 1 )) || [[ ! -s ${matches[0]} ]]; then
    echo "Expected exactly one nonempty $package APK to publish" >&2
    exit 1
  fi
  recipe="package/$package/Makefile"
  version=$(sed -n 's/^PKG_VERSION:=//p' "$recipe")
  revision=$(sed -n 's/^PKG_RELEASE:=//p' "$recipe")
  expected="$APK_DIR/$package-$version-r$revision.apk"
  if [[ ${matches[0]} != "$expected" || -L "$expected" ]]; then
    echo "APK does not match the $package recipe" >&2
    exit 1
  fi
  apks+=("$expected")
done
all=("$APK_DIR"/*.apk)
(( ${#all[@]} == ${#apks[@]} )) || exit 1
mkdir -p build
for package in "${package_names[@]}"; do
  previous_packages=(build/"$package"-*.apk)
  if (( ${#previous_packages[@]} )); then
    rm -- "${previous_packages[@]}"
  fi
done
cp -- "${apks[@]}" build/
(cd build && sha256sum -- *.apk > SHA256SUMS)
cp -- "$APK_DIR/toolchain.txt" build/toolchain.txt
git add -- build/
if git diff --cached --quiet; then
  echo 'The APKs in build/ are already up to date'
  exit 0
fi
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
if [[ -n ${PATCH_SHA:-} ]]; then
  git commit -m 'Update verified OpenWrt sources and APKs'
else
  git commit -m 'Update tools APKs in build/'
fi
bash .github/scripts/push-qualified.sh "$PUBLISH_BRANCH"
