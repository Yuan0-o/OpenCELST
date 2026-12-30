export 'screen_wakelock_stub.dart'
    if (dart.library.js_interop) 'screen_wakelock_web.dart'
    if (dart.library.io) 'screen_wakelock_io.dart';
