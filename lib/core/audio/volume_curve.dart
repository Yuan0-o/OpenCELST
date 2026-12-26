import 'dart:math';

/// Maps a UI volume slider value [0.0..1.0] to a perceptually linear amplitude
/// gain [0.0..1.0] using a normalized exponential audio taper over
/// [dynamicRangeDb] (default 36 dB). Every 10% slider step produces an even
/// perceived loudness change instead of jumping sharply near 0% and flattening
/// out near 100%.
double perceptualGain(double slider, {double dynamicRangeDb = 36.0}) {
  final v = slider.clamp(0.0, 1.0);
  if (v <= 0.001) return 0.0;
  if (v >= 0.999) return 1.0;
  final ratio = pow(10.0, dynamicRangeDb / 20.0).toDouble();
  return (pow(ratio, v).toDouble() - 1.0) / (ratio - 1.0);
}

/// Perceptual playback amplitude gain for audioplayers / Web Audio / HTML5 video.
double perceptualPlaybackGain(double slider, {double maxGain = 1.0}) {
  return (perceptualGain(slider) * maxGain).clamp(0.0, maxGain);
}

/// Perceptual microphone recording PCM gain (0.0 at 0%, ~0.45x at 50%, ~2.12x
/// at 85%, 4.0x at 100%).
double perceptualRecordGain(double slider, {double maxGain = 4.0}) {
  return (perceptualGain(slider) * maxGain).clamp(0.0, maxGain);
}

/// Converts UI slider [0.0..1.0] to libmpv `volume` [0..130] compensating for
/// libmpv's internal cubic scale (`linearGain = (mpvVol / 100)^3`), so libmpv
/// matches the exact same 36 dB perceptual taper as audioplayers / Web Audio.
double perceptualMpvVolume(double slider, {double maxLinearGain = 1.4}) {
  final linear = perceptualGain(slider) * maxLinearGain;
  if (linear <= 0.0) return 0.0;
  return (100.0 * pow(linear, 1.0 / 3.0).toDouble()).clamp(0.0, 130.0);
}
