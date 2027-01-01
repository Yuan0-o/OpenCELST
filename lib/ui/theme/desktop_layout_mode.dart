import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'desktop_layout_platform_web.dart'
    if (dart.library.io) 'desktop_layout_platform_io.dart';

enum DesktopLayoutMode {
  auto('auto', '自动识别'),
  desktop('desktop', '电脑显示模式'),
  mobile('mobile', '手机显示模式');

  final String code;
  final String label;
  const DesktopLayoutMode(this.code, this.label);

  static DesktopLayoutMode fromCode(String? raw) {
    final k = (raw ?? '').trim().toLowerCase();
    for (final m in DesktopLayoutMode.values) {
      if (m.code == k) return m;
    }
    return DesktopLayoutMode.auto;
  }
}

/// Manages Android desktop-mode preference and one-time tablet prompt state.
class DesktopLayoutPreference extends ChangeNotifier {
  static const String modePrefsKey = 'oc_android_desktop_layout_mode_v1';
  static const String tabletPromptShownKey = 'oc_android_tablet_prompt_shown_v1';

  static final DesktopLayoutPreference shared = DesktopLayoutPreference();

  static bool? isAndroidOverrideForTest;

  static bool get isAndroidPlatform =>
      isAndroidOverrideForTest ?? (!kIsWeb && isPhysicalAndroidPlatform);

  DesktopLayoutMode _mode = DesktopLayoutMode.auto;
  bool _loaded = false;
  bool _tabletPromptShown = false;

  DesktopLayoutMode get mode => _mode;
  bool get loaded => _loaded;
  bool get tabletPromptShown => _tabletPromptShown;

  Future<void> load() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      _mode = DesktopLayoutMode.fromCode(prefs.getString(modePrefsKey));
      _tabletPromptShown = prefs.getBool(tabletPromptShownKey) ?? false;
    } catch (_) {}
    _loaded = true;
    notifyListeners();
  }

  Future<void> setMode(DesktopLayoutMode next) async {
    if (_mode == next) return;
    _mode = next;
    notifyListeners();
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(modePrefsKey, next.code);
    } catch (_) {}
  }

  Future<void> markTabletPromptShown() async {
    if (_tabletPromptShown) return;
    _tabletPromptShown = true;
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool(tabletPromptShownKey, true);
    } catch (_) {}
  }
}
