#!/usr/bin/env bash
set -euo pipefail
task_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$task_root"
target="${CPR_TARGET:-x86_64-unknown-linux-gnu}"
case "$target" in
  x86_64-unknown-linux-gnu|aarch64-unknown-linux-gnu|aarch64-apple-darwin) ;;
  *) echo "Unsupported CPR_TARGET: $target" >&2; exit 2 ;;
esac
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend build
if [[ "${CPR_RELEASE_BUILD:-0}" != "1" ]]; then
  cargo fmt --manifest-path backend/Cargo.toml --check
  cargo test --manifest-path backend/Cargo.toml --locked
  cargo clippy --manifest-path backend/Cargo.toml --locked --all-targets -- -D warnings
  node scripts/api_smoke.mjs
fi
python3 scripts/collect_licenses.py
if [[ "$target" == *-apple-darwin ]]; then
  # Native on a matching Mac; otherwise cross-link with zig (e.g. Linux CI). 11.0 matches the native deployment target.
  if [[ "$(uname -s)" == Darwin && "$(rustc -vV | sed -n 's/^host: //p')" == "$target" ]]; then
    cargo build --manifest-path backend/Cargo.toml --locked --release --target "$target"
  elif command -v cargo-zigbuild >/dev/null 2>&1 && command -v zig >/dev/null 2>&1; then
    # zig bundles libSystem but no Apple frameworks, and rustc links CoreFoundation by default.
    # scripts/apple-sdk only carries its install name: the binary imports no CoreFoundation symbols.
    if [[ "$(uname -s)" != Darwin ]]; then
      export SDKROOT="${SDKROOT:-$task_root/scripts/apple-sdk}"
    fi
    MACOSX_DEPLOYMENT_TARGET=11.0 cargo zigbuild --manifest-path backend/Cargo.toml --locked --release --target "$target"
  else
    echo "macOS targets require a matching Apple Silicon host, or cargo-zigbuild with zig on Linux" >&2
    exit 2
  fi
elif command -v cargo-zigbuild >/dev/null 2>&1; then
  cargo zigbuild --manifest-path backend/Cargo.toml --locked --release --target "${target}.2.36"
elif [[ "${CPR_NATIVE_BUILD:-0}" == "1" ]]; then
  [[ "$(rustc -vV | sed -n 's/^host: //p')" == "$target" ]] || { echo "Native build requires a matching host target" >&2; exit 2; }
  python3 - <<'PY'
import platform
libc, version = platform.libc_ver()
assert libc == 'glibc' and tuple(map(int, version.split('.'))) <= (2, 36), 'Use glibc <=2.36 or cargo-zigbuild for portable packages'
PY
  cargo build --manifest-path backend/Cargo.toml --locked --release --target "$target"
else
  echo "cargo-zigbuild is required, or set CPR_NATIVE_BUILD=1 on a native target host" >&2
  exit 2
fi
cpr-plugin package --manifest plugin.json --binary "backend/target/$target/release/modeltrace-health" --target "$target" --resource-map web=frontend/dist --output-dir dist
task_version="$(python3 -c 'import json; print(json.load(open("plugin.json"))["version"])')"
python3 scripts/verify_artifact.py "dist/personal.modeltrace-health-${task_version}-${target}.tar.gz" "$target"
