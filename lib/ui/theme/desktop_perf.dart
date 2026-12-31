import 'package:flutter/foundation.dart';

/// Windows desktops frequently render through ANGLE/Direct3D or even WARP
/// software rasterisation. Full-window animated backdrops, stacked
/// `BackdropFilter` blur passes and large CJK font re-registration then starve
/// the UI thread, so pointer events are queued behind frames (clicks appear
/// dead or react after many seconds). On Windows we therefore render glass as
/// tinted surfaces without backdrop blur, keep the ambient background static
/// and skip the 9 MB extended-font idle preload.
bool get isLowEffectsDesktop =>
    !kIsWeb && defaultTargetPlatform == TargetPlatform.windows;
