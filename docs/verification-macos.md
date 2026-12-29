# macOS ARM64 构建与验证记录（v3.7.2）

验证日期：2026-12-30。基于官方 v3.7.2（提交 `ff08985`，适配 CPR 3.70.0 正式版 / RPC v9，SDK 固定提交 `e110812f`）。插件版本、宿主兼容范围 `>=3.70.0-rc.4, <=3.70.0`、RPC v9 协议、`middleware v7` 与业务代码均与官方 v3.7.2 相同；改动只涉及构建脚本、工作流、文档和内置指纹库数据。

## 改动

- `.github/workflows/build.yml`：`build` 矩阵新增 `aarch64-apple-darwin`（`ubuntu-24.04` 容器），在 Linux runner 上交叉编译，不使用 macOS runner。容器内通过 `python3 -m pip install ziglang==0.17.1` 提供 zig，`cargo install cargo-zigbuild --locked --version 0.25.1` 安装封装工具，`rustup target add aarch64-apple-darwin` 添加目标。该目标的 `Run packaged RPC regressions` 步骤跳过（Linux 无法执行 Mach-O），两个 Linux 目标仍运行完整回归。发布任务等待三个目标，并校验三份安装包及其 `.sha256`。
- `scripts/package.sh`：`aarch64-apple-darwin` 在 Apple Silicon 上原生 `cargo build`；在其他主机（CI 的 Linux）上用 `MACOSX_DEPLOYMENT_TARGET=11.0 cargo zigbuild --target aarch64-apple-darwin` 交叉链接，由 zig 链接器写入 ad-hoc 代码签名。zig 自带 `libSystem` 但不含 Apple 框架 stub，而 rustc 默认传 `-framework CoreFoundation`；非 macOS 主机上脚本把 `SDKROOT` 指向仓库内 `scripts/apple-sdk`，其中只有列出安装名的 CoreFoundation stub（二进制不引用任何 CoreFoundation 符号，运行期由系统加载真实框架）。
- `scripts/verify_artifact.py`：新增 `aarch64-apple-darwin` 目标，核对清单 `package.target` 为 `{"os":"macos","architecture":"aarch64"}`、64 位小端 Mach-O、`CPU_TYPE_ARM64`、`MH_EXECUTE`、`LC_CODE_SIGNATURE` 与主程序可执行权限；主机无法执行该二进制（Linux 上的交叉产物）时跳过进程内评分的运行时检查并输出 `runtimeCheck` 说明，在 macOS 主机上照常执行。
- `scripts/protocol_smoke.py`：无 `/proc` 的 macOS 上用 `pgrep -P` 获取插件子进程，Linux 仍读取 `/proc/<pid>/task/<pid>/children`。
- `scripts/collect_licenses.py`：修正每次运行在标记前多一个换行的问题，重复生成的 `legal/THIRD_PARTY.txt` 字节一致。
- `vendor/lmfpd/data/`：内置指纹库更新为上游 2026-12-27 数据（`built_at` `2026-12-27T08:59:18.383Z`），90 个模型，较官方 v3.7.2 的 2026-12-18 数据（84 个模型）新增 `claude-opus-5.6`、`claude-sonnet-5.6`、`mistral-5-flash`、`mistral-5-nano`、`kimi-k3.2-flash`、`hy4.1-flash`。`shared_detector.bin` SHA-256 为 `687a5804fc184ea7f714825363e85f2e4a94cd57f0d0d59c41dcc11ecf275512`，数据格式仍为 `lmfpd-data-v1` / `shared-detector-v2`；`vendor/lmfpd/SOURCE.json` 的 `detectorSha256` 同步更新，评分代码（lm-detector 提交 `70159b75`）与 `vendor/lmfpd/legacy/` 不变。
- `README.md`、`docs/development.md`、`docs/releases/v3.7.2.md`：补充 macOS ARM64 平台、交叉编译步骤与发布说明。

## 工作流运行

Fork 内推送未自动触发工作流，两次运行均通过 `workflow_dispatch` API 触发：

| 运行 | 引用 | 提交 | 结果 |
| --- | --- | --- | --- |
| [52610074919](https://github.com/2FA-Studio/cpr-jzjc/actions/runs/52610074919) | `main` | `8ac396e` | 三个构建任务成功：Linux 两个目标通过完整打包后 RPC 回归；`aarch64-apple-darwin` 交叉构建并通过包校验（Linux 上跳过运行时评分）。分支运行，发布任务跳过 |
| [52611107711](https://github.com/2FA-Studio/cpr-jzjc/actions/runs/52611107711) | `refs/tags/v3.7.2` | `8ac396e` | 三个目标以 `CPR_RELEASE_BUILD=1` 重新构建，`Publish all architectures` 成功，发布 [Release v3.7.2](https://github.com/2FA-Studio/cpr-jzjc/releases/tag/v3.7.2)（非 Draft、非 Pre-release，6 个附件） |

## 发布附件

| 目标 | 大小（字节） | SHA-256 |
| --- | --- | --- |
| `aarch64-apple-darwin` | 15,260,252 | `24b7b3680b13cdfde538009296de4202336162e1b2a795636bf1610c275b0122` |
| `x86_64-unknown-linux-gnu` | 15,470,483 | `d169209a160041d2bf388998c2be9c117340339077fecc479242e6703cdd31f0` |
| `aarch64-unknown-linux-gnu` | 15,288,997 | `5cfbce945c2111768c7f7c19afb050581220d5c3921ad37d690cafd02ce07999` |

从 Release 公开地址下载三份 `.tar.gz` 与 `.sha256`，`shasum -a 256 -c` 全部通过。

## 本机验证（Apple Silicon，macOS 15.7.1 / 24G231）

- 对 Release 附件 `personal.modeltrace-health-3.7.2-aarch64-apple-darwin.tar.gz` 运行 `scripts/verify_artifact.py`：通过，包与资源摘要、静态页面引用、`package.target`、Mach-O 校验、可执行权限全部满足，并完成进程内启动评分（`inProcessScoring: true`，`models: 90`）。
- `otool -L`：只链接系统库 `CoreFoundation`（compatibility 150.0.0 / current 3502.1.255）、`libSystem.B.dylib`、`libcharset.1.dylib`、`libiconv.2.dylib`；`LC_BUILD_VERSION` 为 `minos 11.0`；`codesign --verify` 通过（ad-hoc，linker-signed）。
- 对 CI 交叉构建的包内二进制运行完整 `scripts/protocol_smoke.py --binary ...`：181 项全部通过，478.645 秒。
- 本地（macOS）流水线另验证：`cargo fmt --check`、`cargo clippy --all-targets -D warnings`、`cargo test`（41 项单元测试 + 1 项宿主兼容测试）、前端 `vue-tsc` + Vite 构建、`node scripts/api_smoke.mjs`；以模拟无 macOS SDK（失败的 `xcrun` + `SDKROOT=scripts/apple-sdk`）的 zig 交叉链接产物同样通过 `verify_artifact.py` 的进程内评分。

## 验证边界

- 未在真实 CPR 3.70.0 macOS 宿主上完成上传、启用和页面操作验证：构建环境未运行 Docker，缺少 PostgreSQL 与 Redis。宿主侧按 CPR 3.70.0 源码核对平台匹配（`std::env::consts::OS` / `ARCH` 为 `macos` / `aarch64`，与 `cpr-plugin` 写入的 `package.target` 一致），Release 回归使用仓库自带的模拟宿主。
- SDK 固定提交的 `cpr-plugin` 只接受 `aarch64-apple-darwin`，不提供 Intel macOS（`x86_64-apple-darwin`）安装包。
- 二进制声明 `minos 11.0`，但只在 macOS 15.7.1 的 Apple Silicon 上实测，未在 macOS 11–14 上运行。
- zig 链接器每次生成不同的 `LC_UUID`（其余内容相同），所以不同次运行的二进制和安装包 SHA-256 可能不同；Release 附件的摘要以上表为准。
- Linux runner 不能执行 Mach-O，macOS 包的运行期检查由本机 Apple Silicon 补做；Linux 安装包由 CI 运行完整 RPC 回归。
