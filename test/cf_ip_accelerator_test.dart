import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/network/cf_ip_accelerator.dart';
import 'package:opencelst/core/network/cf_ip_config.dart';
import 'package:opencelst/ui/screens/settings_pages.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues(<String, Object>{});
  });

  group('CfIpValidator', () {
    test('validates IPv4 syntax strictly', () {
      expect(CfIpValidator.isValidIpv4('104.16.132.229'), isTrue);
      expect(CfIpValidator.isValidIpv4('0.0.0.0'), isTrue);
      expect(CfIpValidator.isValidIpv4('255.255.255.255'), isTrue);

      expect(CfIpValidator.isValidIpv4(''), isFalse);
      expect(CfIpValidator.isValidIpv4(' 104.16.132.229'), isFalse);
      expect(CfIpValidator.isValidIpv4('104.16.132.229 '), isFalse);
      expect(CfIpValidator.isValidIpv4('104.16.132.256'), isFalse);
      expect(CfIpValidator.isValidIpv4('104.01.132.229'), isFalse);
      expect(CfIpValidator.isValidIpv4('104.16.132'), isFalse);
      expect(CfIpValidator.isValidIpv4('104.16.132.229:443'), isFalse);
      expect(CfIpValidator.isValidIpv4('api.opencelst.cv'), isFalse);
    });

    test('matches all 15 official Cloudflare IPv4 ranges and rejects others', () {
      const validSamples = <String>[
        '173.245.48.1',
        '103.21.244.1',
        '103.22.200.1',
        '103.31.4.1',
        '141.101.64.1',
        '108.162.192.1',
        '190.93.240.1',
        '188.114.96.1',
        '197.234.240.1',
        '198.41.128.1',
        '162.158.0.1',
        '104.16.132.229',
        '104.24.0.1',
        '172.64.32.10',
        '131.0.72.1',
      ];
      for (final ip in validSamples) {
        expect(CfIpValidator.isCloudflareIpv4(ip), isTrue, reason: ip);
      }
      for (final ip in kDefaultCfPreferredIps) {
        expect(CfIpValidator.isCloudflareIpv4(ip), isTrue, reason: ip);
      }
      const rejected = <String>[
        '127.0.0.1',
        '10.0.0.1',
        '172.16.0.1',
        '192.168.1.1',
        '8.8.8.8',
        '1.1.1.1',
        'not-an-ip',
      ];
      for (final ip in rejected) {
        expect(CfIpValidator.isCloudflareIpv4(ip), isFalse, reason: ip);
      }
    });

    test('shouldAccelerateHost matches opencelst.cv hosts only', () {
      expect(CfIpValidator.shouldAccelerateHost('opencelst.cv'), isTrue);
      expect(CfIpValidator.shouldAccelerateHost('API.OPENCELST.CV.'), isTrue);
      expect(CfIpValidator.shouldAccelerateHost('app.opencelst.cv'), isTrue);
      expect(CfIpValidator.shouldAccelerateHost('exercise.opencelst.cv'), isTrue);
      expect(CfIpValidator.shouldAccelerateHost('dl.opencelst.cv'), isTrue);
      expect(
        CfIpValidator.shouldAccelerateHost(
          'custom.example.com',
          hosts: const <String>['custom.example.com'],
        ),
        isTrue,
      );

      expect(CfIpValidator.shouldAccelerateHost(''), isFalse);
      expect(CfIpValidator.shouldAccelerateHost('localhost'), isFalse);
      expect(CfIpValidator.shouldAccelerateHost('104.16.132.229'), isFalse);
      expect(CfIpValidator.shouldAccelerateHost('::1'), isFalse);
      expect(CfIpValidator.shouldAccelerateHost('fakeopencelst.cv'), isFalse);
      expect(CfIpValidator.shouldAccelerateHost('github.com'), isFalse);
    });
  });

  group('CfIpAccelerator', () {
    test('defaults enabled=false and persists changes', () async {
      final accel = CfIpAccelerator(
        isSupportedOverride: true,
        probeFn: (ip, {host = '', path = '', timeout = const Duration(seconds: 2)}) async =>
            CfProbeResult.failed(ip, error: 'skip'),
        domainLookupFn: (domains, {timeout = const Duration(seconds: 2)}) async =>
            const <String>[],
      );
      await accel.initialize(installOverrides: false);
      expect(accel.enabled, isFalse);
      expect(accel.resolvePreferredIp('api.opencelst.cv'), isNull);

      await accel.setEnabled(true);
      expect(accel.enabled, isTrue);
      // Before any probe succeeds or a custom IP is set, stay on system DNS.
      expect(accel.resolvePreferredIp('api.opencelst.cv'), isNull);

      expect(await accel.setCustomIp('invalid-ip'), isFalse);
      expect(await accel.setCustomIp('104.16.132.229'), isTrue);
      expect(accel.resolvePreferredIp('api.opencelst.cv'), '104.16.132.229');

      await accel.setEnabled(false);
      expect(accel.resolvePreferredIp('api.opencelst.cv'), isNull);

      // Reload from SharedPreferences
      final reloaded = CfIpAccelerator(isSupportedOverride: true);
      await reloaded.initialize(installOverrides: false);
      expect(reloaded.enabled, isFalse);
      expect(reloaded.customIp, '104.16.132.229');
    });

    test('warmup merges remote feed, filters non-CF IPs, and selects lowest latency', () async {
      final latencies = <String, int>{
        '104.18.2.161': 180,
        '162.159.135.42': 42,
        '172.64.80.9': 68,
        '104.16.132.229': 110,
      };
      final accel = CfIpAccelerator(
        isSupportedOverride: true,
        httpClientFactory: () => MockClient((req) async {
          expect(req.url.path, '/api/network/cf-ips');
          return http.Response(
            jsonEncode(<String, Object>{
              'ok': true,
              'enabled': true,
              'ips': <String>['172.64.80.9', '8.8.8.8'],
              'domains': <String>['cf.example.com'],
              'hosts': <String>['api.opencelst.cv', 'app.opencelst.cv'],
              'probe_host': 'api.opencelst.cv',
              'probe_path': '/health',
            }),
            200,
          );
        }),
        domainLookupFn: (domains, {timeout = const Duration(seconds: 2)}) async =>
            const <String>['192.168.1.5', '162.159.135.42'],
        probeFn: (ip, {host = '', path = '', timeout = const Duration(seconds: 2)}) async {
          final ms = latencies[ip];
          if (ms == null) {
            return CfProbeResult.failed(ip, error: 'timeout');
          }
          return CfProbeResult(ip: ip, latencyMs: ms, colo: 'LAX', ok: true);
        },
      );
      await accel.initialize(installOverrides: false);
      await accel.setEnabled(true);
      final winner = await accel.warmupIfNeeded(
        apiBaseUrl: 'https://api.opencelst.cv',
        force: true,
      );

      expect(winner, isNotNull);
      expect(winner!.ip, '162.159.135.42');
      expect(winner.latencyMs, 42);
      expect(winner.colo, 'LAX');
      expect(accel.rankedIps, isNot(contains('8.8.8.8')));
      expect(accel.rankedIps, isNot(contains('192.168.1.5')));
      expect(accel.rankedIps.first, '162.159.135.42');
      expect(accel.resolvePreferredIp('api.opencelst.cv'), '162.159.135.42');
      expect(accel.statusSubtitle(), '当前 162.159.135.42（42ms · LAX）');
    });

    test('consecutive failures cool down bad IP and promote next healthy node', () async {
      var now = DateTime(2026, 12, 30, 10, 0, 0);
      final accel = CfIpAccelerator(
        isSupportedOverride: true,
        nowFn: () => now,
        domainLookupFn: (domains, {timeout = const Duration(seconds: 2)}) async =>
            const <String>[],
        probeFn: (ip, {host = '', path = '', timeout = const Duration(seconds: 2)}) async {
          if (ip == '104.16.132.229') {
            return CfProbeResult(ip: ip, latencyMs: 30, colo: 'HKG', ok: true);
          }
          if (ip == '104.17.148.22') {
            return CfProbeResult(ip: ip, latencyMs: 55, colo: 'SJC', ok: true);
          }
          return CfProbeResult.failed(ip, error: 'timeout');
        },
      );
      await accel.initialize(installOverrides: false);
      await accel.setEnabled(true);
      await accel.rebenchmarkNow();
      expect(accel.resolvePreferredIp('api.opencelst.cv'), '104.16.132.229');

      // Single failure does not evict immediately
      accel.reportFailure('104.16.132.229');
      expect(accel.resolvePreferredIp('api.opencelst.cv'), '104.16.132.229');

      // Second consecutive failure cools it down and promotes next IP
      accel.reportFailure('104.16.132.229');
      expect(accel.resolvePreferredIp('api.opencelst.cv'), '104.17.148.22');

      // After cooldown expires, original IP can be used again
      now = now.add(CfIpAccelerator.failureCooldown + const Duration(seconds: 1));
      accel.reportSuccess('104.16.132.229');
      expect(await accel.setCustomIp('104.16.132.229'), isTrue);
      expect(accel.resolvePreferredIp('api.opencelst.cv'), '104.16.132.229');
    });

    test('empty probe clears stale verified IPs and falls back to system DNS', () async {
      var allowPass = true;
      final accel = CfIpAccelerator(
        isSupportedOverride: true,
        domainLookupFn: (domains, {timeout = const Duration(seconds: 2)}) async =>
            const <String>[],
        probeFn: (ip, {host = '', path = '', timeout = const Duration(seconds: 2)}) async {
          if (allowPass && ip == '104.16.132.229') {
            return CfProbeResult(ip: ip, latencyMs: 35, colo: 'LAX', ok: true);
          }
          return CfProbeResult.failed(ip, error: 'timeout');
        },
      );
      await accel.initialize(installOverrides: false);
      await accel.setEnabled(true);
      final first = await accel.rebenchmarkNow();
      expect(first?.ip, '104.16.132.229');
      expect(accel.resolvePreferredIp('api.opencelst.cv'), '104.16.132.229');

      allowPass = false;
      final second = await accel.rebenchmarkNow();
      expect(second, isNull);
      expect(accel.selectedIp, isNull);
      expect(accel.rankedIps, isEmpty);
      expect(accel.resolvePreferredIp('api.opencelst.cv'), isNull);
    });

    test('all verified IPs in cooldown return null instead of unprobed defaults', () async {
      final now = DateTime(2026, 12, 30, 12, 0, 0);
      final accel = CfIpAccelerator(
        isSupportedOverride: true,
        nowFn: () => now,
        domainLookupFn: (domains, {timeout = const Duration(seconds: 2)}) async =>
            const <String>[],
        probeFn: (ip, {host = '', path = '', timeout = const Duration(seconds: 2)}) async {
          if (ip == '104.16.132.229') {
            return CfProbeResult(ip: ip, latencyMs: 30, colo: 'HKG', ok: true);
          }
          if (ip == '104.17.148.22') {
            return CfProbeResult(ip: ip, latencyMs: 45, colo: 'SJC', ok: true);
          }
          return CfProbeResult.failed(ip, error: 'timeout');
        },
      );
      await accel.initialize(installOverrides: false);
      await accel.setEnabled(true);
      await accel.rebenchmarkNow();
      expect(accel.rankedIps, const <String>['104.16.132.229', '104.17.148.22']);

      accel.reportFailure('104.16.132.229');
      accel.reportFailure('104.16.132.229');
      expect(accel.resolvePreferredIp('api.opencelst.cv'), '104.17.148.22');

      accel.reportFailure('104.17.148.22');
      accel.reportFailure('104.17.148.22');
      expect(accel.resolvePreferredIp('api.opencelst.cv'), isNull);
    });
  });

  group('AdvancedSettingsPage CF acceleration UI', () {
    testWidgets('shows controls on native and hides on Web', (tester) async {
      tester.view.physicalSize = const Size(390, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final accel = CfIpAccelerator(
        isSupportedOverride: true,
        domainLookupFn: (domains, {timeout = const Duration(seconds: 2)}) async =>
            const <String>[],
        probeFn: (ip, {host = '', path = '', timeout = const Duration(seconds: 2)}) async {
          if (ip == '162.159.135.42') {
            return CfProbeResult(ip: ip, latencyMs: 38, colo: 'LAX', ok: true);
          }
          return CfProbeResult.failed(ip, error: 'skip');
        },
      );
      await accel.initialize(installOverrides: false);
      await accel.setEnabled(true);

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: AdvancedSettingsPage(
            isWeb: false,
            cfAccelerator: accel,
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('网络加速'), findsOneWidget);
      expect(find.text('CF 优选 IP 加速'), findsOneWidget);
      expect(find.byKey(AdvancedSettingsPage.cfAccelSwitchKey), findsOneWidget);
      expect(find.byKey(AdvancedSettingsPage.cfAccelProbeKey), findsOneWidget);
      expect(find.textContaining('内置'), findsNothing);

      // Run probe and verify subtitle updates
      await tester.tap(find.byKey(AdvancedSettingsPage.cfAccelProbeKey));
      await tester.pumpAndSettle();
      expect(find.text('当前 162.159.135.42（38ms · LAX）'), findsOneWidget);

      // Toggle off hides probe & custom IP rows
      await tester.tap(find.byKey(AdvancedSettingsPage.cfAccelSwitchKey));
      await tester.pumpAndSettle();
      expect(accel.enabled, isFalse);
      expect(find.byKey(AdvancedSettingsPage.cfAccelProbeKey), findsNothing);

      // Web hides entire section
      await tester.pumpWidget(
        MaterialApp(
          key: const ValueKey('adv-web-cf'),
          theme: CelstColors.theme(),
          home: AdvancedSettingsPage(
            isWeb: true,
            cfAccelerator: accel,
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('网络加速'), findsNothing);
      expect(find.byKey(AdvancedSettingsPage.cfAccelSwitchKey), findsNothing);
    });
  });
}
