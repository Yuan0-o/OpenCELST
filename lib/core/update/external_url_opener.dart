export 'external_url_opener_stub.dart'
    if (dart.library.io) 'external_url_opener_io.dart'
    if (dart.library.js_interop) 'external_url_opener_web.dart';
