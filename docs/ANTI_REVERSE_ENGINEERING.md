# OpenCELST 防逆向与全平台安全加固规范

本文档记录 OpenCELST 在全平台客户端（Android / iOS / MacOS / Windows / Linux / Web）、Rust 原生扩展、FastAPI 后端与 Nginx 边缘层的防逆向与信息泄漏防护措施，以及每次 CI 发布的自动化校验门禁。

## 威胁模型

1. **静态逆向与符号还原**：攻击者通过 `jadx`、`apktool`、`Ghidra`、`IDA`、`Hopper`、`class-dump`、`nm`、`strings` 或浏览器 DevTools / Source Map 还原业务逻辑、类名、路由和内部错误上下文。
2. **构建产物调试信息泄漏**：发布包残留 `.map`、`.symbols`、`.pdb`、`.dSYM` 或未剥离的 ELF 符号表。
3. **运行时日志与备份泄漏**：Release 客户端输出 `debugPrint` / `android.util.Log` 日志，或 Android 允许 `adb backup` 导出本地数据。
4. **密钥与服务端接口探测**：客户端硬编码第三方 API Key，或后端暴露 `/docs`、`/openapi.json`、可被猜测的内部接口，或缺少标准 HTTP 安全响应头。

## 分层防护矩阵

| 层面 | 防护措施 | 实施位置 | 自动化门禁 |
| --- | --- | --- | --- |
| **Flutter 全原生端**（Android / iOS / MacOS / Windows / Linux） | AOT 编译 + `--obfuscate` + `--split-debug-info=build/symbols/<platform>`，混淆 Dart 符号并将调试映射移出发布包 | `.github/workflows/job_build_*.yml` | `server/test_autodeploy.py` 校验 5 个原生构建命令均含 `--obfuscate` 与 `--split-debug-info=` |
| **Flutter Release 日志** | `kReleaseMode` 下将 `debugPrint` 替换为空实现，避免 `logcat` / Console / DevTools 泄漏调试信息 | `lib/main.dart` | Dart 静态分析与测试 |
| **Android R8 & 清单加固** | R8 `isMinifyEnabled`/`isShrinkResources`、`-repackageclasses 'o'`、`-allowaccessmodification`、`-renamesourcefileattribute SourceFile`、移除 `SourceFile`/`LineNumberTable`、裁掉 `Log.v/d/i`；强制 `android:allowBackup="false"` 并剔除 `android:debuggable="true"` | `tools/configure_android_release.py` | `tools/test_configure_android_release.py` + CI 构建后 `--verify` 校验 `mapping.txt`、DEX `Lo/*` 重打包与 `isMinifyEnabled`/`isShrinkResources` |
| **Web 防源码还原** | 双路 Web 构建开启 `--no-source-maps`；`stamp_web_bundle.py` 在计算缓存指纹前删除所有 `*.map` / `*.symbols` 并擦除 `sourceMappingURL=` 注释 | `.github/workflows/job_build_web.yml`、`tools/stamp_web_bundle.py` | `tools/test_stamp_web_bundle.py` + CI 校验 + 线上 `/main.dart.js.map` 404 检查 |
| **Linux AppImage** | `strip --strip-unneeded` 处理 `usr/bin/opencelst` 主程序及插件/依赖 `.so`，并清理 `*.debug`/`*.symbols`；**严禁 strip `libapp.so` 与 `libflutter_linux_gtk.so`**（保留 Flutter AOT 快照所需 ELF 结构） | `tools/build_linux_appimage.py` | `tools/test_build_linux_appimage.py` + CI AppImage 验证 |
| **Windows 安装包** | 在 Inno Setup (`ISCC.exe`) 打包前删除 `build/windows/x64/runner/Release` 下全部 `*.pdb` 并断言归零 | `.github/workflows/job_build_windows.yml` | CI 打包门禁 |
| **iOS IPA / MacOS DMG** | `--obfuscate --split-debug-info` 编译后，打包前断言 `Runner.app` / `OpenCELST.app` 内不存在任何 `*.dSYM` 目录；MacOS 校验 Universal Binary + `codesign --verify --deep --strict` + entitlements | `.github/workflows/job_build_ios.yml`、`.github/workflows/job_build_macos.yml` | CI 打包门禁 |
| **Rust 原生扩展** | Release profile 启用 `opt-level = 3`、`lto = "thin"`、`codegen-units = 1`、`strip = "symbols"`（保留 unwind，以兼容 PyO3 异常转换，不设置 `panic = "abort"`） | `rust/Cargo.toml` | `cargo test` + `tools/build_rust.py` |
| **后端 API** | 零客户端硬编码密钥（运行时仅从 VPS Secret Vault 获取）；默认关闭 `/docs`、`/redoc`、`/openapi.json`（返回 404）；全局响应头 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer` | `server/app.py`、`server/secret_vault.py` | `server/test_secret_vault.py` + 部署后线上探活 |
| **Nginx 边缘层** | 阻止外部访问 `*.js.map`、`*.css.map`、`*.wasm.map`、`*.symbols`（返回 404） | `server/configure_web_cache_headers.py` | `server/test_autodeploy.py` + CI 线上探测 |

## 明确不采纳的措施（避免引入不稳定）

- **不对 `libapp.so` / `libflutter_linux_gtk.so` 执行 GNU `strip`**：会破坏 Flutter AOT snapshot 符号定位，导致 Linux 客户端启动崩溃。
- **不在 `rust/Cargo.toml` 设置 `panic = "abort"`**：PyO3 需要栈展开将 Rust panic 转换为 Python 异常，否则会导致 API 进程直接 abort。
- **不在 Nginx snippet 中添加泛化的 `location ~ /\.`**：容易与宿主机已有 vhost 配置产生重复 location 冲突，导致 `nginx -t` 失败；仅精准拦截 `js.map` / `css.map` / `wasm.map` / `symbols`。
- **不在客户端内置任何 LLM / 讯飞 / 邮件密钥**：所有敏感凭证仅留存服务端 Secret Vault，经认证代理访问。
