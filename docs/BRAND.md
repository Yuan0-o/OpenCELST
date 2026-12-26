# OpenCELST 品牌规范与资产说明

本文件记录 **OpenCELST** 品牌标识资产、官方配色、多平台图标生成命令以及线上展示入口。

## 1. 品牌资产清单 (`assets/brand/`)

| 文件 | 规格 | 用途 |
| --- | --- | --- |
| `assets/brand/logo.png` | `1024×1024` RGBA PNG（外圈透明、气泡内保持纯白） | README 顶部居中展示、Flutter 应用内顶栏/首页、Web/Linux 源图、介绍页 Hero |
| `assets/brand/logo-square.png` | `1024×1024` RGB PNG（纯白底、无透明通道） | iOS App Store 及要求不透明正方形 PNG 的分发场景 |
| `assets/brand/app_icon.ico` | 多分辨率 ICO（`16/24/32/48/64/128/256`） | Windows 可执行文件与 Inno Setup 安装包 (`tools/OpenCELST.iss`) |
| `assets/brand/og-card.png` | `1280×640` RGB PNG | OpenGraph / Twitter Card / GitHub 仓库 Social preview |

## 2. 官方配色

| 名称 | 色值 | 用途 |
| --- | --- | --- |
| Primary Blue | `#1F72D4` | `theme-color`、顶栏主色、主按钮 |
| Primary Dark | `#1557A8` | 标题文字、顶栏渐变深色端 |
| Canvas BG | `#F4F7FB` | 应用画布与 Web `background_color` |
| Soft Blue | `#EBF2FC` / `#EFF6FF` | 卡片底纹、标签背景 |
| Card Border | `#DCE4EE` | 卡片与分隔线 |

## 3. 多平台图标自动生成与校验

项目使用 [tools/apply_brand_icons.py](../tools/apply_brand_icons.py)（Python 3 + Pillow）在 CI 或本地 `flutter create` 之后自动同步所有平台图标与元数据：

```bash
# 从原始源图重新生成 assets/brand/ 基准资产
python3 tools/apply_brand_icons.py --generate-brand --source /path/to/logo.png --root .

# 应用并校验全部 6 个平台（Web / Android / iOS / macOS / Windows / Linux）
python3 tools/apply_brand_icons.py --root . --platforms web android ios macos windows linux --verify
```

覆盖范围：
- **Web**：`favicon.png`、`favicon.ico`、`icons/favicon-16x16.png`、`icons/favicon-48x48.png`、`Icon-192/512.png`、`Icon-maskable-192/512.png`、`icons/apple-touch-icon.png`、根目录兜底 `apple-touch-icon.png`、`logo.png`、`og-card.png`、`index.html` 与 `manifest.json`（图标与 manifest 引用自动附带 `?v=<hash>` 缓存破除参数）
- **Android**：`mdpi`～`xxxhdpi` 的 `ic_launcher`、`ic_launcher_round`、自适应前景（60% 安全区）与 Android 13+ Material You 单色图标 `ic_launcher_monochrome`，以及 `ic_launcher_background.xml` / `mipmap-anydpi-v26/*.xml` / `AndroidManifest.xml`
- **iOS**：`AppIcon.appiconset` 全部 15 张无透明通道 RGB PNG 与 `Contents.json`（若存在 `LaunchImage.imageset` 同步生成）
- **macOS**：`AppIcon.appiconset` 全部 7 张带 Big Sur+ 圆角白底矩形的 RGBA PNG（16～1024px）与 `Contents.json`
- **Windows**：`windows/runner/resources/app_icon.ico` 及 Inno Setup 安装器图标
- **Linux**：`linux/runner/resources/app_icon.png`、8 尺寸 Freedesktop hicolor 图标、`cv.opencelst.app.desktop` 与窗口标题

## 4. 线上入口与预留介绍页

- 在线应用：`https://opencelst.cv/` / `https://yuan0-o.github.io/OpenCELST/`
- 预留介绍页：`https://opencelst.cv/intro/` / `https://yuan0-o.github.io/OpenCELST/intro/`（源文件位于 [docs/intro/index.html](./intro/index.html)，由 CI 自动拷贝至 `build/web/intro/`）

## 5. GitHub 仓库 Social preview 设置

GitHub API 暂不支持自动上传仓库 Social preview 图片，如需在社交媒体分享仓库链接时显示品牌卡片，可手动一键上传：

1. 打开仓库 **Settings → General → Social preview → Edit → Upload an image...**
2. 选择 `assets/brand/og-card.png`（`1280×640`）并保存。
