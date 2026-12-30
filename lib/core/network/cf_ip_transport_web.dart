import 'cf_ip_config.dart';

bool get isCfIpAccelerationSupported => false;

void installCfHttpOverrides(CfRouteResolver resolver, {bool force = false}) {}

void uninstallCfHttpOverrides() {}

Future<List<String>> resolveCfCandidateDomainIps(
  List<String> domains, {
  Duration timeout = const Duration(seconds: 3),
}) async {
  return const <String>[];
}

Future<CfProbeResult> probeCfEdgeIp(
  String ip, {
  String host = 'api.opencelst.cv',
  String path = '/health',
  Duration timeout = const Duration(milliseconds: 2800),
}) async {
  return CfProbeResult.failed(ip, error: 'unsupported');
}
