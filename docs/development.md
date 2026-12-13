# Development

## Repository layout

- `package/*/Makefile`: package sources, versions, library names, and features.
- `package/rust-library.mk`: shared Rust compilation and installation rules.
- `.github/scripts/run-sdk.sh` and `.github/scripts/build-sdk.sh`: SDK setup, compilation, and ARM64 load checks.
- `.github/scripts/publish-apks.sh`: latest-only APK publishing.
- `.github/scripts/update-versions.py`: upstream checks and version updates.

## Compatibility checks

Run the repository checks from the project root.

    python3 -m unittest discover -s .github/scripts -p 'test_*.py'
    python3 .github/scripts/check_repository.py

The package Makefiles pin release commits and SHA-256 checksums. Run
`python3 .github/scripts/update-versions.py --replay protun-openwrt` or
`--replay tailscale-rs` in a disposable checkout to prepare a test revision.
Replay validates the archive, applies the package patches, resolves the
checked-in lockfile for ARM64 musl and increments the package revision.
For Proton, the Muon crate must match the recipe checksum before applying
`muon-account-sdk.patch`.

Build both packages in the [OpenWrt SDK](building.md). Test the ARM64 client
and controller contracts. For Tailscale, compare the installed header with
the staged header, then link the C consumer against the staged library and
run it with the APK library. Keep the previous consumer as a compatibility
check when the example changes.

## Refreshing a pinned dependency

Use the Rust version in `.github/scripts/sdk.env`. Select one package and
one or more exact dependency versions in its workspace.

    python3 .github/scripts/update-versions.py --refresh-protun-lock crate@old-version=new-version
    python3 .github/scripts/update-versions.py --refresh-tailscale-lock crate@old-version=new-version

Repeat the selected option for additional dependencies. A lockfile change
increments the package revision without changing the source archive.
The dependency check compares crates.io checksums and withdrawal flags
with the Cargo registry index. A targeted refresh must pass a second scan
and ARM64 dependency resolution. Verify both APKs after changing a lockfile.
