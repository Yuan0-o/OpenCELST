import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../ios/universal_particle_layer.dart';
import '../ios/vector_draw_engine.dart';

class FeaturedThemeColors {
  final Color accent;
  final Color accentDark;
  final Color accentSoft;
  final Color accentBorder;
  final Color canvasBg;
  final Color blob1;
  final Color blob2;
  final Color blob3;
  final Color blob4;

  const FeaturedThemeColors({
    required this.accent,
    required this.accentDark,
    required this.accentSoft,
    required this.accentBorder,
    required this.canvasBg,
    required this.blob1,
    required this.blob2,
    required this.blob3,
    required this.blob4,
  });

  static Color? _parseHex(Object? raw) {
    if (raw is! String) return null;
    final hex = raw.trim().replaceFirst('#', '');
    if (hex.length == 6) {
      final val = int.tryParse('FF$hex', radix: 16);
      return val != null ? Color(val) : null;
    }
    if (hex.length == 8) {
      final val = int.tryParse(hex, radix: 16);
      return val != null ? Color(val) : null;
    }
    return null;
  }

  static String _toHex(Color c) {
    final argb = c.toARGB32();
    return '#${argb.toRadixString(16).padLeft(8, '0').toUpperCase()}';
  }

  factory FeaturedThemeColors.fromJson(
    Map<String, dynamic> json,
    FeaturedThemeColors fallback,
  ) {
    return FeaturedThemeColors(
      accent: _parseHex(json['accent']) ?? fallback.accent,
      accentDark: _parseHex(json['accentDark']) ?? fallback.accentDark,
      accentSoft: _parseHex(json['accentSoft']) ?? fallback.accentSoft,
      accentBorder: _parseHex(json['accentBorder']) ?? fallback.accentBorder,
      canvasBg: _parseHex(json['canvasBg']) ?? fallback.canvasBg,
      blob1: _parseHex(json['blob1']) ?? fallback.blob1,
      blob2: _parseHex(json['blob2']) ?? fallback.blob2,
      blob3: _parseHex(json['blob3']) ?? fallback.blob3,
      blob4: _parseHex(json['blob4']) ?? fallback.blob4,
    );
  }

  Map<String, dynamic> toJson() => {
        'accent': _toHex(accent),
        'accentDark': _toHex(accentDark),
        'accentSoft': _toHex(accentSoft),
        'accentBorder': _toHex(accentBorder),
        'canvasBg': _toHex(canvasBg),
        'blob1': _toHex(blob1),
        'blob2': _toHex(blob2),
        'blob3': _toHex(blob3),
        'blob4': _toHex(blob4),
      };
}

/// Server-updatable seasonal/limited featured theme configuration.
///
/// Ships with a refined New Year 2027 preset (crimson vermilion + champagne gold
/// in light mode; obsidian lacquer + glowing crimson + gilded gold in dark mode)
/// adhering strictly to modern iOS Liquid Glass readability & contrast standards.
class FeaturedFireworksConfig {
  final bool enabled;
  final double opacityLight;
  final double opacityDark;
  final double burstPeriodSec;
  final int maxConcurrent;
  final List<Color> colors;

  const FeaturedFireworksConfig({
    this.enabled = true,
    this.opacityLight = 0.56,
    this.opacityDark = 0.72,
    this.burstPeriodSec = 4.4,
    this.maxConcurrent = 6,
    this.colors = const [
      Color(0xFFFF453A),
      Color(0xFFFFD60A),
      Color(0xFFFF9F0A),
      Color(0xFFFF375F),
      Color(0xFF64D2FF),
      Color(0xFFBF5AF2),
    ],
  });

  factory FeaturedFireworksConfig.fromJson(Map<String, dynamic> json) {
    final rawColors = json['colors'];
    final parsedColors = <Color>[];
    if (rawColors is List) {
      for (final c in rawColors) {
        final col = FeaturedThemeColors._parseHex(c);
        if (col != null) parsedColors.add(col);
      }
    }
    return FeaturedFireworksConfig(
      enabled: json['enabled'] != false,
      opacityLight: ((json['opacityLight'] as num?)?.toDouble() ?? 0.56).clamp(0.1, 1.0),
      opacityDark: ((json['opacityDark'] as num?)?.toDouble() ?? 0.72).clamp(0.1, 1.0),
      burstPeriodSec: ((json['burstPeriodSec'] as num?)?.toDouble() ?? 4.4).clamp(2.2, 12.0),
      maxConcurrent: ((json['maxConcurrent'] as num?)?.toInt() ?? 6).clamp(2, 10),
      colors: parsedColors.isNotEmpty
          ? parsedColors
          : const FeaturedFireworksConfig().colors,
    );
  }

  Map<String, dynamic> toJson() => {
        'enabled': enabled,
        'opacityLight': opacityLight,
        'opacityDark': opacityDark,
        'burstPeriodSec': burstPeriodSec,
        'maxConcurrent': maxConcurrent,
        'colors': colors.map(FeaturedThemeColors._toHex).toList(growable: false),
      };

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) return true;
    return other is FeaturedFireworksConfig &&
        other.enabled == enabled &&
        other.opacityLight == opacityLight &&
        other.opacityDark == opacityDark &&
        other.burstPeriodSec == burstPeriodSec &&
        other.maxConcurrent == maxConcurrent &&
        listEquals(other.colors, colors);
  }

  @override
  int get hashCode => Object.hash(
        enabled,
        opacityLight,
        opacityDark,
        burstPeriodSec,
        maxConcurrent,
        Object.hashAll(colors),
      );
}

class FeaturedBackgroundConfig {
  final String? imageLightUrl;
  final String? imageDarkUrl;
  final double opacityLight;
  final double opacityDark;

  const FeaturedBackgroundConfig({
    this.imageLightUrl,
    this.imageDarkUrl,
    this.opacityLight = 0.42,
    this.opacityDark = 0.38,
  });

  static String? _sanitizeHttpsUrl(Object? raw) {
    if (raw is! String) return null;
    final trimmed = raw.trim();
    if (trimmed.isEmpty) return null;
    final uri = Uri.tryParse(trimmed);
    if (uri == null || uri.scheme.toLowerCase() != 'https' || uri.host.isEmpty) {
      return null;
    }
    return uri.toString();
  }

  bool get hasImage => imageLightUrl != null || imageDarkUrl != null;

  String? urlForBrightness(bool isDark) =>
      isDark ? (imageDarkUrl ?? imageLightUrl) : (imageLightUrl ?? imageDarkUrl);

  factory FeaturedBackgroundConfig.fromJson(Map<String, dynamic> json) {
    return FeaturedBackgroundConfig(
      imageLightUrl: _sanitizeHttpsUrl(json['imageLightUrl'] ?? json['image_light_url']),
      imageDarkUrl: _sanitizeHttpsUrl(json['imageDarkUrl'] ?? json['image_dark_url']),
      opacityLight:
          ((json['opacityLight'] as num?)?.toDouble() ?? 0.42).clamp(0.05, 1.0),
      opacityDark:
          ((json['opacityDark'] as num?)?.toDouble() ?? 0.38).clamp(0.05, 1.0),
    );
  }

  Map<String, dynamic> toJson() => {
        if (imageLightUrl != null) 'imageLightUrl': imageLightUrl,
        if (imageDarkUrl != null) 'imageDarkUrl': imageDarkUrl,
        'opacityLight': opacityLight,
        'opacityDark': opacityDark,
      };

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) return true;
    return other is FeaturedBackgroundConfig &&
        other.imageLightUrl == imageLightUrl &&
        other.imageDarkUrl == imageDarkUrl &&
        other.opacityLight == opacityLight &&
        other.opacityDark == opacityDark;
  }

  @override
  int get hashCode => Object.hash(
        imageLightUrl,
        imageDarkUrl,
        opacityLight,
        opacityDark,
      );
}

class FeaturedParticlesConfig {
  final List<Color> colors;
  final double opacityLight;
  final double opacityDark;
  final double speed;

  const FeaturedParticlesConfig({
    this.colors = const [],
    this.opacityLight = 0.65,
    this.opacityDark = 0.78,
    this.speed = 1.0,
  });

  factory FeaturedParticlesConfig.fromJson(Map<String, dynamic> json) {
    final rawColors = json['colors'];
    final parsedColors = <Color>[];
    if (rawColors is List) {
      for (final c in rawColors) {
        final col = FeaturedThemeColors._parseHex(c);
        if (col != null) parsedColors.add(col);
      }
    }
    return FeaturedParticlesConfig(
      colors: parsedColors,
      opacityLight:
          ((json['opacityLight'] as num?)?.toDouble() ?? 0.65).clamp(0.1, 1.0),
      opacityDark:
          ((json['opacityDark'] as num?)?.toDouble() ?? 0.78).clamp(0.1, 1.0),
      speed: ((json['speed'] as num?)?.toDouble() ?? 1.0).clamp(0.3, 2.5),
    );
  }

  Map<String, dynamic> toJson() => {
        if (colors.isNotEmpty)
          'colors': colors.map(FeaturedThemeColors._toHex).toList(growable: false),
        'opacityLight': opacityLight,
        'opacityDark': opacityDark,
        'speed': speed,
      };

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) return true;
    return other is FeaturedParticlesConfig &&
        listEquals(other.colors, colors) &&
        other.opacityLight == opacityLight &&
        other.opacityDark == opacityDark &&
        other.speed == speed;
  }

  @override
  int get hashCode => Object.hash(
        Object.hashAll(colors),
        opacityLight,
        opacityDark,
        speed,
      );
}

class FeaturedThemeConfig {
  final String id;
  final String name;
  final String? label;
  final String badge;
  final int version;
  final bool active;
  final String motif;
  final List<String> effects;
  final bool hasExplicitEffects;
  final FeaturedFireworksConfig? fireworks;
  final FeaturedBackgroundConfig? background;
  final FeaturedParticlesConfig? particles;
  final Map<String, dynamic>? particleSpec;
  final List<Map<String, dynamic>> particleLayers;
  final List<Map<String, dynamic>> customCanvas;
  final FeaturedThemeColors light;
  final FeaturedThemeColors dark;

  const FeaturedThemeConfig({
    required this.id,
    required this.name,
    this.label,
    required this.badge,
    this.version = 1,
    this.active = true,
    this.motif = 'new_year_fireworks',
    this.effects = const [],
    this.hasExplicitEffects = false,
    this.fireworks,
    this.background,
    this.particles,
    this.particleSpec,
    this.particleLayers = const [],
    this.customCanvas = const [],
    required this.light,
    required this.dark,
  });

  /// Resolves active particle specifications across `particleLayers` and single
  /// `particleSpec`, deduplicating identical entries.
  List<ParticleSpec> resolveParticleSpecs({required bool isDark}) {
    final specs = <ParticleSpec>[];
    for (final raw in particleLayers) {
      final parsed = ParticleSpec.fromJson(raw, isDark: isDark);
      if (parsed != null && !specs.contains(parsed)) {
        specs.add(parsed);
      }
    }
    if (particleSpec != null) {
      final parsed = ParticleSpec.fromJson(particleSpec, isDark: isDark);
      if (parsed != null && !specs.contains(parsed)) {
        specs.add(parsed);
      }
    }
    return specs;
  }

  /// Resolves arbitrary background vector scene items from `customCanvas`.
  List<CustomCanvasItem> resolveCustomCanvas() {
    final items = <CustomCanvasItem>[];
    for (final raw in customCanvas) {
      final parsed = CustomCanvasItem.fromJson(raw);
      if (parsed != null) items.add(parsed);
    }
    return items;
  }

  /// Short display label appended after "特色主题•" in Settings.
  /// Prefers explicit backend `label` when non-empty, otherwise falls back to `name`.
  String get displayLabel {
    final custom = label?.trim() ?? '';
    if (custom.isNotEmpty) return custom;
    return name.trim();
  }

  static const FeaturedThemeConfig newYear2027 = FeaturedThemeConfig(
    id: 'new_year_2027',
    name: '元旦限定',
    badge: '2027 元旦',
    version: 4,
    active: true,
    motif: 'new_year_fireworks',
    effects: ['lanterns', 'fireworks', 'embers'],
    hasExplicitEffects: true,
    fireworks: FeaturedFireworksConfig(),
    light: FeaturedThemeColors(
      accent: Color(0xFFD92D20),
      accentDark: Color(0xFFB42318),
      accentSoft: Color(0x1FD92D20),
      accentBorder: Color(0x42D92D20),
      canvasBg: Color(0xFFFBF6F3),
      blob1: Color(0xFFD92D20),
      blob2: Color(0xFFD98A16),
      blob3: Color(0xFFE85D75),
      blob4: Color(0xFFF0A23A),
    ),
    dark: FeaturedThemeColors(
      accent: Color(0xFFFF453A),
      accentDark: Color(0xFFFF6961),
      accentSoft: Color(0x2EFF453A),
      accentBorder: Color(0x59FF453A),
      canvasBg: Color(0xFF0A0607),
      blob1: Color(0xFFFF453A),
      blob2: Color(0xFFE5A00D),
      blob3: Color(0xFFB52B49),
      blob4: Color(0xFFD97706),
    ),
  );

  static FeaturedThemeConfig? fromJson(Map<String, dynamic> json) {
    final active = json['active'] != false;
    if (!active) return null;
    final id = (json['id']?.toString() ?? '').trim();
    if (id.isEmpty) return null;
    final lightMap = json['light'];
    final darkMap = json['dark'];
    final rawEffects = json['effects'];
    final hasExplicitEffects = rawEffects is List;
    final parsedEffects = rawEffects is List
        ? rawEffects
            .map((e) => e.toString().trim().toLowerCase())
            .where((e) => e.isNotEmpty)
            .toList(growable: false)
        : const <String>[];
    final motif = (json['motif']?.toString() ?? 'none').trim();
    final rawFireworks = json['fireworks'];
    final parsedFireworks = rawFireworks is Map<String, dynamic>
        ? FeaturedFireworksConfig.fromJson(rawFireworks)
        : ((parsedEffects.contains('fireworks') ||
                (!hasExplicitEffects &&
                    motif.toLowerCase().contains('fireworks')))
            ? const FeaturedFireworksConfig()
            : null);
    final rawBg = json['background'];
    final parsedBg = rawBg is Map<String, dynamic>
        ? FeaturedBackgroundConfig.fromJson(rawBg)
        : null;
    final effectiveBg = (parsedBg != null && parsedBg.hasImage) ? parsedBg : null;
    final rawParticles = json['particles'];
    final parsedParticles = rawParticles is Map<String, dynamic>
        ? FeaturedParticlesConfig.fromJson(rawParticles)
        : null;
    final rawSpec = json['particleSpec'];
    final parsedParticleSpec = rawSpec is Map<String, dynamic>
        ? Map<String, dynamic>.from(rawSpec)
        : (rawParticles is Map<String, dynamic> &&
                (rawParticles['shape'] != null ||
                    rawParticles['customDraw'] != null)
            ? Map<String, dynamic>.from(rawParticles)
            : null);
    final rawLayers = json['particleLayers'];
    final parsedParticleLayers = <Map<String, dynamic>>[];
    if (rawLayers is List) {
      for (final item in rawLayers) {
        if (item is Map<String, dynamic>) {
          parsedParticleLayers.add(Map<String, dynamic>.from(item));
        } else if (item is Map) {
          parsedParticleLayers.add(Map<String, dynamic>.from(item));
        }
      }
    }
    final rawCanvas = json['customCanvas'];
    final parsedCustomCanvas = <Map<String, dynamic>>[];
    if (rawCanvas is List) {
      for (final item in rawCanvas) {
        if (item is Map<String, dynamic>) {
          parsedCustomCanvas.add(Map<String, dynamic>.from(item));
        } else if (item is Map) {
          parsedCustomCanvas.add(Map<String, dynamic>.from(item));
        }
      }
    }
    final rawLabel = (json['label'] ?? json['short_name'] ?? json['shortName'])
        ?.toString()
        .trim();
    return FeaturedThemeConfig(
      id: id,
      name: json.containsKey('name')
          ? (json['name']?.toString() ?? '').trim()
          : '限定',
      label: (rawLabel != null && rawLabel.isNotEmpty) ? rawLabel : null,
      badge: (json['badge']?.toString() ?? '限定').trim(),
      version: (json['version'] as num?)?.toInt() ?? 1,
      active: active,
      motif: motif,
      effects: parsedEffects,
      hasExplicitEffects: hasExplicitEffects,
      fireworks: parsedFireworks,
      background: effectiveBg,
      particles: parsedParticles,
      particleSpec: parsedParticleSpec,
      particleLayers: List.unmodifiable(parsedParticleLayers),
      customCanvas: List.unmodifiable(parsedCustomCanvas),
      light: lightMap is Map<String, dynamic>
          ? FeaturedThemeColors.fromJson(lightMap, newYear2027.light)
          : newYear2027.light,
      dark: darkMap is Map<String, dynamic>
          ? FeaturedThemeColors.fromJson(darkMap, newYear2027.dark)
          : newYear2027.dark,
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'name': name,
        if (label != null && label!.isNotEmpty) 'label': label,
        'badge': badge,
        'version': version,
        'active': active,
        'motif': motif,
        'effects': effects,
        if (fireworks != null) 'fireworks': fireworks!.toJson(),
        if (background != null && background!.hasImage)
          'background': background!.toJson(),
        if (particles != null) 'particles': particles!.toJson(),
        if (particleSpec != null) 'particleSpec': particleSpec,
        if (particleLayers.isNotEmpty) 'particleLayers': particleLayers,
        if (customCanvas.isNotEmpty) 'customCanvas': customCanvas,
        'light': light.toJson(),
        'dark': dark.toJson(),
      };
}
