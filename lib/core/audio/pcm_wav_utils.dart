import 'dart:math';
import 'dart:typed_data';

/// Splits variable-size PCM microphone chunks into exact 1280-byte (40ms @ 16kHz/16bit/mono) frames.
class PcmChunkFramer {
  static const int frameBytes = 1280;
  final int chunkBytes;
  final BytesBuilder _stash = BytesBuilder(copy: false);

  PcmChunkFramer({this.chunkBytes = frameBytes});

  List<Uint8List> push(Uint8List chunk) {
    if (chunk.isEmpty) return const [];
    _stash.add(chunk);
    if (_stash.length < chunkBytes) return const [];

    final all = _stash.takeBytes();
    final frames = <Uint8List>[];
    var offset = 0;
    while (offset + chunkBytes <= all.length) {
      frames.add(Uint8List.fromList(all.sublist(offset, offset + chunkBytes)));
      offset += chunkBytes;
    }
    if (offset < all.length) {
      _stash.add(all.sublist(offset));
    }
    return frames;
  }

  Uint8List flushRemainder() => _stash.takeBytes();
}

/// Wraps raw 16kHz / 16-bit signed LE / mono PCM into a standard 44-byte RIFF/WAV buffer.
Uint8List wrapPcm16kMonoAsWav(Uint8List pcmBytes) {
  final header = ByteData(44)
    ..setUint32(0, 0x52494646, Endian.big) // "RIFF"
    ..setUint32(4, 36 + pcmBytes.length, Endian.little)
    ..setUint32(8, 0x57415645, Endian.big) // "WAVE"
    ..setUint32(12, 0x666d7420, Endian.big) // "fmt "
    ..setUint32(16, 16, Endian.little)
    ..setUint16(20, 1, Endian.little) // PCM
    ..setUint16(22, 1, Endian.little) // Mono
    ..setUint32(24, 16000, Endian.little)
    ..setUint32(28, 32000, Endian.little) // byteRate = 16000 * 1 * 2
    ..setUint16(32, 2, Endian.little) // blockAlign
    ..setUint16(34, 16, Endian.little) // bitsPerSample
    ..setUint32(36, 0x64617461, Endian.big) // "data"
    ..setUint32(40, pcmBytes.length, Endian.little);

  final wav = Uint8List(44 + pcmBytes.length);
  wav.setRange(0, 44, header.buffer.asUint8List());
  wav.setRange(44, wav.length, pcmBytes);
  return wav;
}

/// Extracts raw PCM bytes from a standard WAV buffer (strips 44-byte header).
Uint8List stripWavHeader(Uint8List wavBytes) {
  if (wavBytes.length <= 44) return Uint8List(0);
  final isRiff = wavBytes[0] == 0x52 &&
      wavBytes[1] == 0x49 &&
      wavBytes[2] == 0x46 &&
      wavBytes[3] == 0x46;
  return isRiff ? Uint8List.fromList(wavBytes.sublist(44)) : wavBytes;
}

/// Slices a 16kHz/16-bit/mono WAV using iFlytek ISE 10ms frame indices.
/// 1 frame = 10ms = 160 samples = 320 bytes.
Uint8List sliceWavBy10msFrames(
  Uint8List wavBytes,
  int begFrame,
  int endFrame, {
  int padFrames = 8,
}) {
  final pcm = stripWavHeader(wavBytes);
  if (pcm.isEmpty) return Uint8List(0);

  const bytesPerFrame = 320;
  final startByte = max(0, (begFrame - padFrames) * bytesPerFrame);
  final endByte = min(pcm.length, (endFrame + padFrames) * bytesPerFrame);
  if (endByte <= startByte) {
    return Uint8List(0);
  }
  final alignedStart = startByte - (startByte % 2);
  final alignedEnd = endByte - (endByte % 2);
  if (alignedEnd <= alignedStart) return Uint8List(0);
  return wrapPcm16kMonoAsWav(Uint8List.fromList(pcm.sublist(alignedStart, alignedEnd)));
}

/// Scales 16-bit signed LE PCM samples by `gain` (0.0..6.0) with int16 clamping.
Uint8List applyPcmGain(Uint8List pcmBytes, double gain) {
  final g = gain.clamp(0.0, 6.0);
  if (pcmBytes.length < 2 || (g - 1.0).abs() < 0.01) return pcmBytes;
  final src = ByteData.sublistView(pcmBytes);
  final out = Uint8List(pcmBytes.length);
  final dst = ByteData.sublistView(out);
  final count = pcmBytes.length ~/ 2;
  for (var i = 0; i < count; i++) {
    final sample =
        (src.getInt16(i * 2, Endian.little) * g).round().clamp(-32768, 32767);
    dst.setInt16(i * 2, sample, Endian.little);
  }
  return out;
}

/// Returns the maximum absolute sample amplitude (0..32768) in 16-bit LE PCM.
int computePcmPeak(Uint8List pcmBytes) {
  if (pcmBytes.length < 2) return 0;
  final bd = ByteData.sublistView(pcmBytes);
  final count = pcmBytes.length ~/ 2;
  var peak = 0;
  for (var i = 0; i < count; i++) {
    final v = bd.getInt16(i * 2, Endian.little).abs();
    if (v > peak) peak = v;
  }
  return peak;
}

/// Returns true if the PCM buffer contains no meaningful audio signal above [minPeak].
bool isPcmEffectivelySilent(Uint8List pcmBytes, {int minPeak = 120}) {
  return pcmBytes.length < 2 || computePcmPeak(pcmBytes) < minPeak;
}

/// Detects whether 16kHz / 16-bit signed LE / mono PCM contains sustained audible speech
/// rather than empty audio, digital silence, mic noise floor, or a single brief click/pop.
///
/// Evaluates 40ms frames (1280 bytes = 640 samples) and requires at least
/// [minActiveFrames] frames exceeding both [minFrameRms] (~ -49 dBFS) and
/// [minFramePeak] (~ -38 dBFS).
bool hasAudibleSpeech(
  Uint8List pcmBytes, {
  double minFrameRms = 0.0035,
  double minFramePeak = 0.012,
  int minActiveFrames = 3,
}) {
  const frameBytes = 1280; // 40ms @ 16kHz, 16-bit mono
  const minTotalBytes = 3200; // 100ms minimum duration for any real utterance
  if (pcmBytes.length < minTotalBytes) return false;

  final bd = ByteData.sublistView(pcmBytes);
  var activeFrames = 0;

  for (var offset = 0; offset + 2 <= pcmBytes.length; offset += frameBytes) {
    final end = min(offset + frameBytes, pcmBytes.length);
    final sampleCount = (end - offset) ~/ 2;
    if (sampleCount <= 0) continue;

    double sumSq = 0;
    double peak = 0;
    for (var i = 0; i < sampleCount; i++) {
      final s = bd.getInt16(offset + i * 2, Endian.little) / 32768.0;
      final a = s.abs();
      if (a > peak) peak = a;
      sumSq += s * s;
    }
    final rms = sqrt(sumSq / sampleCount);
    if (rms >= minFrameRms && peak >= minFramePeak) {
      activeFrames += 1;
      if (activeFrames >= minActiveFrames) return true;
    }
  }
  return false;
}

/// Result of silence trimming / normalization that preserves leading frame offset
/// so iFlytek ISE 10ms timestamps remain aligned with the untrimmed recording WAV.
class TrimmedPcmResult {
  final Uint8List bytes;
  final int leadingTrimFrames;

  const TrimmedPcmResult({
    required this.bytes,
    required this.leadingTrimFrames,
  });
}

/// Trims leading and trailing silent windows (20ms / 640B) from 16kHz/16-bit/mono PCM,
/// preserving [padMs] of context on both ends, and returns the exact leading trim offset
/// in 10ms frames (320 bytes/frame).
TrimmedPcmResult trimPcmSilenceWithOffset(
  Uint8List pcmBytes, {
  int silencePeakThreshold = 200,
  int padMs = 250,
  int minRemainingMs = 400,
}) {
  const bytesPerMs = 32; // 16000 samples/s * 2 bytes / 1000
  const bytesPerFrame = 320; // 10ms frame
  const windowBytes = 640; // 20ms
  final alignedLen = pcmBytes.length - (pcmBytes.length % 2);
  if (alignedLen < windowBytes) {
    return TrimmedPcmResult(bytes: pcmBytes, leadingTrimFrames: 0);
  }

  var firstActive = -1;
  var lastActiveEnd = -1;
  for (var off = 0; off < alignedLen; off += windowBytes) {
    final end = min(off + windowBytes, alignedLen);
    if (end - off < 2) break;
    final winPeak = computePcmPeak(Uint8List.sublistView(pcmBytes, off, end));
    if (winPeak >= silencePeakThreshold) {
      if (firstActive == -1) firstActive = off;
      lastActiveEnd = end;
    }
  }
  if (firstActive == -1 || lastActiveEnd <= firstActive) {
    return TrimmedPcmResult(bytes: pcmBytes, leadingTrimFrames: 0);
  }

  final padBytes = padMs * bytesPerMs;
  var start = max(0, firstActive - padBytes);
  var end = min(alignedLen, lastActiveEnd + padBytes);
  start -= start % 2;
  end -= end % 2;

  if (end - start < minRemainingMs * bytesPerMs) {
    return TrimmedPcmResult(bytes: pcmBytes, leadingTrimFrames: 0);
  }
  if (start == 0 && end == alignedLen && alignedLen == pcmBytes.length) {
    return TrimmedPcmResult(bytes: pcmBytes, leadingTrimFrames: 0);
  }
  return TrimmedPcmResult(
    bytes: Uint8List.fromList(pcmBytes.sublist(start, end)),
    leadingTrimFrames: start ~/ bytesPerFrame,
  );
}

/// Trims leading and trailing silent windows (20ms / 640B) from 16kHz/16-bit/mono PCM,
/// preserving [padMs] of context on both ends. Returns the original bytes if silent or too short.
Uint8List trimPcmSilence(
  Uint8List pcmBytes, {
  int silencePeakThreshold = 200,
  int padMs = 250,
  int minRemainingMs = 400,
}) =>
    trimPcmSilenceWithOffset(
      pcmBytes,
      silencePeakThreshold: silencePeakThreshold,
      padMs: padMs,
      minRemainingMs: minRemainingMs,
    ).bytes;

/// Prepares 16kHz/16-bit/mono PCM for speech evaluation/recognition:
/// optionally trims long silence edges, safely normalizes overly quiet or clipping peaks,
/// and preserves the leading trim offset in 10ms frames.
TrimmedPcmResult normalizePcmWithOffset(
  Uint8List pcmBytes, {
  int targetPeak = 22000,
  double maxBoost = 6.0,
  bool trimSilence = true,
}) {
  if (pcmBytes.length < 2) {
    return TrimmedPcmResult(bytes: pcmBytes, leadingTrimFrames: 0);
  }
  final trimmed = trimSilence
      ? trimPcmSilenceWithOffset(pcmBytes)
      : TrimmedPcmResult(bytes: pcmBytes, leadingTrimFrames: 0);
  final peak = computePcmPeak(trimmed.bytes);
  if (peak < 80) return trimmed;
  if (peak < 10000 || peak > 30500) {
    final scale = (targetPeak / peak).clamp(0.5, maxBoost);
    return TrimmedPcmResult(
      bytes: applyPcmGain(trimmed.bytes, scale),
      leadingTrimFrames: trimmed.leadingTrimFrames,
    );
  }
  return trimmed;
}

/// Prepares 16kHz/16-bit/mono PCM for speech evaluation/recognition:
/// optionally trims long silence edges and safely normalizes overly quiet or clipping peaks.
Uint8List normalizePcmForSpeechEval(
  Uint8List pcmBytes, {
  int targetPeak = 22000,
  double maxBoost = 6.0,
  bool trimSilence = true,
}) =>
    normalizePcmWithOffset(
      pcmBytes,
      targetPeak: targetPeak,
      maxBoost: maxBoost,
      trimSilence: trimSilence,
    ).bytes;

/// Computes normalized loudness (0.0..1.0) using logarithmic dBFS mapping (-55dB..-6dB).
/// Far more responsive to normal phone/laptop speech than linear RMS.
double computeRmsLevel(Uint8List pcmBytes) {
  if (pcmBytes.length < 2) return 0;
  final bd = ByteData.sublistView(pcmBytes);
  final sampleCount = pcmBytes.length ~/ 2;
  double sumSq = 0;
  for (var i = 0; i < sampleCount; i++) {
    final s = bd.getInt16(i * 2, Endian.little) / 32768.0;
    sumSq += s * s;
  }
  final rms = sqrt(sumSq / sampleCount);
  return dbToLevel(20.0 * log(rms + 1e-6) / ln10);
}

/// Maps dBFS (typically -160..0) into visual level meter range 0.0..1.0.
double dbToLevel(double dbfs) {
  if (dbfs.isNaN || dbfs.isInfinite) return 0.0;
  // Treat -55 dBFS as silence floor and -6 dBFS as full scale for natural voice speech.
  final normalized = (dbfs + 55.0) / 49.0;
  return normalized.clamp(0.0, 1.0);
}

/// Splits long 16k/16bit/mono PCM (>50s) along quiet valleys so iFlytek IAT never exceeds 60s or cuts words.
List<Uint8List> splitPcmBySilence(
  Uint8List pcmBytes, {
  int minChunkSec = 42,
  int maxChunkSec = 55,
}) {
  const bytesPerSec = 32000;
  if (pcmBytes.length <= maxChunkSec * bytesPerSec) {
    return [pcmBytes];
  }
  final segments = <Uint8List>[];
  var start = 0;
  const windowBytes = 6400; // 200ms
  while (start < pcmBytes.length) {
    final remaining = pcmBytes.length - start;
    if (remaining <= maxChunkSec * bytesPerSec) {
      segments.add(Uint8List.fromList(pcmBytes.sublist(start)));
      break;
    }
    final searchStart = start + minChunkSec * bytesPerSec;
    final searchEnd = min(pcmBytes.length - windowBytes, start + maxChunkSec * bytesPerSec);
    var bestPos = searchEnd;
    double bestRms = double.infinity;
    for (var pos = searchStart; pos <= searchEnd; pos += windowBytes) {
      final lvl = computeRmsLevel(
        Uint8List.sublistView(pcmBytes, pos, min(pos + windowBytes, pcmBytes.length)),
      );
      if (lvl < bestRms) {
        bestRms = lvl;
        bestPos = pos + (windowBytes ~/ 2);
      }
    }
    final aligned = bestPos - (bestPos % 2);
    segments.add(Uint8List.fromList(pcmBytes.sublist(start, aligned)));
    start = aligned;
  }
  return segments;
}

/// Generates a loud, crisp dual-harmonic exam "beep" prompt WAV (1046Hz + 2092Hz, peak ~0.95)
/// tuned to cut through phone speakers clearly at normal media volume.
Uint8List generateBeepWav({int freqHz = 1046, int durationMs = 460}) {
  const sampleRate = 16000;
  final totalSamples = (sampleRate * durationMs) ~/ 1000;
  final raw = Float64List(totalSamples);
  double maxAbs = 0.0001;
  final fadeIn = min(240, totalSamples ~/ 10);
  final fadeOut = min(640, totalSamples ~/ 6);
  for (var i = 0; i < totalSamples; i++) {
    double env = 1.0;
    if (i < fadeIn) {
      env = i / fadeIn;
    } else if (i > totalSamples - fadeOut) {
      env = (totalSamples - i) / fadeOut;
    }
    final wave =
        (sin(2 * pi * freqHz * i / sampleRate) * 0.72 +
            sin(2 * pi * freqHz * 2 * i / sampleRate) * 0.28) *
        env;
    raw[i] = wave;
    final a = wave.abs();
    if (a > maxAbs) maxAbs = a;
  }
  final pcm = Uint8List(totalSamples * 2);
  final bd = ByteData.sublistView(pcm);
  final gain = 0.95 / maxAbs;
  for (var i = 0; i < totalSamples; i++) {
    final sample = (raw[i] * gain * 32767).round().clamp(-32768, 32767);
    bd.setInt16(i * 2, sample, Endian.little);
  }
  return wrapPcm16kMonoAsWav(pcm);
}

/// Generates a bright, loud headset verification chime WAV in memory (peak 0.92).
Uint8List generateHeadsetTestWav() {
  const sampleRate = 16000;
  final notes = [
    (523.25, 220), // C5
    (659.25, 220), // E5
    (783.99, 300), // G5
    (1046.5, 420), // C6
  ];
  final builder = BytesBuilder(copy: false);
  for (final (freq, ms) in notes) {
    final samples = (sampleRate * ms) ~/ 1000;
    final chunk = Uint8List(samples * 2);
    final bd = ByteData.sublistView(chunk);
    for (var i = 0; i < samples; i++) {
      final attack = min(1.0, i / 200.0);
      final decay = max(0.0, 1.0 - (i / samples) * 0.55);
      final wave = sin(2 * pi * freq * i / sampleRate) * 0.8 +
          sin(2 * pi * freq * 2 * i / sampleRate) * 0.2;
      final val = (wave * 0.92 * attack * decay * 32767)
          .round()
          .clamp(-32768, 32767);
      bd.setInt16(i * 2, val, Endian.little);
    }
    builder.add(chunk);
  }
  return wrapPcm16kMonoAsWav(builder.takeBytes());
}
