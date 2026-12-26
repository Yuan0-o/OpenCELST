# OpenCELST Design System — Modern iOS (iOS 18 / iOS 26 Liquid Glass)

All OpenCELST client platforms (Flutter Web, Android, Windows, macOS, Linux, iOS) and static sites (`opencelst.cv`, `download.opencelst.cv`, `issue.opencelst.cv`, `changelog.opencelst.cv`, `license.opencelst.cv`) share one unified design system modeled after modern iOS Liquid Glass.

- Flutter tokens: [`lib/ui/theme/ios_tokens.dart`](../lib/ui/theme/ios_tokens.dart), [`lib/ui/theme/squircle.dart`](../lib/ui/theme/squircle.dart), [`lib/ui/theme/celst_theme.dart`](../lib/ui/theme/celst_theme.dart)
- Reusable widgets: [`lib/ui/ios/`](../lib/ui/ios/ios_ui.dart)
- Landing / community CSS layer: `<style id="oc-ios-glass">` in [`landing/index.html`](../landing/index.html) and [`landing/download.html`](../landing/download.html) (automatically injected into `issue/`, `changelog/`, `license/` by [`landing/tools/build_community_pages.py`](../landing/tools/build_community_pages.py))

## 1. Semantic Color Tokens

| Token | Light | Dark | Usage |
| --- | --- | --- | --- |
| `systemBlue` (`accent`) | `#007AFF` | `#0A84FF` | Primary actions, active tabs, links |
| `systemGreen` | `#34C759` | `#30D158` | Success, confirm recording, ready status |
| `systemRed` | `#FF3B30` | `#FF453A` | Destructive actions, recording dot, 3-2-1 countdown |
| `systemOrange` | `#FF9500` | `#FF9F0A` | Warnings, fair/partial scores |
| `systemIndigo` | `#5856D6` | `#5E5CE6` | Ambient mesh accent, gradients |
| `systemTeal` | `#30B0C7` | `#40C8E0` | Secondary accent, ambient mesh |
| `systemPink` | `#FF2D55` | `#FF375F` | Subtle semantic highlight |
| `label` | `#000000` | `#FFFFFF` | Primary text |
| `secondaryLabel` | `rgba(60,60,67,.60)` | `rgba(235,235,245,.60)` | Subtitles, metadata |
| `tertiaryLabel` | `rgba(60,60,67,.30)` | `rgba(235,235,245,.30)` | Disabled hints, placeholders |
| `systemGroupedBg` (`canvasBg`) | `#F2F2F7` | `#000000` | Root canvas / shell background |
| `secondaryGroupedBg` | `#FFFFFF` | `#1C1C1E` | Opaque reading/exam cards & grouped rows |
| `tertiaryGroupedBg` | `#F2F2F7` | `#2C2C2E` | Nested insets & chips |
| `separator` | `rgba(60,60,67,.29)` | `rgba(84,84,88,.60)` | Hairline dividers |
| `fill` | `rgba(120,120,128,.20)` | `rgba(120,120,128,.36)` | Control tracks, dropdown backgrounds |
| `chrome` (72%) | `#F9F9F9` @ 72% | `#161618` @ 72% | Top bar, bottom nav bar, exam footer, `theme-color` |

## 2. Glass Material Ladder (`GlassMaterial`)

All frosted surfaces combine Gaussian blur + `saturate(1.8)` + translucent tint + hairline border + subtle top specular sheen:

| Material | Blur (`sigma`) | Light Tint | Dark Tint | Where Used |
| --- | ---: | --- | --- | --- |
| `ultraThin` | `20` | White 35% | `#1C1C1E` 35% | Lightweight badges & overlays |
| `thin` | `24` | White 50% | `#1C1C1E` 50% | Glass buttons, chips, secondary surfaces |
| `regular` | `30` | White 65% | `#1C1C1E` 62% | Hero cards, dialogs, alerts |
| `thick` | `36` | White 80% | `#1C1C1E` 78% | Popup menus, sheets |
| `chrome` | `30` | `#F9F9F9` 72% | `#161618` 72% | `CelstTopBar`, `FloatingGlassNavBar`, `CelstExamFooter` |

Performance rule: scrolling list cards MUST pass `backdrop: false` to `GlassSurface` so active `BackdropFilter` passes remain minimal. Long exam reading passages remain on opaque `secondaryGroupedBg` for readability.

## 3. Shapes, Spacing & Typography

- **Spacing**: 4pt grid (`IosSpacing`: `4 / 8 / 12 / 16 / 20 / 24 / 32 / 44`).
- **Corner Radii (Squircle via `CelstShape.squircle`)**: `8 / 12 / 16 / 22 / 28 / capsule (999)`.
- **Typography (`IosText`)**: `largeTitle` 34 … `caption2` 11, SF system stack with `NotoSansSC` / CJK fallback; timers, scores, and counters MUST use `FontFeature.tabularFigures()` / `font-variant-numeric: tabular-nums`.
- **Ambient Background (`CelstAmbientBackground`)**: 4 soft radial mesh blobs + deterministic anti-banding noise; animates on Home only and stays strictly static during exams/recording or when `disableAnimations` is active.

## 4. Controls & Motion

- **Capsule Liquid Glass Buttons (`GlassButton`)**:
  - `filled`: accent gradient + top specular highlight + colored glow shadow, wraps `ElevatedButton`.
  - `glass`: translucent thin glass capsule with hairline border, wraps `OutlinedButton`.
  - `plain`: tinted label capsule, wraps `TextButton`.
  - Press feedback: `PressableScale` springs to `0.96` (`Curves.easeOutBack`) + lightweight mobile haptics (`triggerIosHaptic`).
  - Minimum touch target: `44×44`.
- **Components in `lib/ui/ios/`**:
  - `CelstAmbientBackground`, `GlassSurface`, `GlassButton` / `PressableScale`, `CelstGroupedList` / `CelstGroupedRow`, `showCelstSheet`, `CelstAlertDialog` / `CelstAlertAction`, `CelstSegmentedControl<T>`.
- **Transitions & Scroll**: `CupertinoPageTransitionsBuilder` on all platforms, `CelstScrollBehavior` (bouncing scroll + thin scrollbar).

## 5. Accessibility & Reduced Transparency

- `ThemeController.reduceTransparency` (persisted as `opencelst_reduce_transparency_v1`, toggle in Settings -> Appearance) and Web `prefers-reduced-transparency: reduce` switch `GlassQuality.reduced`, removing `BackdropFilter` and boosting tint opacity.
- `MediaQuery.disableAnimations` / `prefers-reduced-motion: reduce` disables ambient mesh motion and press scale spring.
- Light mode uses dark status bar icons (`Brightness.dark`) over light `#F9F9F9` chrome glass; dark mode uses light icons (`Brightness.light`).

## 6. Test Finder Invariants

When updating UI styles, preserve these structures relied upon by widget tests:
- Standard button widgets: `ElevatedButton`, `OutlinedButton`, `TextButton` (e.g. `开始录音`, `再听一次`).
- `AlertDialog` inside `CelstAlertDialog`, `InkWell` segments inside `CelstSegmentedControl`, `ChoiceChip`, `Slider`, `CircularProgressIndicator`.
- `CelstTopBar` total heights: `96` (portrait) / `80` (landscape) with `Icons.arrow_back_ios_new`, `pause_rounded`, `play_arrow_rounded`, `volume_up_rounded`, `skip_next_rounded`.
- `FloatingGlassNavBar`: height `64`, **exactly 1 `BackdropFilter`**, **4 `MouseRegion`s**.
- `CelstTabHeroCard`: identical outer geometry across all 4 tabs.
- Part B 3-2-1 countdown uses `CelstColors.red`.
