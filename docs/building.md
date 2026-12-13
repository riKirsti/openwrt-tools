# Build and package

The SDK tag and Rust version are pinned in `.github/scripts/sdk.env`.
The **Build OpenWrt tools APKs** workflow builds and tests both packages.
The `build/` directory holds one APK per package, named with its version
and release counter.

Select the build mode in `.github/workflows/sdk-build.yml`. `runtime` mode uses optimization level 3 and
ThinLTO. `fast` mode uses optimization level 1 with LTO disabled.

CI uses prebuilt Rust with the OpenWrt linker and caches downloads and compilation
outputs. Building this feed outside CI requires a compatible Rust toolchain and
the OpenWrt packages feed's Rust helpers.

CI checks the APKs under ARM64 emulation. See [Proton deployment](stealth.md) for router and VPN checks.
