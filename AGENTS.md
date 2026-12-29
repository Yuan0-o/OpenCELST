# OpenCELST Agent Guidelines

## UI Standard (Permanent Rule)
- Every UI change across Flutter (Web, Android, Windows, macOS, Linux, iOS) and static sites (`landing/`) **must** follow the modern iOS (iOS 18 / iOS 26 Liquid Glass) standard documented in [`docs/DESIGN_SYSTEM.md`](docs/DESIGN_SYSTEM.md).
- Always use tokens from `lib/ui/theme/ios_tokens.dart`, `lib/ui/theme/squircle.dart`, `lib/ui/theme/celst_theme.dart`, and components from `lib/ui/ios/`. Do not introduce hardcoded hex colors, sharp-corner cards, or Material-default chrome.
- Always support both light and dark modes, OS-level reduced transparency (`MediaQuery.highContrast` / `prefers-reduced-transparency` — no in-app switch), and `disableAnimations` / `prefers-reduced-motion`.
- **Never** show browser/OS blue focus outline boxes or tap highlight rectangles anywhere on click/tap across Web or static sites (`-webkit-tap-highlight-color: transparent !important; outline: none !important;`).
- External / dynamic text (papers, AI outputs, grading feedback) must call `GlyphGuard.ensure(...)` before entering UI, and all repo text must pass `python3 tools/check_font_coverage.py`.
- Preserve widget test finder invariants listed in `docs/DESIGN_SYSTEM.md` §6.

## Exam Papers & Media Distribution
- Built-in catalog contains **48 real papers (2016–2026)**: 47 extracted papers plus `2018-E`, ordered newest-first (`2026-A` first).
- Part A 720p videos and 2020/2026 Part B/C audio are distributed from VPS `/var/www/opencelst-media` via Nginx `location ^~ /media/` on `api.opencelst.cv` (primary) and `app.opencelst.cv` (backup).
- The media archive is hosted as a GitHub **prerelease** tag (`media-2016-2026`) so `/releases/latest` always resolves to the latest app build.

## Versioning & Packaging
- Keep the displayed app version as `0.0.1` unless the user explicitly asks to bump it.
- Maintain a **single** rolling `preview` GitHub Release (`tag: preview`, `--prerelease`) for all Alpha builds, where new builds replace old builds and update the `preview` tag ref. Pushing to `main` automatically deploys Web/VPS and updates `preview`.
- Each stable version gets its own dedicated official GitHub Release (`tag: vX.Y.Z`, non-prerelease, marked `--latest`), triggered via `workflow_dispatch` (`channel=stable`, `version=X.Y.Z`) or pushing tag `vX.Y.Z`. Website downloads (`opencelst.cv/download`) only pull the latest stable release.
- Keep the existing `0.0.1` (`latest`) GitHub Release untouched until the user confirms `1.0.0` is released and requests deleting it.
- Standardized paper package extension is plain `.zip` — never reintroduce legacy double-extension filenames or references anywhere in the repo.
- Never commit or print API keys, tokens, or SSH credentials.

## Verification & Deployment
- Large binary resources (fonts, brand icons, bundled audio, server BGM, UI preview screenshots) live in the private repo `Yuan0-o/OpenCELST-resources` and are gitignored locally; CI fetches them via `OPENCELST_RESOURCES_TOKEN`, and local fetches use `OPENCELST_RESOURCES_TOKEN=... python3 tools/fetch_resources.py --groups app,server` or `--source-dir ../OpenCELST-resources`.
- Backend & tooling unit tests:
  - `python3 tools/check_font_coverage.py`
  - `python3 -m unittest discover -s server -p "test_*.py"`
  - `python3 -m unittest discover -s tools -p "test_*.py"`
  - `bash -n server/deploy_remote.sh`
- Keep `.github/workflows/build_release.yml` at exactly 7 `flutter build` commands and keep `deploy-vps` dependent on all 7 upstream jobs.
- When editing `landing/index.html` or `landing/download.html`, preserve all markers extracted by `landing/tools/build_community_pages.py`, then re-run `python3 landing/tools/build_community_pages.py`.

- 考试模式与自由练习无特殊说明一概同一标准（Evander Y. Zhao 2026-12-29）。
