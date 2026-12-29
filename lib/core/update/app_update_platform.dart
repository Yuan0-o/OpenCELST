export 'app_update_types.dart';
export 'app_update_platform_stub.dart'
    if (dart.library.io) 'app_update_platform_io.dart'
    if (dart.library.js_interop) 'app_update_platform_web.dart';
