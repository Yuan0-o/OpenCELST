/// Semantic application version and build metadata injected by CI for native
/// clients via `--dart-define`, defaulting to the local baseline (`0.0.1`).
const String kAppVersion = String.fromEnvironment(
  'APP_VERSION',
  defaultValue: '0.0.1',
);

const int kAppBuildNumber = int.fromEnvironment(
  'APP_BUILD_NUMBER',
  defaultValue: 1,
);

const String kAppReleaseChannel = String.fromEnvironment(
  'APP_RELEASE_CHANNEL',
  defaultValue: 'preview',
);

const String kAppBuildId = String.fromEnvironment(
  'APP_BUILD_ID',
  defaultValue: '',
);

const String kReleaseChannelStable = 'stable';
const String kReleaseChannelPreview = 'preview';

/// Normalizes channel strings (`alpha` -> `preview`, unknown/empty -> `stable`).
String normalizeReleaseChannel(String raw) {
  final cleaned = raw.trim().toLowerCase();
  if (cleaned == kReleaseChannelPreview || cleaned == 'alpha') {
    return kReleaseChannelPreview;
  }
  return kReleaseChannelStable;
}

/// Human-readable version label; internal build numbers and build IDs are
/// intentionally never displayed to users.
String formatAppVersionLabel({
  String version = kAppVersion,
  int buildNumber = kAppBuildNumber,
}) {
  final normalized = version.trim();
  if (normalized.isEmpty) return '';
  return normalized.startsWith('v') ? normalized : 'v$normalized';
}

/// Parsed UTC build timestamp identifier (`P`/`R` + 12 or 14 digits).
class ParsedBuildId {
  final String track;
  final String digits;

  const ParsedBuildId({
    required this.track,
    required this.digits,
  });

  bool get isPreview => track == 'P';
  bool get isStable => track == 'R';
}

final RegExp _buildIdRe = RegExp(r'^([RP])(\d{12}|\d{14})$');

/// Parses a `P`/`R` prefixed UTC timestamp Build-ID (`YYYYMMDDHHMM[SS]`).
ParsedBuildId? parseBuildId(String raw) {
  final match = _buildIdRe.firstMatch(raw.trim());
  if (match == null) return null;
  return ParsedBuildId(
    track: match.group(1)!,
    digits: match.group(2)!,
  );
}

/// Compares two Build-IDs chronologically, ignoring the `P`/`R` track prefix
/// (mirrors Lucent's `UpdateChecker.compareBuildIds`).
int compareBuildIds(String a, String b) {
  final pa = parseBuildId(a);
  final pb = parseBuildId(b);
  if ((pa != null) != (pb != null)) {
    return pa != null ? 1 : -1;
  }
  if (pa == null || pb == null) {
    return 0;
  }
  final headLen =
      pa.digits.length < pb.digits.length ? pa.digits.length : pb.digits.length;
  final ha = int.parse(pa.digits.substring(0, headLen));
  final hb = int.parse(pb.digits.substring(0, headLen));
  if (ha != hb) {
    return ha.compareTo(hb);
  }
  return pa.digits.length.compareTo(pb.digits.length);
}

/// Returns true when [candidate] Build-ID is strictly newer than [current].
bool isNewerBuildId(String candidate, String current) {
  if (parseBuildId(candidate) == null || parseBuildId(current) == null) {
    return false;
  }
  return compareBuildIds(candidate, current) > 0;
}

/// Parsed semantic version supporting an optional leading `v` and prerelease.
class ParsedAppVersion {
  final int major;
  final int minor;
  final int patch;
  final String? preRelease;

  const ParsedAppVersion({
    required this.major,
    required this.minor,
    required this.patch,
    this.preRelease,
  });

  static final RegExp _semverRe = RegExp(
    r'^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$',
  );

  static ParsedAppVersion? tryParse(String raw) {
    final trimmed = raw.trim();
    if (trimmed.isEmpty) return null;
    final match = _semverRe.firstMatch(trimmed);
    if (match == null) return null;
    final major = int.tryParse(match.group(1)!);
    final minor = int.tryParse(match.group(2)!);
    final patch = int.tryParse(match.group(3)!);
    if (major == null || minor == null || patch == null) return null;
    final pre = match.group(4);
    return ParsedAppVersion(
      major: major,
      minor: minor,
      patch: patch,
      preRelease: (pre != null && pre.isNotEmpty) ? pre : null,
    );
  }
}

int _comparePreRelease(String a, String b) {
  final partsA = a.split('.');
  final partsB = b.split('.');
  final len = partsA.length < partsB.length ? partsA.length : partsB.length;
  for (var i = 0; i < len; i++) {
    final pa = partsA[i];
    final pb = partsB[i];
    if (pa == pb) continue;
    final na = int.tryParse(pa);
    final nb = int.tryParse(pb);
    if (na != null && nb != null) {
      return na.compareTo(nb);
    }
    return pa.compareTo(pb);
  }
  return partsA.length.compareTo(partsB.length);
}

/// Compares current and latest app versions: negative if current < latest,
/// zero if equal, positive if current > latest.
int compareAppVersions({
  required String currentVersion,
  required int currentBuild,
  required String latestVersion,
  required int latestBuild,
}) {
  final cur = ParsedAppVersion.tryParse(currentVersion);
  final lat = ParsedAppVersion.tryParse(latestVersion);
  if (cur != null && lat != null) {
    if (cur.major != lat.major) return cur.major.compareTo(lat.major);
    if (cur.minor != lat.minor) return cur.minor.compareTo(lat.minor);
    if (cur.patch != lat.patch) return cur.patch.compareTo(lat.patch);
    if (cur.preRelease != lat.preRelease) {
      if (cur.preRelease == null) return 1;
      if (lat.preRelease == null) return -1;
      return _comparePreRelease(cur.preRelease!, lat.preRelease!);
    }
    if (latestBuild > 0 && currentBuild > 0) {
      return currentBuild.compareTo(latestBuild);
    }
    return 0;
  }

  final curClean = currentVersion.trim();
  final latClean = latestVersion.trim();
  if (latClean.isNotEmpty && latClean != curClean) {
    return -1;
  }
  if (latestBuild > 0 && currentBuild > 0) {
    return currentBuild.compareTo(latestBuild);
  }
  return 0;
}

/// Returns true when the latest release is strictly newer than current.
///
/// When both [currentBuildId] and [latestBuildId] are valid Build-IDs,
/// comparison uses the UTC build timestamp (ignoring track prefix) so switching
/// between Stable and Alpha only offers strictly newer builds.
bool hasNewerVersion({
  required String currentVersion,
  required int currentBuild,
  required String latestVersion,
  required int latestBuild,
  String currentBuildId = '',
  String latestBuildId = '',
}) {
  if (parseBuildId(currentBuildId) != null &&
      parseBuildId(latestBuildId) != null) {
    return compareBuildIds(latestBuildId, currentBuildId) > 0;
  }
  return compareAppVersions(
        currentVersion: currentVersion,
        currentBuild: currentBuild,
        latestVersion: latestVersion,
        latestBuild: latestBuild,
      ) <
      0;
}

/// Direct downloadable native installer package resolved for the current OS/ABI.
class ReleaseAssetTarget {
  final String platform;
  final String key;
  final String url;
  final String? fallbackUrl;
  final String fileName;
  final int? expectedBytes;
  final String? expectedSha256;

  const ReleaseAssetTarget({
    required this.platform,
    required this.key,
    required this.url,
    this.fallbackUrl,
    required this.fileName,
    this.expectedBytes,
    this.expectedSha256,
  });
}

/// Release metadata returned by `GET /api/community/release`.
class AppReleaseInfo {
  static const String defaultDownloadPageUrl = 'https://opencelst.cv/download';
  static const String defaultChangelogUrl = 'https://opencelst.cv/changelog';

  final String channel;
  final String version;
  final int buildNumber;
  final String buildId;
  final String tagName;
  final String name;
  final String publishedAt;
  final String releaseUrl;
  final String downloadPageUrl;
  final String changelogUrl;
  final Map<String, String> assets;
  final Map<String, String> androidAbis;
  final Map<String, String> fallbackAssets;
  final Map<String, String> fallbackAndroidAbis;
  final Map<String, int> assetSizes;
  final Map<String, String> assetSha256;
  final Map<String, String> assetNames;

  const AppReleaseInfo({
    required this.channel,
    required this.version,
    required this.buildNumber,
    this.buildId = '',
    required this.tagName,
    required this.name,
    required this.publishedAt,
    required this.releaseUrl,
    required this.downloadPageUrl,
    required this.changelogUrl,
    this.assets = const {},
    this.androidAbis = const {},
    this.fallbackAssets = const {},
    this.fallbackAndroidAbis = const {},
    this.assetSizes = const {},
    this.assetSha256 = const {},
    this.assetNames = const {},
  });

  factory AppReleaseInfo.fromJson(Map<String, dynamic> json) {
    Map<String, String> parseStringMap(dynamic raw) {
      final out = <String, String>{};
      if (raw is Map) {
        raw.forEach((key, value) {
          final k = key.toString().trim();
          final v = value?.toString().trim() ?? '';
          if (k.isNotEmpty && v.isNotEmpty) {
            out[k] = v;
          }
        });
      }
      return out;
    }

    final parsedSizes = <String, int>{};
    final rawSizes = json['asset_sizes'];
    if (rawSizes is Map) {
      rawSizes.forEach((key, value) {
        final k = key.toString().trim();
        final v = value is num
            ? value.toInt()
            : int.tryParse(value?.toString() ?? '');
        if (k.isNotEmpty && v != null && v > 0) {
          parsedSizes[k] = v;
        }
      });
    }

    final rawBuild = json['build_number'];
    final buildNumber = rawBuild is num
        ? rawBuild.toInt()
        : (int.tryParse(rawBuild?.toString() ?? '') ?? 0);

    return AppReleaseInfo(
      channel: normalizeReleaseChannel(
        (json['channel'] ?? kReleaseChannelStable).toString(),
      ),
      version: (json['version'] ?? '').toString().trim(),
      buildNumber: buildNumber,
      buildId: (json['build_id'] ?? '').toString().trim(),
      tagName: (json['tag_name'] ?? '').toString().trim(),
      name: (json['name'] ?? '').toString().trim(),
      publishedAt: (json['published_at'] ?? '').toString().trim(),
      releaseUrl: (json['release_url'] ?? '').toString().trim(),
      downloadPageUrl: (json['download_page_url'] ?? defaultDownloadPageUrl)
          .toString()
          .trim(),
      changelogUrl: (json['changelog_url'] ?? defaultChangelogUrl)
          .toString()
          .trim(),
      assets: parseStringMap(json['assets']),
      androidAbis: parseStringMap(json['android_abis']),
      fallbackAssets: parseStringMap(json['fallback_assets']),
      fallbackAndroidAbis: parseStringMap(json['fallback_android_abis']),
      assetSizes: parsedSizes,
      assetSha256: parseStringMap(json['asset_sha256']).map(
        (k, v) => MapEntry(k, v.toLowerCase()),
      ),
      assetNames: parseStringMap(json['asset_names']),
    );
  }

  /// Ensures the returned release strictly belongs to [requestedChannel].
  bool matchesChannel(String requestedChannel) {
    final req = normalizeReleaseChannel(requestedChannel);
    if (normalizeReleaseChannel(channel) != req) {
      return false;
    }
    final parsed = parseBuildId(buildId);
    if (parsed != null) {
      if (req == kReleaseChannelPreview && !parsed.isPreview) return false;
      if (req == kReleaseChannelStable && !parsed.isStable) return false;
    }
    return true;
  }

  String get recommendedDownloadUrl {
    if (channel == 'preview') {
      if (releaseUrl.isNotEmpty) return releaseUrl;
      if (downloadPageUrl.isNotEmpty) return downloadPageUrl;
      return defaultDownloadPageUrl;
    }
    if (downloadPageUrl.isNotEmpty) return downloadPageUrl;
    if (releaseUrl.isNotEmpty) return releaseUrl;
    return defaultDownloadPageUrl;
  }

  String? directAssetUrlForPlatform(String platform) {
    final url = assets[platform];
    if (url == null || url.isEmpty) return null;
    return url;
  }

  static bool _isHttpsUrl(String url) {
    final uri = Uri.tryParse(url.trim());
    return uri != null && uri.scheme == 'https' && uri.host.isNotEmpty;
  }

  static String _fileNameFromUrl(String url, String fallback) {
    final uri = Uri.tryParse(url);
    if (uri != null && uri.pathSegments.isNotEmpty) {
      final last = uri.pathSegments.last.trim();
      if (last.isNotEmpty) return last;
    }
    return fallback;
  }

  /// Resolves a direct HTTPS installer URL for in-app download on native
  /// platforms that support installing or launching local packages.
  /// Returns `null` on iOS, Web, or when no matching HTTPS asset is published.
  ReleaseAssetTarget? resolveDirectPackage({
    required String platform,
    List<String> androidSupportedAbis = const [],
  }) {
    final plat = platform.trim().toLowerCase();
    if (plat == 'android') {
      String? chosenKey;
      String? chosenUrl;
      String? chosenFallback;
      for (final rawAbi in androidSupportedAbis) {
        final abi = rawAbi.trim();
        final candidate = androidAbis[abi];
        if (candidate != null && _isHttpsUrl(candidate)) {
          chosenKey = 'android_$abi';
          chosenUrl = candidate;
          final fb = fallbackAndroidAbis[abi] ?? fallbackAssets['android'];
          if (fb != null && _isHttpsUrl(fb) && fb != candidate) {
            chosenFallback = fb;
          }
          break;
        }
      }
      if (chosenUrl == null) {
        final fallback = assets['android'];
        if (fallback != null && _isHttpsUrl(fallback)) {
          chosenUrl = fallback;
          final fb = fallbackAssets['android'];
          if (fb != null && _isHttpsUrl(fb) && fb != fallback) {
            chosenFallback = fb;
          }
          if (fallback.contains('arm64-v8a') &&
              assetSizes.containsKey('android_arm64-v8a')) {
            chosenKey = 'android_arm64-v8a';
          } else {
            chosenKey = 'android';
          }
        }
      }
      if (chosenUrl == null && androidAbis.isNotEmpty) {
        final preferredArm64 = androidAbis['arm64-v8a'];
        if (preferredArm64 != null && _isHttpsUrl(preferredArm64)) {
          chosenKey = 'android_arm64-v8a';
          chosenUrl = preferredArm64;
          final fb =
              fallbackAndroidAbis['arm64-v8a'] ?? fallbackAssets['android'];
          if (fb != null && _isHttpsUrl(fb) && fb != preferredArm64) {
            chosenFallback = fb;
          }
        } else {
          for (final entry in androidAbis.entries) {
            if (_isHttpsUrl(entry.value)) {
              chosenKey = 'android_${entry.key}';
              chosenUrl = entry.value;
              final fb =
                  fallbackAndroidAbis[entry.key] ?? fallbackAssets['android'];
              if (fb != null && _isHttpsUrl(fb) && fb != entry.value) {
                chosenFallback = fb;
              }
              break;
            }
          }
        }
      }
      if (chosenUrl == null || chosenKey == null) return null;
      final size = assetSizes[chosenKey] ?? assetSizes['android'];
      final sha = assetSha256[chosenKey] ?? assetSha256['android'];
      final name = assetNames[chosenKey] ??
          assetNames['android'] ??
          _fileNameFromUrl(chosenUrl, 'OpenCELST-update.apk');
      return ReleaseAssetTarget(
        platform: 'android',
        key: chosenKey,
        url: chosenUrl,
        fallbackUrl: chosenFallback,
        fileName: name,
        expectedBytes: size,
        expectedSha256: sha,
      );
    }

    if (plat == 'windows' || plat == 'macos' || plat == 'linux') {
      final url = assets[plat];
      if (url == null || !_isHttpsUrl(url)) return null;
      final fbRaw = fallbackAssets[plat];
      final fbUrl =
          (fbRaw != null && _isHttpsUrl(fbRaw) && fbRaw != url) ? fbRaw : null;
      final defaultName = switch (plat) {
        'windows' => 'OpenCELST-Setup-x64.exe',
        'macos' => 'OpenCELST-MacOS-Universal.dmg',
        _ => 'OpenCELST-x86_64.AppImage',
      };
      return ReleaseAssetTarget(
        platform: plat,
        key: plat,
        url: url,
        fallbackUrl: fbUrl,
        fileName: assetNames[plat] ?? _fileNameFromUrl(url, defaultName),
        expectedBytes: assetSizes[plat],
        expectedSha256: assetSha256[plat],
      );
    }

    return null;
  }

  /// Stable identifier for deduplicating startup update prompts within a session.
  String get promptIdentity {
    if (buildId.isNotEmpty) return '$channel:$buildId';
    if (buildNumber > 0) return '$channel:$version+$buildNumber';
    return '$channel:$tagName:$version';
  }

  String get formattedPublishedDate {
    if (publishedAt.isEmpty) return '';
    final dt = DateTime.tryParse(publishedAt);
    if (dt == null) return '';
    final local = dt.toLocal();
    return '${local.year}-${local.month.toString().padLeft(2, '0')}-${local.day.toString().padLeft(2, '0')}';
  }
}
