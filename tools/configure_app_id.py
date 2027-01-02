#!/usr/bin/env python3
"""Configure unified Android package name, iOS Bundle ID, and MacOS bundle/sandbox settings for OpenCELST.

Because `flutter create --org <org> --project-name opencelst .` always joins
`<org>.<project-name>`, run this script after `flutter create` to pin Android
(`namespace`, `applicationId`, `MainActivity` package/path), iOS
(`PRODUCT_BUNDLE_IDENTIFIER`, deployment target, mic permission), and MacOS
(`AppInfo.xcconfig`, `PRODUCT_BUNDLE_IDENTIFIER`, deployment target 11.0,
sandbox entitlements, mic permission, Podfile, window size, menu title) to the
exact identifier (default: cv.opencelst.app).

Usage:
  python3 tools/configure_app_id.py --id cv.opencelst.app [--root .]
"""
from __future__ import annotations

import argparse
import plistlib
import re
import sys
from pathlib import Path

DEFAULT_APP_ID = "cv.opencelst.app"
MIC_USAGE_ZH = "OpenCELST 需要使用麦克风进行英语听说模拟考试录音。"


def _prune_empty_dirs(start: Path, stop: Path) -> None:
    cur = start
    while cur != stop and cur.exists():
        try:
            next(cur.iterdir())
            break
        except StopIteration:
            cur.rmdir()
            cur = cur.parent


def _configure_android(root: Path, app_id: str) -> None:
    android_dir = root / "android"
    if not android_dir.exists():
        return

    # 1. Patch build.gradle.kts / build.gradle
    gradle_files = [
        p
        for p in (
            android_dir / "app" / "build.gradle.kts",
            android_dir / "app" / "build.gradle",
        )
        if p.exists()
    ]
    if not gradle_files:
        raise FileNotFoundError("未找到 android/app/build.gradle(.kts)")

    for gf in gradle_files:
        txt = gf.read_text(encoding="utf-8")
        new_txt, ns_count = re.subn(
            r'([ \t]*namespace\s*(?:=\s*)?)(["\'])[^"\']+\2',
            rf'\1"{app_id}"',
            txt,
        )
        new_txt, id_count = re.subn(
            r'([ \t]*applicationId\s*(?:=\s*)?)(["\'])[^"\']+\2',
            rf'\1"{app_id}"',
            new_txt,
        )
        if ns_count == 0 or id_count == 0:
            raise RuntimeError(
                f"{gf} 未匹配到 namespace({ns_count}) 或 applicationId({id_count})"
            )
        gf.write_text(new_txt, encoding="utf-8")

        # Assert and print confirmed lines
        matched_ns = [l.strip() for l in new_txt.splitlines() if re.search(r'\bnamespace\b', l) and app_id in l]
        matched_id = [l.strip() for l in new_txt.splitlines() if re.search(r'\bapplicationId\b', l) and app_id in l]
        if not matched_ns or not matched_id:
            raise RuntimeError(f"{gf} 写入校验失败: {app_id}")
        print(f"[Android] {gf.relative_to(root)}:")
        for line in matched_ns + matched_id:
            print(f"  {line}")

        # 1b. Inject Shizuku API + Provider dependencies idempotently
        is_kts = gf.suffix == ".kts"
        shizuku_deps = (
            [
                'implementation("dev.rikka.shizuku:api:13.1.5")',
                'implementation("dev.rikka.shizuku:provider:13.1.5")',
            ]
            if is_kts
            else [
                "implementation 'dev.rikka.shizuku:api:13.1.5'",
                "implementation 'dev.rikka.shizuku:provider:13.1.5'",
            ]
        )
        missing_deps = [
            dep
            for dep in shizuku_deps
            if (dep.split(":")[0] + ":" + dep.split(":")[1]) not in new_txt
        ]
        if missing_deps:
            dep_lines = "\n".join(f"    {d}" for d in missing_deps)
            m_deps = re.search(r"(\bdependencies\s*\{)", new_txt)
            if m_deps:
                insert_at = m_deps.end()
                new_txt = new_txt[:insert_at] + "\n" + dep_lines + new_txt[insert_at:]
            else:
                new_txt = new_txt.rstrip() + f"\n\ndependencies {{\n{dep_lines}\n}}\n"
            gf.write_text(new_txt, encoding="utf-8")
            print(f"[Android] {gf.relative_to(root)} added Shizuku dependencies")

    # 2. Rewrite MainActivity.{kt,java} package and move to new path
    pkg_rel = Path(*app_id.split("."))
    for lang in ("kotlin", "java"):
        src_root = android_dir / "app" / "src" / "main" / lang
        if not src_root.exists():
            continue
        for ext in ("kt", "java"):
            for ma in list(src_root.rglob(f"MainActivity.{ext}")):
                content = ma.read_text(encoding="utf-8")
                semi = ";" if ext == "java" else ""
                new_content, pkg_count = re.subn(
                    r'^package\s+[\w.]+;?',
                    f"package {app_id}{semi}",
                    content,
                    count=1,
                    flags=re.MULTILINE,
                )
                if pkg_count == 0:
                    raise RuntimeError(f"{ma} 未找到 package 声明")
                if (
                    ext == "kt"
                    and "FlutterActivity" in new_content
                    and (
                        "setDecorFitsSystemWindows" not in new_content
                        or "cv.opencelst.app/browser" not in new_content
                        or "cv.opencelst.app/notifications" not in new_content
                        or "cv.opencelst.app/updater" not in new_content
                        or "saveFileToDownloads" not in new_content
                        or "apkFile.delete()" not in new_content
                        or "UpdateForegroundService" not in new_content
                        or "requestInstallPackagesPermission" not in new_content
                        or "runShizukuInstallCmd" not in new_content
                        or "cv.opencelst.app/wakelock" not in new_content
                        or "decorView.keepScreenOn" not in new_content
                        or "requestMediaPermissions" not in new_content
                    )
                ):
                    new_content = (
                        f"package {app_id}\n\n"
                        "import android.Manifest\n"
                        "import android.app.DownloadManager\n"
                        "import android.app.NotificationChannel\n"
                        "import android.app.NotificationManager\n"
                        "import android.app.PendingIntent\n"
                        "import android.content.ContentValues\n"
                        "import android.content.Context\n"
                        "import android.content.Intent\n"
                        "import android.content.pm.PackageManager\n"
                        "import android.graphics.Color\n"
                        "import android.media.MediaScannerConnection\n"
                        "import android.net.Uri\n"
                        "import android.os.Build\n"
                        "import android.os.Bundle\n"
                        "import android.os.Environment\n"
                        "import android.provider.MediaStore\n"
                        "import android.provider.Settings\n"
                        "import android.view.WindowManager\n"
                        "import android.webkit.CookieManager\n"
                        "import android.webkit.MimeTypeMap\n"
                        "import androidx.core.app.ActivityCompat\n"
                        "import androidx.core.app.NotificationCompat\n"
                        "import androidx.core.app.NotificationManagerCompat\n"
                        "import androidx.core.content.ContextCompat\n"
                        "import androidx.core.content.FileProvider\n"
                        "import androidx.core.view.WindowCompat\n"
                        "import io.flutter.embedding.android.FlutterActivity\n"
                        "import io.flutter.embedding.engine.FlutterEngine\n"
                        "import io.flutter.plugin.common.MethodChannel\n"
                        "import rikka.shizuku.Shizuku\n"
                        "import java.io.File\n"
                        "import java.io.FileInputStream\n"
                        "import java.io.FileOutputStream\n"
                        "import java.util.concurrent.Executors\n\n"
                        "class MainActivity : FlutterActivity() {\n"
                        '    private val browserChannelName = "cv.opencelst.app/browser"\n'
                        '    private val notifyChannelName = "cv.opencelst.app/notifications"\n'
                        '    private val updaterChannelName = "cv.opencelst.app/updater"\n'
                        '    private val wakelockChannelName = "cv.opencelst.app/wakelock"\n'
                        '    private val notifyChanId = "opencelst_ai_jobs"\n'
                        '    private val updateNotifyChanId = "opencelst_update_progress"\n'
                        "    private val updateNotifyId = 2099\n"
                        '    private val notifyPayloadExtra = "opencelst_notify_payload"\n'
                        '    private val shizukuPackage = "moe.shizuku.privileged.api"\n'
                        "    private val shizukuRequestCode = 1043\n"
                        "    private val mediaPermRequestCode = 1044\n"
                        "    private val ioExecutor = Executors.newSingleThreadExecutor()\n"
                        "    private var nextNotifyId = 2001\n"
                        "    private var pendingNotifyPayload: String? = null\n"
                        "    private var notifyChannel: MethodChannel? = null\n"
                        "    private var pendingShizukuResult: MethodChannel.Result? = null\n"
                        "    private var pendingMediaPermResult: MethodChannel.Result? = null\n"
                        "    private var screenKeepAwakeEnabled = false\n\n"
                        "    private val shizukuPermissionListener =\n"
                        "        Shizuku.OnRequestPermissionResultListener { requestCode, grantResult ->\n"
                        "            if (requestCode == shizukuRequestCode) {\n"
                        "                val cb = pendingShizukuResult\n"
                        "                pendingShizukuResult = null\n"
                        "                val status = if (grantResult == PackageManager.PERMISSION_GRANTED) {\n"
                        '                    "ready"\n'
                        "                } else {\n"
                        '                    "permission_required"\n'
                        "                }\n"
                        "                runOnUiThread { cb?.success(status) }\n"
                        "            }\n"
                        "        }\n\n"
                        "    override fun onDestroy() {\n"
                        "        screenKeepAwakeEnabled = false\n"
                        "        try {\n"
                        "            Shizuku.removeRequestPermissionResultListener(shizukuPermissionListener)\n"
                        "        } catch (_: Throwable) {}\n"
                        "        pendingShizukuResult = null\n"
                        "        ioExecutor.shutdown()\n"
                        "        super.onDestroy()\n"
                        "    }\n\n"
                        "    private fun applyScreenKeepAwake() {\n"
                        "        runOnUiThread {\n"
                        "            if (screenKeepAwakeEnabled) {\n"
                        "                window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)\n"
                        "            } else {\n"
                        "                window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)\n"
                        "            }\n"
                        "            window.decorView.keepScreenOn = screenKeepAwakeEnabled\n"
                        "        }\n"
                        "    }\n\n"
                        "    override fun onResume() {\n"
                        "        super.onResume()\n"
                        "        if (screenKeepAwakeEnabled) {\n"
                        "            applyScreenKeepAwake()\n"
                        "        }\n"
                        "    }\n\n"
                        "    override fun onWindowFocusChanged(hasFocus: Boolean) {\n"
                        "        super.onWindowFocusChanged(hasFocus)\n"
                        "        if (hasFocus && screenKeepAwakeEnabled) {\n"
                        "            applyScreenKeepAwake()\n"
                        "        }\n"
                        "    }\n\n"
                        "    override fun onCreate(savedInstanceState: Bundle?) {\n"
                        "        WindowCompat.setDecorFitsSystemWindows(window, false)\n"
                        '        @Suppress("DEPRECATION")\n'
                        "        window.statusBarColor = Color.TRANSPARENT\n"
                        '        @Suppress("DEPRECATION")\n'
                        "        window.navigationBarColor = Color.TRANSPARENT\n"
                        "        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {\n"
                        "            window.isStatusBarContrastEnforced = false\n"
                        "            window.isNavigationBarContrastEnforced = false\n"
                        "        }\n"
                        "        super.onCreate(savedInstanceState)\n"
                        "        try {\n"
                        "            Shizuku.addRequestPermissionResultListener(shizukuPermissionListener)\n"
                        "        } catch (_: Throwable) {}\n"
                        "        handleNotifyIntent(intent, emitToDart = false)\n"
                        "    }\n\n"
                        "    override fun onNewIntent(intent: Intent) {\n"
                        "        super.onNewIntent(intent)\n"
                        "        setIntent(intent)\n"
                        "        handleNotifyIntent(intent, emitToDart = true)\n"
                        "    }\n\n"
                        "    private fun handleNotifyIntent(intent: Intent?, emitToDart: Boolean) {\n"
                        "        val payload = intent?.getStringExtra(notifyPayloadExtra)?.trim().orEmpty()\n"
                        "        if (payload.isEmpty()) return\n"
                        "        intent?.removeExtra(notifyPayloadExtra)\n"
                        "        if (emitToDart && notifyChannel != null) {\n"
                        '            notifyChannel?.invokeMethod("onNotificationTap", payload)\n'
                        "        } else {\n"
                        "            pendingNotifyPayload = payload\n"
                        "        }\n"
                        "    }\n\n"
                        "    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {\n"
                        "        super.configureFlutterEngine(flutterEngine)\n"
                        "        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, browserChannelName)\n"
                        "            .setMethodCallHandler { call, result ->\n"
                        "                when (call.method) {\n"
                        '                    "openExternalUrl" -> {\n'
                        '                        val url = call.argument<String>("url")?.trim().orEmpty()\n'
                        "                        result.success(openExternalUrl(url))\n"
                        "                    }\n"
                        '                    "downloadUrl" -> {\n'
                        '                        val url = call.argument<String>("url")?.trim().orEmpty()\n'
                        '                        val filename = call.argument<String>("filename")\n'
                        '                        val mimeType = call.argument<String>("mimeType")\n'
                        '                        val userAgent = call.argument<String>("userAgent")\n'
                        '                        val referer = call.argument<String>("referer")\n'
                        "                        result.success(enqueueDownload(url, filename, mimeType, userAgent, referer))\n"
                        "                    }\n"
                        '                    "saveBytesToDownloads" -> {\n'
                        '                        val filename = call.argument<String>("filename")?.trim().orEmpty()\n'
                        '                        val bytes = call.argument<ByteArray>("bytes")\n'
                        '                        val mimeType = call.argument<String>("mimeType")\n'
                        "                        if (bytes == null) {\n"
                        "                            result.success(null)\n"
                        "                        } else {\n"
                        "                            try {\n"
                        "                                ioExecutor.execute {\n"
                        "                                    val saved = saveBytesToDownloads(filename, bytes, mimeType)\n"
                        "                                    runOnUiThread { result.success(saved) }\n"
                        "                                }\n"
                        "                            } catch (_: Exception) {\n"
                        "                                result.success(null)\n"
                        "                            }\n"
                        "                        }\n"
                        "                    }\n"
                        '                    "saveFileToDownloads" -> {\n'
                        '                        val sourcePath = call.argument<String>("sourcePath")?.trim().orEmpty()\n'
                        '                        val filename = call.argument<String>("filename")?.trim().orEmpty()\n'
                        '                        val mimeType = call.argument<String>("mimeType")\n'
                        "                        if (sourcePath.isEmpty()) {\n"
                        "                            result.success(null)\n"
                        "                        } else {\n"
                        "                            try {\n"
                        "                                ioExecutor.execute {\n"
                        "                                    val saved = saveFileToDownloads(sourcePath, filename, mimeType)\n"
                        "                                    runOnUiThread { result.success(saved) }\n"
                        "                                }\n"
                        "                            } catch (_: Exception) {\n"
                        "                                result.success(null)\n"
                        "                            }\n"
                        "                        }\n"
                        "                    }\n"
                        '                    "deleteDownloadedFile" -> {\n'
                        '                        val raw = call.argument<String>("uri")?.trim().orEmpty()\n'
                        "                        result.success(deleteDownloadedUri(raw))\n"
                        "                    }\n"
                        '                    "openDownloadsFolder" -> {\n'
                        "                        result.success(openDownloadsFolder())\n"
                        "                    }\n"
                        '                    "requestMediaPermissions" -> {\n'
                        '                        val wantAudio = call.argument<Boolean>("audio") == true\n'
                        '                        val wantVideo = call.argument<Boolean>("video") == true\n'
                        "                        requestMediaPermissions(wantAudio, wantVideo, result)\n"
                        "                    }\n"
                        "                    else -> result.notImplemented()\n"
                        "                }\n"
                        "            }\n"
                        "        val nch = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, notifyChannelName)\n"
                        "        notifyChannel = nch\n"
                        "        nch.setMethodCallHandler { call, result ->\n"
                        "                when (call.method) {\n"
                        '                    "requestPermission" -> {\n'
                        "                        result.success(requestPostNotifications())\n"
                        "                    }\n"
                        '                    "getInitialPayload" -> {\n'
                        "                        val p = pendingNotifyPayload\n"
                        "                        pendingNotifyPayload = null\n"
                        "                        result.success(p)\n"
                        "                    }\n"
                        '                    "show" -> {\n'
                        '                        val title = call.argument<String>("title")?.trim().orEmpty()\n'
                        '                        val body = call.argument<String>("body")?.trim().orEmpty()\n'
                        '                        val payload = call.argument<String>("payload")?.trim().orEmpty()\n'
                        '                        val tag = call.argument<String>("tag")?.trim().orEmpty()\n'
                        "                        result.success(showLocalNotification(title, body, payload, tag))\n"
                        "                    }\n"
                        '                    "showProgress" -> {\n'
                        '                        val title = call.argument<String>("title")?.trim().orEmpty()\n'
                        '                        val body = call.argument<String>("body")?.trim().orEmpty()\n'
                        '                        val payload = call.argument<String>("payload")?.trim().orEmpty()\n'
                        '                        val progress = (call.argument<Number>("progress")?.toInt()) ?: -1\n'
                        '                        val max = (call.argument<Number>("max")?.toInt()) ?: 100\n'
                        '                        val indeterminate = call.argument<Boolean>("indeterminate") ?: (progress < 0)\n'
                        '                        val ongoing = call.argument<Boolean>("ongoing") ?: true\n'
                        "                        result.success(showProgressNotification(title, body, progress, max, indeterminate, ongoing, payload))\n"
                        "                    }\n"
                        '                    "cancel" -> {\n'
                        '                        val tag = call.argument<String>("tag")?.trim().orEmpty()\n'
                        '                        if (tag == "app_update") {\n'
                        "                            try {\n"
                        "                                NotificationManagerCompat.from(this).cancel(updateNotifyId)\n"
                        "                            } catch (_: Throwable) {}\n"
                        "                        }\n"
                        "                        result.success(true)\n"
                        "                    }\n"
                        "                    else -> result.notImplemented()\n"
                        "                }\n"
                        "            }\n"
                        "        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, updaterChannelName)\n"
                        "            .setMethodCallHandler { call, result ->\n"
                        "                when (call.method) {\n"
                        '                    "getSupportedAbis" -> {\n'
                        "                        result.success(Build.SUPPORTED_ABIS.toList())\n"
                        "                    }\n"
                        '                    "getUpdateCacheDir" -> {\n'
                        '                        val dir = File(cacheDir, "updates")\n'
                        "                        if (!dir.exists()) dir.mkdirs()\n"
                        "                        result.success(dir.absolutePath)\n"
                        "                    }\n"
                        '                    "getShizukuStatus" -> {\n'
                        "                        result.success(queryShizukuStatus())\n"
                        "                    }\n"
                        '                    "requestShizukuPermission" -> {\n'
                        "                        val status = queryShizukuStatus()\n"
                        '                        if (status == "permission_required") {\n'
                        "                            try {\n"
                        '                                pendingShizukuResult?.success("permission_required")\n'
                        "                                pendingShizukuResult = result\n"
                        "                                Shizuku.requestPermission(shizukuRequestCode)\n"
                        "                            } catch (_: Throwable) {\n"
                        "                                pendingShizukuResult = null\n"
                        '                                result.success("not_running")\n'
                        "                            }\n"
                        "                        } else {\n"
                        "                            result.success(status)\n"
                        "                        }\n"
                        "                    }\n"
                        '                    "startBackgroundUpdateService" -> {\n'
                        '                        val title = call.argument<String>("title")?.trim().orEmpty()\n'
                        '                        val body = call.argument<String>("body")?.trim().orEmpty()\n'
                        '                        val payload = call.argument<String>("payload")?.trim().orEmpty()\n'
                        '                        val progress = (call.argument<Number>("progress")?.toInt()) ?: -1\n'
                        '                        val max = (call.argument<Number>("max")?.toInt()) ?: 100\n'
                        '                        val indeterminate = call.argument<Boolean>("indeterminate") ?: (progress < 0)\n'
                        "                        try {\n"
                        "                            val svcIntent = Intent(this, UpdateForegroundService::class.java).apply {\n"
                        "                                action = UpdateForegroundService.ACTION_START_OR_UPDATE\n"
                        "                                putExtra(UpdateForegroundService.EXTRA_TITLE, title)\n"
                        "                                putExtra(UpdateForegroundService.EXTRA_BODY, body)\n"
                        "                                putExtra(UpdateForegroundService.EXTRA_PROGRESS, progress)\n"
                        "                                putExtra(UpdateForegroundService.EXTRA_MAX, max)\n"
                        "                                putExtra(UpdateForegroundService.EXTRA_INDETERMINATE, indeterminate)\n"
                        "                                putExtra(UpdateForegroundService.EXTRA_PAYLOAD, payload)\n"
                        "                            }\n"
                        "                            ContextCompat.startForegroundService(this, svcIntent)\n"
                        "                            result.success(true)\n"
                        "                        } catch (_: Throwable) {\n"
                        "                            showProgressNotification(title, body, progress, max, indeterminate, true, payload)\n"
                        "                            result.success(false)\n"
                        "                        }\n"
                        "                    }\n"
                        '                    "updateBackgroundUpdateService" -> {\n'
                        '                        val title = call.argument<String>("title")?.trim().orEmpty()\n'
                        '                        val body = call.argument<String>("body")?.trim().orEmpty()\n'
                        '                        val payload = call.argument<String>("payload")?.trim().orEmpty()\n'
                        '                        val progress = (call.argument<Number>("progress")?.toInt()) ?: -1\n'
                        '                        val max = (call.argument<Number>("max")?.toInt()) ?: 100\n'
                        '                        val indeterminate = call.argument<Boolean>("indeterminate") ?: (progress < 0)\n'
                        "                        result.success(showProgressNotification(title, body, progress, max, indeterminate, true, payload))\n"
                        "                    }\n"
                        '                    "stopBackgroundUpdateService" -> {\n'
                        "                        try {\n"
                        "                            val stopIntent = Intent(this, UpdateForegroundService::class.java).apply {\n"
                        "                                action = UpdateForegroundService.ACTION_STOP\n"
                        "                            }\n"
                        "                            stopService(stopIntent)\n"
                        "                        } catch (_: Throwable) {}\n"
                        "                        result.success(true)\n"
                        "                    }\n"
                        '                    "canRequestPackageInstalls" -> {\n'
                        "                        result.success(canInstallPackages())\n"
                        "                    }\n"
                        '                    "requestInstallPackagesPermission" -> {\n'
                        "                        result.success(requestInstallPackagesPermission())\n"
                        "                    }\n"
                        '                    "installApk" -> {\n'
                        '                        val filePath = call.argument<String>("filePath")?.trim().orEmpty()\n'
                        '                        val preferShizuku = call.argument<Boolean>("preferShizuku") ?: true\n'
                        "                        handleInstallApk(filePath, preferShizuku, result)\n"
                        "                    }\n"
                        "                    else -> result.notImplemented()\n"
                        "                }\n"
                        "            }\n"
                        "        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, wakelockChannelName)\n"
                        "            .setMethodCallHandler { call, result ->\n"
                        "                when (call.method) {\n"
                        '                    "setScreenKeepAwake" -> {\n'
                        '                        val enabled = call.argument<Boolean>("enabled") ?: false\n'
                        "                        screenKeepAwakeEnabled = enabled\n"
                        "                        applyScreenKeepAwake()\n"
                        "                        result.success(true)\n"
                        "                    }\n"
                        "                    else -> result.notImplemented()\n"
                        "                }\n"
                        "            }\n"
                        "    }\n\n"
                        "    private fun queryShizukuStatus(): String {\n"
                        "        try {\n"
                        "            if (Shizuku.pingBinder()) {\n"
                        "                if (Shizuku.isPreV11()) {\n"
                        '                    return "not_running"\n'
                        "                }\n"
                        "                return if (Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED) {\n"
                        '                    "ready"\n'
                        "                } else {\n"
                        '                    "permission_required"\n'
                        "                }\n"
                        "            }\n"
                        "        } catch (_: Throwable) {}\n"
                        "        return try {\n"
                        '            @Suppress("DEPRECATION")\n'
                        "            packageManager.getPackageInfo(shizukuPackage, 0)\n"
                        '            "not_running"\n'
                        "        } catch (_: PackageManager.NameNotFoundException) {\n"
                        '            "not_installed"\n'
                        "        } catch (_: Throwable) {\n"
                        '            "not_installed"\n'
                        "        }\n"
                        "    }\n\n"
                        "    private fun handleInstallApk(\n"
                        "        filePath: String,\n"
                        "        preferShizuku: Boolean,\n"
                        "        result: MethodChannel.Result\n"
                        "    ) {\n"
                        "        val apkFile = File(filePath)\n"
                        "        if (!apkFile.isFile || apkFile.length() <= 0L) {\n"
                        "            result.success(\n"
                        "                mapOf(\n"
                        '                    "ok" to false,\n'
                        '                    "usedShizuku" to false,\n'
                        '                    "needsPermission" to false,\n'
                        '                    "needsUserAction" to false,\n'
                        '                    "message" to "安装包文件不存在或已损坏"\n'
                        "                )\n"
                        "            )\n"
                        "            return\n"
                        "        }\n"
                        "        val shizukuReady = queryShizukuStatus() == \"ready\"\n"
                        "        if (shizukuReady) {\n"
                        "            Thread {\n"
                        "                val (ok, detail) = trySilentInstallViaShizuku(apkFile)\n"
                        "                runOnUiThread {\n"
                        "                    if (ok) {\n"
                        "                        result.success(\n"
                        "                            mapOf(\n"
                        '                                "ok" to true,\n'
                        '                                "usedShizuku" to true,\n'
                        '                                "needsPermission" to false,\n'
                        '                                "needsUserAction" to false,\n'
                        '                                "message" to "已通过 Shizuku 静默安装更新"\n'
                        "                            )\n"
                        "                        )\n"
                        "                    } else {\n"
                        "                        val trimmedDetail = detail.trim()\n"
                        '                        val errMsg = if (trimmedDetail.isNotEmpty()) {\n'
                        '                            "Shizuku 安装失败：$trimmedDetail"\n'
                        "                        } else {\n"
                        '                            "Shizuku 安装失败，请检查 Shizuku 服务状态后重试"\n'
                        "                        }\n"
                        "                        result.success(\n"
                        "                            mapOf(\n"
                        '                                "ok" to false,\n'
                        '                                "usedShizuku" to true,\n'
                        '                                "needsPermission" to false,\n'
                        '                                "needsUserAction" to false,\n'
                        '                                "message" to errMsg\n'
                        "                            )\n"
                        "                        )\n"
                        "                    }\n"
                        "                }\n"
                        "            }.start()\n"
                        "            return\n"
                        "        }\n"
                        "        result.success(launchSystemInstaller(apkFile))\n"
                        "    }\n\n"
                        "    private fun runShizukuInstallCmd(apkFile: File, cmdStr: String): Pair<Boolean, String> {\n"
                        "        var proc: Process? = null\n"
                        "        return try {\n"
                        '            val method = Shizuku::class.java.getDeclaredMethod(\n'
                        '                "newProcess",\n'
                        "                Array<String>::class.java,\n"
                        "                Array<String>::class.java,\n"
                        "                String::class.java\n"
                        "            )\n"
                        "            method.isAccessible = true\n"
                        '            val cmd = arrayOf("sh", "-c", cmdStr)\n'
                        '            val activeProc = method.invoke(null, cmd, null, null) as? Process ?: return Pair(false, "无法创建 Shizuku 进程")\n'
                        "            proc = activeProc\n"
                        "            val outputBuf = StringBuilder()\n"
                        "            val readerThread = Thread {\n"
                        "                try {\n"
                        "                    activeProc.inputStream.bufferedReader().use { reader ->\n"
                        "                        val text = reader.readText()\n"
                        "                        synchronized(outputBuf) {\n"
                        "                            outputBuf.append(text)\n"
                        "                        }\n"
                        "                    }\n"
                        "                } catch (_: Throwable) {}\n"
                        "            }\n"
                        "            readerThread.start()\n"
                        "            try {\n"
                        "                apkFile.inputStream().use { input ->\n"
                        "                    activeProc.outputStream.use { out ->\n"
                        "                        input.copyTo(out)\n"
                        "                        out.flush()\n"
                        "                    }\n"
                        "                }\n"
                        "            } catch (_: Throwable) {}\n"
                        "            val exitCode = activeProc.waitFor()\n"
                        "            try {\n"
                        "                readerThread.join(2000)\n"
                        "            } catch (_: Throwable) {}\n"
                        "            val stdout = synchronized(outputBuf) { outputBuf.toString() }.trim()\n"
                        '            val ok = exitCode == 0 || stdout.contains("Success")\n'
                        "            Pair(ok, stdout)\n"
                        "        } catch (t: Throwable) {\n"
                        '            Pair(false, t.message.orEmpty())\n'
                        "        } finally {\n"
                        "            try {\n"
                        "                proc?.destroy()\n"
                        "            } catch (_: Throwable) {}\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun trySilentInstallViaShizuku(apkFile: File): Pair<Boolean, String> {\n"
                        "        val size = apkFile.length()\n"
                        '        val safePkg = packageName.replace(Regex("[^A-Za-z0-9._]"), "")\n'
                        '        val cmds = listOf(\n'
                        '            "pm install -r -S $size 2>&1 && (am start -n $safePkg/$safePkg.MainActivity >/dev/null 2>&1 || true)",\n'
                        '            "cmd package install -r -S $size 2>&1 && (am start -n $safePkg/$safePkg.MainActivity >/dev/null 2>&1 || true)"\n'
                        "        )\n"
                        '        var lastDetail = ""\n'
                        "        for (cmdStr in cmds) {\n"
                        "            val (ok, detail) = runShizukuInstallCmd(apkFile, cmdStr)\n"
                        "            if (ok) {\n"
                        "                try {\n"
                        "                    if (apkFile.exists()) apkFile.delete()\n"
                        "                } catch (_: Throwable) {}\n"
                        "                return Pair(true, detail)\n"
                        "            }\n"
                        "            if (detail.isNotBlank()) {\n"
                        "                lastDetail = detail\n"
                        "            }\n"
                        "        }\n"
                        "        return Pair(false, lastDetail)\n"
                        "    }\n\n"
                        "    private fun canInstallPackages(): Boolean {\n"
                        "        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return true\n"
                        "        return try {\n"
                        "            packageManager.canRequestPackageInstalls()\n"
                        "        } catch (_: Throwable) {\n"
                        "            false\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun requestInstallPackagesPermission(): String {\n"
                        "        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O || canInstallPackages()) {\n"
                        '            return "granted"\n'
                        "        }\n"
                        "        return try {\n"
                        "            val permIntent = Intent(\n"
                        "                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,\n"
                        '                Uri.parse("package:$packageName")\n'
                        "            ).apply {\n"
                        "                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)\n"
                        "            }\n"
                        "            startActivity(permIntent)\n"
                        '            "requested"\n'
                        "        } catch (_: Throwable) {\n"
                        "            try {\n"
                        "                val appIntent = Intent(\n"
                        "                    Settings.ACTION_APPLICATION_DETAILS_SETTINGS,\n"
                        '                    Uri.parse("package:$packageName")\n'
                        "                ).apply {\n"
                        "                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)\n"
                        "                }\n"
                        "                startActivity(appIntent)\n"
                        '                "requested"\n'
                        "            } catch (_: Throwable) {\n"
                        '                "unavailable"\n'
                        "            }\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun launchSystemInstaller(apkFile: File): Map<String, Any> {\n"
                        "        return try {\n"
                        "            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !packageManager.canRequestPackageInstalls()) {\n"
                        '                val permIntent = Intent(\n'
                        "                    Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,\n"
                        '                    Uri.parse("package:$packageName")\n'
                        "                ).apply {\n"
                        "                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)\n"
                        "                }\n"
                        "                startActivity(permIntent)\n"
                        "                return mapOf(\n"
                        '                    "ok" to false,\n'
                        '                    "usedShizuku" to false,\n'
                        '                    "needsPermission" to true,\n'
                        '                    "needsUserAction" to true,\n'
                        '                    "message" to "请先在系统设置中允许 OpenCELST 安装未知应用，授权后返回点击「立即安装」"\n'
                        "                )\n"
                        "            }\n"
                        "            val uri = FileProvider.getUriForFile(\n"
                        "                this,\n"
                        '                "$packageName.update_fileprovider",\n'
                        "                apkFile\n"
                        "            )\n"
                        "            val intent = Intent(Intent.ACTION_VIEW).apply {\n"
                        '                setDataAndType(uri, "application/vnd.android.package-archive")\n'
                        "                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)\n"
                        "            }\n"
                        "            startActivity(intent)\n"
                        "            mapOf(\n"
                        '                "ok" to true,\n'
                        '                "usedShizuku" to false,\n'
                        '                "needsPermission" to false,\n'
                        '                "needsUserAction" to true,\n'
                        '                "message" to "已调起系统安装器，请按提示完成覆盖安装"\n'
                        "            )\n"
                        "        } catch (_: Throwable) {\n"
                        "            mapOf(\n"
                        '                "ok" to false,\n'
                        '                "usedShizuku" to false,\n'
                        '                "needsPermission" to false,\n'
                        '                "needsUserAction" to false,\n'
                        '                "message" to "无法调起系统安装器，请手动前往下载目录安装"\n'
                        "            )\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun ensureNotifyChannel() {\n"
                        "        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {\n"
                        "            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return\n"
                        '            val ch = NotificationChannel(notifyChanId, "OpenCELST 任务通知", NotificationManager.IMPORTANCE_DEFAULT)\n'
                        "            nm.createNotificationChannel(ch)\n"
                        '            val updateCh = NotificationChannel(updateNotifyChanId, "OpenCELST 后台更新", NotificationManager.IMPORTANCE_LOW).apply {\n'
                        "                setShowBadge(false)\n"
                        "            }\n"
                        "            nm.createNotificationChannel(updateCh)\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun requestPostNotifications(): Boolean {\n"
                        "        ensureNotifyChannel()\n"
                        "        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return true\n"
                        "        val granted = ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED\n"
                        "        if (!granted) {\n"
                        "            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1042)\n"
                        "        }\n"
                        "        return granted\n"
                        "    }\n\n"
                        "    private fun showLocalNotification(title: String, body: String, payload: String = \"\", tag: String = \"\"): Boolean {\n"
                        "        ensureNotifyChannel()\n"
                        "        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&\n"
                        "            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {\n"
                        "            return false\n"
                        "        }\n"
                        "        return try {\n"
                        '            val notifId = if (tag == "app_update") updateNotifyId else nextNotifyId++\n'
                        "            val tapIntent = Intent(this, MainActivity::class.java).apply {\n"
                        "                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT\n"
                        "                if (payload.isNotEmpty()) putExtra(notifyPayloadExtra, payload)\n"
                        "            }\n"
                        "            val piFlags = PendingIntent.FLAG_UPDATE_CURRENT or if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) PendingIntent.FLAG_IMMUTABLE else 0\n"
                        "            val contentIntent = PendingIntent.getActivity(this, notifId, tapIntent, piFlags)\n"
                        "            val builder = NotificationCompat.Builder(this, notifyChanId)\n"
                        "                .setSmallIcon(applicationInfo.icon)\n"
                        '                .setContentTitle(if (title.isEmpty()) "OpenCELST" else title)\n'
                        "                .setContentText(body)\n"
                        "                .setContentIntent(contentIntent)\n"
                        "                .setAutoCancel(true)\n"
                        "                .setPriority(NotificationCompat.PRIORITY_DEFAULT)\n"
                        "            NotificationManagerCompat.from(this).notify(notifId, builder.build())\n"
                        "            true\n"
                        "        } catch (_: Exception) {\n"
                        "            false\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun showProgressNotification(\n"
                        "        title: String,\n"
                        "        body: String,\n"
                        "        progress: Int,\n"
                        "        max: Int,\n"
                        "        indeterminate: Boolean,\n"
                        "        ongoing: Boolean,\n"
                        "        payload: String\n"
                        "    ): Boolean {\n"
                        "        ensureNotifyChannel()\n"
                        "        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&\n"
                        "            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {\n"
                        "            return false\n"
                        "        }\n"
                        "        return try {\n"
                        '            val effectivePayload = if (payload.isEmpty()) "app_update_progress" else payload\n'
                        "            val tapIntent = Intent(this, MainActivity::class.java).apply {\n"
                        "                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT\n"
                        "                putExtra(notifyPayloadExtra, effectivePayload)\n"
                        "            }\n"
                        "            val piFlags = PendingIntent.FLAG_UPDATE_CURRENT or if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) PendingIntent.FLAG_IMMUTABLE else 0\n"
                        "            val contentIntent = PendingIntent.getActivity(this, updateNotifyId, tapIntent, piFlags)\n"
                        "            val safeMax = if (max > 0) max else 100\n"
                        "            val safeProgress = progress.coerceIn(0, safeMax)\n"
                        "            val builder = NotificationCompat.Builder(this, updateNotifyChanId)\n"
                        "                .setSmallIcon(applicationInfo.icon)\n"
                        '                .setContentTitle(if (title.isEmpty()) "OpenCELST 正在更新" else title)\n'
                        "                .setContentText(body)\n"
                        "                .setContentIntent(contentIntent)\n"
                        "                .setOngoing(ongoing)\n"
                        "                .setOnlyAlertOnce(true)\n"
                        "                .setSilent(true)\n"
                        "                .setAutoCancel(!ongoing)\n"
                        "                .setProgress(safeMax, safeProgress, indeterminate || progress < 0)\n"
                        "                .setPriority(NotificationCompat.PRIORITY_LOW)\n"
                        "            NotificationManagerCompat.from(this).notify(updateNotifyId, builder.build())\n"
                        "            true\n"
                        "        } catch (_: Throwable) {\n"
                        "            false\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun sanitizeFilename(raw: String?): String {\n"
                        '        val base = (raw ?: "").trim().replace(Regex("[/\\\\\\\\<>:\\\"|?*\\\\u0000-\\\\u001F\\\\u007F]"), "_")\n'
                        '            .trimStart(\'.\').trim()\n'
                        '        return if (base.isEmpty()) "download.bin" else base.take(160)\n'
                        "    }\n\n"
                        "    private fun openExternalUrl(rawUrl: String): Boolean {\n"
                        "        val uri = try { Uri.parse(rawUrl) } catch (_: Exception) { return false }\n"
                        "        val scheme = uri.scheme?.lowercase().orEmpty()\n"
                        '        if ((scheme != "http" && scheme != "https") || uri.host.isNullOrEmpty()) return false\n'
                        "        return try {\n"
                        "            val intent = Intent(Intent.ACTION_VIEW, uri).apply {\n"
                        "                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)\n"
                        "            }\n"
                        "            startActivity(intent)\n"
                        "            true\n"
                        "        } catch (_: Exception) {\n"
                        "            false\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun enqueueDownload(\n"
                        "        rawUrl: String,\n"
                        "        filename: String?,\n"
                        "        mimeType: String?,\n"
                        "        userAgent: String?,\n"
                        "        referer: String?\n"
                        "    ): Boolean {\n"
                        "        val uri = try { Uri.parse(rawUrl) } catch (_: Exception) { return false }\n"
                        "        val scheme = uri.scheme?.lowercase().orEmpty()\n"
                        '        if ((scheme != "http" && scheme != "https") || uri.host.isNullOrEmpty()) return false\n'
                        "        val safeName = sanitizeFilename(filename ?: uri.lastPathSegment)\n"
                        "        return try {\n"
                        "            val req = DownloadManager.Request(uri).apply {\n"
                        "                setTitle(safeName)\n"
                        "                setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)\n"
                        "                setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, safeName)\n"
                        "                if (!mimeType.isNullOrBlank()) {\n"
                        "                    setMimeType(mimeType)\n"
                        "                }\n"
                        "                if (!userAgent.isNullOrBlank()) {\n"
                        '                    addRequestHeader("User-Agent", userAgent)\n'
                        "                }\n"
                        "                if (!referer.isNullOrBlank()) {\n"
                        '                    addRequestHeader("Referer", referer)\n'
                        "                }\n"
                        "                val cookie = try { CookieManager.getInstance().getCookie(rawUrl) } catch (_: Exception) { null }\n"
                        "                if (!cookie.isNullOrBlank()) {\n"
                        '                    addRequestHeader("Cookie", cookie)\n'
                        "                }\n"
                        "            }\n"
                        "            val dm = getSystemService(Context.DOWNLOAD_SERVICE) as? DownloadManager ?: return false\n"
                        "            dm.enqueue(req)\n"
                        "            true\n"
                        "        } catch (_: SecurityException) {\n"
                        "            openExternalUrl(rawUrl)\n"
                        "        } catch (_: Exception) {\n"
                        "            false\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun resolveMimeType(filename: String, rawMime: String?): String {\n"
                        '        val cleanRaw = (rawMime ?: "").substringBefore(";").trim().lowercase()\n'
                        '        if (cleanRaw.isNotEmpty() && cleanRaw != "application/octet-stream") {\n'
                        "            return cleanRaw\n"
                        "        }\n"
                        '        val ext = filename.substringAfterLast(\'.\', "").trim().lowercase()\n'
                        "        val mapped = when (ext) {\n"
                        '            "apk" -> "application/vnd.android.package-archive"\n'
                        '            "zip" -> "application/zip"\n'
                        '            "pdf" -> "application/pdf"\n'
                        '            "mp3" -> "audio/mpeg"\n'
                        '            "mp4" -> "video/mp4"\n'
                        '            "wav" -> "audio/wav"\n'
                        '            "m4a" -> "audio/mp4"\n'
                        '            "png" -> "image/png"\n'
                        '            "jpg", "jpeg" -> "image/jpeg"\n'
                        '            "webp" -> "image/webp"\n'
                        '            "txt" -> "text/plain"\n'
                        '            "csv" -> "text/csv"\n'
                        '            "json" -> "application/json"\n'
                        "            else -> if (ext.isNotEmpty()) MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) else null\n"
                        "        }\n"
                        "        return when {\n"
                        "            !mapped.isNullOrBlank() -> mapped\n"
                        "            cleanRaw.isNotEmpty() -> cleanRaw\n"
                        '            else -> "application/octet-stream"\n'
                        "        }\n"
                        "    }\n\n"
                        "    private fun allocateUniqueFile(dir: File, filename: String): File {\n"
                        "        var candidate = File(dir, filename)\n"
                        "        if (!candidate.exists()) return candidate\n"
                        "        val dotIdx = filename.lastIndexOf(\'.\')\n"
                        "        val hasExt = dotIdx > 0 && dotIdx < filename.length - 1\n"
                        "        val stem = if (hasExt) filename.substring(0, dotIdx) else filename\n"
                        '        val ext = if (hasExt) filename.substring(dotIdx) else ""\n'
                        "        for (i in 1..999) {\n"
                        '            candidate = File(dir, "$stem ($i)$ext")\n'
                        "            if (!candidate.exists()) return candidate\n"
                        "        }\n"
                        '        return File(dir, "${stem}_${System.currentTimeMillis()}$ext")\n'
                        "    }\n\n"
                        "    private fun saveFileToDownloads(sourcePath: String, filename: String, mimeType: String?): Map<String, Any>? {\n"
                        "        val src = File(sourcePath)\n"
                        "        if (!src.isFile || !src.canRead()) return null\n"
                        "        val expectedSize = src.length()\n"
                        "        val safeName = sanitizeFilename(filename)\n"
                        "        val resolvedMime = resolveMimeType(safeName, mimeType)\n"
                        "        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {\n"
                        "            var itemUri: Uri? = null\n"
                        "            return try {\n"
                        "                val values = ContentValues().apply {\n"
                        "                    put(MediaStore.Downloads.DISPLAY_NAME, safeName)\n"
                        "                    put(MediaStore.Downloads.MIME_TYPE, resolvedMime)\n"
                        "                    put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)\n"
                        "                    put(MediaStore.Downloads.IS_PENDING, 1)\n"
                        "                }\n"
                        "                val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)\n"
                        "                    ?: return null\n"
                        "                itemUri = uri\n"
                        "                var copiedBytes = 0L\n"
                        "                val outStream = contentResolver.openOutputStream(uri)\n"
                        "                if (outStream == null) {\n"
                        "                    try { contentResolver.delete(uri, null, null) } catch (_: Exception) {}\n"
                        "                    return null\n"
                        "                }\n"
                        "                FileInputStream(src).use { input ->\n"
                        "                    outStream.use { out ->\n"
                        "                        val buf = ByteArray(65536)\n"
                        "                        while (true) {\n"
                        "                            val read = input.read(buf)\n"
                        "                            if (read < 0) break\n"
                        "                            out.write(buf, 0, read)\n"
                        "                            copiedBytes += read\n"
                        "                        }\n"
                        "                        out.flush()\n"
                        "                    }\n"
                        "                }\n"
                        "                if (copiedBytes != expectedSize) {\n"
                        "                    try { contentResolver.delete(uri, null, null) } catch (_: Exception) {}\n"
                        "                    return null\n"
                        "                }\n"
                        "                val doneValues = ContentValues().apply {\n"
                        "                    put(MediaStore.Downloads.IS_PENDING, 0)\n"
                        "                }\n"
                        "                val updated = contentResolver.update(uri, doneValues, null, null)\n"
                        "                if (updated <= 0) {\n"
                        "                    try { contentResolver.delete(uri, null, null) } catch (_: Exception) {}\n"
                        "                    return null\n"
                        "                }\n"
                        "                var actualName = safeName\n"
                        "                try {\n"
                        "                    contentResolver.query(\n"
                        "                        uri,\n"
                        "                        arrayOf(MediaStore.Downloads.DISPLAY_NAME),\n"
                        "                        null,\n"
                        "                        null,\n"
                        "                        null\n"
                        "                    )?.use { cursor ->\n"
                        "                        if (cursor.moveToFirst()) {\n"
                        "                            val idx = cursor.getColumnIndex(MediaStore.Downloads.DISPLAY_NAME)\n"
                        "                            if (idx >= 0) {\n"
                        "                                val queried = cursor.getString(idx)?.trim()\n"
                        "                                if (!queried.isNullOrEmpty()) actualName = queried\n"
                        "                            }\n"
                        "                        }\n"
                        "                    }\n"
                        "                } catch (_: Exception) {}\n"
                        '                mapOf("uri" to uri.toString(), "displayName" to actualName, "size" to copiedBytes)\n'
                        "            } catch (_: Exception) {\n"
                        "                val pending = itemUri\n"
                        "                if (pending != null) {\n"
                        "                    try { contentResolver.delete(pending, null, null) } catch (_: Exception) {}\n"
                        "                }\n"
                        "                null\n"
                        "            }\n"
                        "        } else {\n"
                        "            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M &&\n"
                        "                ContextCompat.checkSelfPermission(this, Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {\n"
                        "                runOnUiThread {\n"
                        "                    ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE), 1043)\n"
                        "                }\n"
                        "                return null\n"
                        "            }\n"
                        "            return try {\n"
                        '                @Suppress("DEPRECATION")\n'
                        "                val dir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)\n"
                        "                if (!dir.exists() && !dir.mkdirs()) return null\n"
                        "                val target = allocateUniqueFile(dir, safeName)\n"
                        "                var copiedBytes = 0L\n"
                        "                FileInputStream(src).use { input ->\n"
                        "                    FileOutputStream(target).use { out ->\n"
                        "                        val buf = ByteArray(65536)\n"
                        "                        while (true) {\n"
                        "                            val read = input.read(buf)\n"
                        "                            if (read < 0) break\n"
                        "                            out.write(buf, 0, read)\n"
                        "                            copiedBytes += read\n"
                        "                        }\n"
                        "                        out.flush()\n"
                        "                    }\n"
                        "                }\n"
                        "                if (!target.isFile || target.length() != expectedSize) {\n"
                        "                    try { if (target.exists()) target.delete() } catch (_: Exception) {}\n"
                        "                    return null\n"
                        "                }\n"
                        "                try {\n"
                        "                    MediaScannerConnection.scanFile(applicationContext, arrayOf(target.absolutePath), arrayOf(resolvedMime), null)\n"
                        "                } catch (_: Exception) {}\n"
                        "                try {\n"
                        '                    @Suppress("DEPRECATION")\n'
                        "                    val dm = getSystemService(Context.DOWNLOAD_SERVICE) as? DownloadManager\n"
                        '                    @Suppress("DEPRECATION")\n'
                        "                    dm?.addCompletedDownload(target.name, target.name, true, resolvedMime, target.absolutePath, copiedBytes, true)\n"
                        "                } catch (_: Exception) {}\n"
                        '                mapOf("uri" to target.absolutePath, "displayName" to target.name, "size" to copiedBytes)\n'
                        "            } catch (_: Exception) {\n"
                        "                null\n"
                        "            }\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun saveBytesToDownloads(filename: String, bytes: ByteArray, mimeType: String?): String? {\n"
                        "        val safeName = sanitizeFilename(filename)\n"
                        "        val resolvedMime = resolveMimeType(safeName, mimeType)\n"
                        "        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {\n"
                        "            var itemUri: Uri? = null\n"
                        "            return try {\n"
                        "                val values = ContentValues().apply {\n"
                        "                    put(MediaStore.Downloads.DISPLAY_NAME, safeName)\n"
                        "                    put(MediaStore.Downloads.MIME_TYPE, resolvedMime)\n"
                        "                    put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)\n"
                        "                    put(MediaStore.Downloads.IS_PENDING, 1)\n"
                        "                }\n"
                        "                val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)\n"
                        "                    ?: return null\n"
                        "                itemUri = uri\n"
                        "                val outStream = contentResolver.openOutputStream(uri)\n"
                        "                if (outStream == null) {\n"
                        "                    try { contentResolver.delete(uri, null, null) } catch (_: Exception) {}\n"
                        "                    return null\n"
                        "                }\n"
                        "                outStream.use { out ->\n"
                        "                    out.write(bytes)\n"
                        "                    out.flush()\n"
                        "                }\n"
                        "                val doneValues = ContentValues().apply {\n"
                        "                    put(MediaStore.Downloads.IS_PENDING, 0)\n"
                        "                }\n"
                        "                val updated = contentResolver.update(uri, doneValues, null, null)\n"
                        "                if (updated <= 0) {\n"
                        "                    try { contentResolver.delete(uri, null, null) } catch (_: Exception) {}\n"
                        "                    return null\n"
                        "                }\n"
                        "                uri.toString()\n"
                        "            } catch (_: Exception) {\n"
                        "                val pending = itemUri\n"
                        "                if (pending != null) {\n"
                        "                    try { contentResolver.delete(pending, null, null) } catch (_: Exception) {}\n"
                        "                }\n"
                        "                null\n"
                        "            }\n"
                        "        } else {\n"
                        "            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M &&\n"
                        "                ContextCompat.checkSelfPermission(this, Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {\n"
                        "                runOnUiThread {\n"
                        "                    ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE), 1043)\n"
                        "                }\n"
                        "                return null\n"
                        "            }\n"
                        "            return try {\n"
                        '                @Suppress("DEPRECATION")\n'
                        "                val dir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)\n"
                        "                if (!dir.exists() && !dir.mkdirs()) return null\n"
                        "                val target = allocateUniqueFile(dir, safeName)\n"
                        "                target.writeBytes(bytes)\n"
                        "                if (!target.isFile || target.length() != bytes.size.toLong()) {\n"
                        "                    try { if (target.exists()) target.delete() } catch (_: Exception) {}\n"
                        "                    return null\n"
                        "                }\n"
                        "                try {\n"
                        "                    MediaScannerConnection.scanFile(applicationContext, arrayOf(target.absolutePath), arrayOf(resolvedMime), null)\n"
                        "                } catch (_: Exception) {}\n"
                        "                try {\n"
                        '                    @Suppress("DEPRECATION")\n'
                        "                    val dm = getSystemService(Context.DOWNLOAD_SERVICE) as? DownloadManager\n"
                        '                    @Suppress("DEPRECATION")\n'
                        "                    dm?.addCompletedDownload(target.name, target.name, true, resolvedMime, target.absolutePath, bytes.size.toLong(), true)\n"
                        "                } catch (_: Exception) {}\n"
                        "                target.absolutePath\n"
                        "            } catch (_: Exception) {\n"
                        "                null\n"
                        "            }\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun deleteDownloadedUri(raw: String): Boolean {\n"
                        "        if (raw.isEmpty()) return false\n"
                        "        return try {\n"
                        '            if (raw.startsWith("content://")) {\n'
                        "                contentResolver.delete(Uri.parse(raw), null, null) > 0\n"
                        "            } else {\n"
                        "                val f = File(raw)\n"
                        "                if (f.exists()) f.delete() else false\n"
                        "            }\n"
                        "        } catch (_: Exception) {\n"
                        "            false\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun requestMediaPermissions(\n"
                        "        wantAudio: Boolean,\n"
                        "        wantVideo: Boolean,\n"
                        "        result: MethodChannel.Result\n"
                        "    ) {\n"
                        "        val missing = mutableListOf<String>()\n"
                        "        val hasAudioNow = ContextCompat.checkSelfPermission(\n"
                        "            this,\n"
                        "            Manifest.permission.RECORD_AUDIO\n"
                        "        ) == PackageManager.PERMISSION_GRANTED\n"
                        "        val hasVideoNow = ContextCompat.checkSelfPermission(\n"
                        "            this,\n"
                        "            Manifest.permission.CAMERA\n"
                        "        ) == PackageManager.PERMISSION_GRANTED\n"
                        "        if (wantAudio && !hasAudioNow) missing.add(Manifest.permission.RECORD_AUDIO)\n"
                        "        if (wantVideo && !hasVideoNow) missing.add(Manifest.permission.CAMERA)\n"
                        "        if (missing.isEmpty()) {\n"
                        '            result.success(mapOf("audio" to hasAudioNow, "video" to hasVideoNow))\n'
                        "            return\n"
                        "        }\n"
                        "        pendingMediaPermResult?.success(\n"
                        '            mapOf("audio" to hasAudioNow, "video" to hasVideoNow)\n'
                        "        )\n"
                        "        pendingMediaPermResult = result\n"
                        "        ActivityCompat.requestPermissions(this, missing.toTypedArray(), mediaPermRequestCode)\n"
                        "    }\n\n"
                        "    override fun onRequestPermissionsResult(\n"
                        "        requestCode: Int,\n"
                        "        permissions: Array<out String>,\n"
                        "        grantResults: IntArray\n"
                        "    ) {\n"
                        "        super.onRequestPermissionsResult(requestCode, permissions, grantResults)\n"
                        "        if (requestCode == mediaPermRequestCode) {\n"
                        "            val hasAudio = ContextCompat.checkSelfPermission(\n"
                        "                this,\n"
                        "                Manifest.permission.RECORD_AUDIO\n"
                        "            ) == PackageManager.PERMISSION_GRANTED\n"
                        "            val hasVideo = ContextCompat.checkSelfPermission(\n"
                        "                this,\n"
                        "                Manifest.permission.CAMERA\n"
                        "            ) == PackageManager.PERMISSION_GRANTED\n"
                        "            val cb = pendingMediaPermResult\n"
                        "            pendingMediaPermResult = null\n"
                        '            cb?.success(mapOf("audio" to hasAudio, "video" to hasVideo))\n'
                        "        }\n"
                        "    }\n\n"
                        "    private fun openDownloadsFolder(): Boolean {\n"
                        "        return try {\n"
                        "            val intent = Intent(DownloadManager.ACTION_VIEW_DOWNLOADS).apply {\n"
                        "                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)\n"
                        "            }\n"
                        "            startActivity(intent)\n"
                        "            true\n"
                        "        } catch (_: Exception) {\n"
                        "            try {\n"
                        "                val fallback = Intent(Intent.ACTION_VIEW).apply {\n"
                        "                    setDataAndType(\n"
                        '                        Uri.parse("content://com.android.externalstorage.documents/document/primary:Download"),\n'
                        '                        "vnd.android.document/directory"\n'
                        "                    )\n"
                        "                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)\n"
                        "                }\n"
                        "                startActivity(fallback)\n"
                        "                true\n"
                        "            } catch (_: Exception) {\n"
                        "                false\n"
                        "            }\n"
                        "        }\n"
                        "    }\n"
                        "}\n"
                    )
                target = src_root / pkg_rel / f"MainActivity.{ext}"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(new_content, encoding="utf-8")
                if ext == "kt" and "FlutterActivity" in new_content:
                    receiver_path = target.parent / "UpdateCleanupReceiver.kt"
                    receiver_src = (
                        f"package {app_id}\n\n"
                        "import android.content.BroadcastReceiver\n"
                        "import android.content.Context\n"
                        "import android.content.Intent\n"
                        "import java.io.File\n\n"
                        "class UpdateCleanupReceiver : BroadcastReceiver() {\n"
                        "    override fun onReceive(context: Context, intent: Intent?) {\n"
                        "        if (intent?.action != Intent.ACTION_MY_PACKAGE_REPLACED) return\n"
                        '        val dir = File(context.cacheDir, "updates")\n'
                        "        if (!dir.exists()) return\n"
                        "        dir.listFiles()?.forEach { file ->\n"
                        "            try {\n"
                        "                if (file.isFile) file.delete()\n"
                        "            } catch (_: Throwable) {}\n"
                        "        }\n"
                        "    }\n"
                        "}\n"
                    )
                    receiver_path.write_text(receiver_src, encoding="utf-8")
                    print(f"[Android] UpdateCleanupReceiver -> {receiver_path.relative_to(root)}")
                    fgs_path = target.parent / "UpdateForegroundService.kt"
                    fgs_src = (
                        f"package {app_id}\n\n"
                        "import android.app.NotificationChannel\n"
                        "import android.app.NotificationManager\n"
                        "import android.app.PendingIntent\n"
                        "import android.app.Service\n"
                        "import android.content.Context\n"
                        "import android.content.Intent\n"
                        "import android.content.pm.ServiceInfo\n"
                        "import android.net.wifi.WifiManager\n"
                        "import android.os.Build\n"
                        "import android.os.IBinder\n"
                        "import android.os.PowerManager\n"
                        "import androidx.core.app.NotificationCompat\n"
                        "import androidx.core.app.NotificationManagerCompat\n\n"
                        "class UpdateForegroundService : Service() {\n"
                        "    companion object {\n"
                        '        const val CHANNEL_ID = "opencelst_update_progress"\n'
                        "        const val NOTIF_ID = 2099\n"
                        '        const val ACTION_START_OR_UPDATE = "cv.opencelst.app.action.UPDATE_FGS_START"\n'
                        '        const val ACTION_STOP = "cv.opencelst.app.action.UPDATE_FGS_STOP"\n'
                        '        const val EXTRA_TITLE = "title"\n'
                        '        const val EXTRA_BODY = "body"\n'
                        '        const val EXTRA_PROGRESS = "progress"\n'
                        '        const val EXTRA_MAX = "max"\n'
                        '        const val EXTRA_INDETERMINATE = "indeterminate"\n'
                        '        const val EXTRA_PAYLOAD = "payload"\n'
                        '        private const val NOTIFY_PAYLOAD_EXTRA = "opencelst_notify_payload"\n'
                        "        private const val WAKELOCK_TIMEOUT_MS = 30L * 60L * 1000L\n"
                        "    }\n\n"
                        "    private var wakeLock: PowerManager.WakeLock? = null\n"
                        "    private var wifiLock: WifiManager.WifiLock? = null\n\n"
                        "    override fun onBind(intent: Intent?): IBinder? = null\n\n"
                        "    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {\n"
                        "        if (intent?.action == ACTION_STOP) {\n"
                        "            releaseLocks()\n"
                        "            try {\n"
                        "                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {\n"
                        "                    stopForeground(STOP_FOREGROUND_REMOVE)\n"
                        "                } else {\n"
                        '                    @Suppress("DEPRECATION")\n'
                        "                    stopForeground(true)\n"
                        "                }\n"
                        "            } catch (_: Throwable) {}\n"
                        "            stopSelf()\n"
                        "            return START_NOT_STICKY\n"
                        "        }\n\n"
                        "        acquireLocks()\n"
                        "        ensureChannel()\n"
                        '        val title = intent?.getStringExtra(EXTRA_TITLE)?.takeIf { it.isNotBlank() } ?: "OpenCELST 正在更新"\n'
                        '        val body = intent?.getStringExtra(EXTRA_BODY).orEmpty()\n'
                        "        val progress = intent?.getIntExtra(EXTRA_PROGRESS, -1) ?: -1\n"
                        "        val max = (intent?.getIntExtra(EXTRA_MAX, 100) ?: 100).coerceAtLeast(1)\n"
                        "        val indeterminate = intent?.getBooleanExtra(EXTRA_INDETERMINATE, progress < 0) ?: (progress < 0)\n"
                        '        val payload = intent?.getStringExtra(EXTRA_PAYLOAD)?.takeIf { it.isNotBlank() } ?: "app_update_progress"\n\n'
                        "        val tapIntent = Intent(this, MainActivity::class.java).apply {\n"
                        "            this.flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT\n"
                        "            putExtra(NOTIFY_PAYLOAD_EXTRA, payload)\n"
                        "        }\n"
                        "        val piFlags = PendingIntent.FLAG_UPDATE_CURRENT or if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) PendingIntent.FLAG_IMMUTABLE else 0\n"
                        "        val contentIntent = PendingIntent.getActivity(this, NOTIF_ID, tapIntent, piFlags)\n"
                        "        val notification = NotificationCompat.Builder(this, CHANNEL_ID)\n"
                        "            .setSmallIcon(applicationInfo.icon)\n"
                        "            .setContentTitle(title)\n"
                        "            .setContentText(body)\n"
                        "            .setContentIntent(contentIntent)\n"
                        "            .setOngoing(true)\n"
                        "            .setOnlyAlertOnce(true)\n"
                        "            .setSilent(true)\n"
                        "            .setProgress(max, progress.coerceIn(0, max), indeterminate || progress < 0)\n"
                        "            .setPriority(NotificationCompat.PRIORITY_LOW)\n"
                        "            .build()\n\n"
                        "        try {\n"
                        "            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {\n"
                        "                startForeground(NOTIF_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)\n"
                        "            } else {\n"
                        "                startForeground(NOTIF_ID, notification)\n"
                        "            }\n"
                        "        } catch (_: Throwable) {\n"
                        "            try {\n"
                        "                NotificationManagerCompat.from(this).notify(NOTIF_ID, notification)\n"
                        "            } catch (_: Throwable) {}\n"
                        "        }\n"
                        "        return START_NOT_STICKY\n"
                        "    }\n\n"
                        "    override fun onDestroy() {\n"
                        "        releaseLocks()\n"
                        "        super.onDestroy()\n"
                        "    }\n\n"
                        "    override fun onTimeout(startId: Int, fgsType: Int) {\n"
                        "        releaseLocks()\n"
                        "        stopSelf()\n"
                        "    }\n\n"
                        "    private fun ensureChannel() {\n"
                        "        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {\n"
                        "            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return\n"
                        '            val ch = NotificationChannel(CHANNEL_ID, "OpenCELST 后台更新", NotificationManager.IMPORTANCE_LOW).apply {\n'
                        "                setShowBadge(false)\n"
                        "            }\n"
                        "            nm.createNotificationChannel(ch)\n"
                        "        }\n"
                        "    }\n\n"
                        "    private fun acquireLocks() {\n"
                        "        try {\n"
                        "            if (wakeLock == null) {\n"
                        "                val pm = getSystemService(Context.POWER_SERVICE) as? PowerManager\n"
                        '                wakeLock = pm?.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "$packageName:UpdateDownload")?.apply {\n'
                        "                    setReferenceCounted(false)\n"
                        "                }\n"
                        "            }\n"
                        "            wakeLock?.let { wl ->\n"
                        "                if (!wl.isHeld) wl.acquire(WAKELOCK_TIMEOUT_MS)\n"
                        "            }\n"
                        "        } catch (_: Throwable) {}\n"
                        "        try {\n"
                        "            if (wifiLock == null) {\n"
                        "                val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager\n"
                        "                val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {\n"
                        "                    WifiManager.WIFI_MODE_FULL_LOW_LATENCY\n"
                        "                } else {\n"
                        '                    @Suppress("DEPRECATION")\n'
                        "                    WifiManager.WIFI_MODE_FULL_HIGH_PERF\n"
                        "                }\n"
                        '                wifiLock = wm?.createWifiLock(mode, "$packageName:UpdateWifi")?.apply {\n'
                        "                    setReferenceCounted(false)\n"
                        "                }\n"
                        "            }\n"
                        "            wifiLock?.let { wfl ->\n"
                        "                if (!wfl.isHeld) wfl.acquire()\n"
                        "            }\n"
                        "        } catch (_: Throwable) {}\n"
                        "    }\n\n"
                        "    private fun releaseLocks() {\n"
                        "        try {\n"
                        "            wakeLock?.let { wl ->\n"
                        "                if (wl.isHeld) wl.release()\n"
                        "            }\n"
                        "        } catch (_: Throwable) {}\n"
                        "        try {\n"
                        "            wifiLock?.let { wfl ->\n"
                        "                if (wfl.isHeld) wfl.release()\n"
                        "            }\n"
                        "        } catch (_: Throwable) {}\n"
                        "    }\n"
                        "}\n"
                    )
                    fgs_path.write_text(fgs_src, encoding="utf-8")
                    print(f"[Android] UpdateForegroundService -> {fgs_path.relative_to(root)}")
                if ma.resolve() != target.resolve():
                    old_parent = ma.parent
                    ma.unlink()
                    _prune_empty_dirs(old_parent, src_root)
                print(f"[Android] MainActivity -> {target.relative_to(root)} (package {app_id})")

    # 3. Configure edge-to-edge transparent system bars and themed launch backgrounds
    res_dir = android_dir / "app" / "src" / "main" / "res"
    if res_dir.exists():
        def _launch_bg_xml(hex_color: str) -> str:
            return (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<layer-list xmlns:android="http://schemas.android.com/apk/res/android">\n'
                "    <item>\n"
                '        <shape android:shape="rectangle">\n'
                f'            <solid android:color="{hex_color}"/>\n'
                "        </shape>\n"
                "    </item>\n"
                "</layer-list>\n"
            )

        for folder, color in (("drawable", "#F2F2F7"), ("drawable-night", "#000000")):
            bg_dir = res_dir / folder
            bg_dir.mkdir(parents=True, exist_ok=True)
            (bg_dir / "launch_background.xml").write_text(_launch_bg_xml(color), encoding="utf-8")

        def _patch_style_block(xml_text: str, style_name: str, bg_color: str | None = None) -> str:
            pat = re.compile(
                rf'(<style\b[^>]*\bname="{re.escape(style_name)}"[^>]*>)(.*?)(</style>)',
                re.DOTALL,
            )

            def _repl(m: re.Match[str]) -> str:
                open_tag, body, close_tag = m.group(1), m.group(2), m.group(3)
                if bg_color is not None:
                    body = re.sub(
                        r'(<item\s+name="android:windowBackground">)\?android:colorBackground(</item>)',
                        rf"\g<1>{bg_color}\g<2>",
                        body,
                    )
                for item_name in ("android:statusBarColor", "android:navigationBarColor"):
                    item_tag = f'<item name="{item_name}">@android:color/transparent</item>'
                    if f'name="{item_name}"' not in body:
                        body = body.rstrip() + f"\n        {item_tag}\n    "
                return f"{open_tag}{body}{close_tag}"

            return pat.sub(_repl, xml_text)

        for folder, bg_hex in (("values", "#F2F2F7"), ("values-night", "#000000")):
            styles_path = res_dir / folder / "styles.xml"
            if styles_path.exists():
                stxt = styles_path.read_text(encoding="utf-8")
                stxt = _patch_style_block(stxt, "LaunchTheme")
                stxt = _patch_style_block(stxt, "NormalTheme", bg_color=bg_hex)
                styles_path.write_text(stxt, encoding="utf-8")
        xml_dir = res_dir / "xml"
        xml_dir.mkdir(parents=True, exist_ok=True)
        (xml_dir / "opencelst_update_paths.xml").write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            "<paths>\n"
            '    <cache-path name="opencelst_updates" path="updates/" />\n'
            "</paths>\n",
            encoding="utf-8",
        )
        print("[Android] Launch backgrounds, transparent system bar styles & update FileProvider paths updated")

    # 4. Patch AndroidManifest.xml (permissions, FileProvider, ShizukuProvider, queries, label, stale package attribute)
    manifest = android_dir / "app" / "src" / "main" / "AndroidManifest.xml"
    if manifest.exists():
        mtxt = manifest.read_text(encoding="utf-8")
        mtxt = re.sub(
            r'package="(?:org|cv)\.opencelst\.opencelst"',
            f'package="{app_id}"',
            mtxt,
        )
        mtxt = re.sub(
            r'android:label="opencelst"',
            'android:label="OpenCELST"',
            mtxt,
        )
        perms_to_add = []
        for perm in (
            "android.permission.INTERNET",
            "android.permission.ACCESS_WIFI_STATE",
            "android.permission.RECORD_AUDIO",
            "android.permission.MODIFY_AUDIO_SETTINGS",
            "android.permission.CAMERA",
            "android.permission.POST_NOTIFICATIONS",
            "android.permission.REQUEST_INSTALL_PACKAGES",
            "android.permission.FOREGROUND_SERVICE",
            "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
            "android.permission.WAKE_LOCK",
        ):
            if perm not in mtxt:
                perms_to_add.append(f'    <uses-permission android:name="{perm}"/>\n')
        if "android.permission.WRITE_EXTERNAL_STORAGE" not in mtxt:
            perms_to_add.append(
                '    <uses-permission android:name="android.permission.WRITE_EXTERNAL_STORAGE" android:maxSdkVersion="28"/>\n'
            )
        if perms_to_add:
            mtxt = mtxt.replace("<application", "".join(perms_to_add) + "    <application", 1)
        if "moe.shizuku.privileged.api" not in mtxt:
            shizuku_query = '        <package android:name="moe.shizuku.privileged.api"/>\n'
            if "<queries>" in mtxt:
                mtxt = mtxt.replace("<queries>", "<queries>\n" + shizuku_query, 1)
            else:
                queries_block = (
                    "    <queries>\n"
                    f"{shizuku_query}"
                    "    </queries>\n"
                )
                mtxt = mtxt.replace("<application", queries_block + "    <application", 1)
        providers_to_add = []
        if "update_fileprovider" not in mtxt:
            providers_to_add.append(
                "        <provider\n"
                '            android:name="androidx.core.content.FileProvider"\n'
                '            android:authorities="${applicationId}.update_fileprovider"\n'
                '            android:exported="false"\n'
                '            android:grantUriPermissions="true">\n'
                "            <meta-data\n"
                '                android:name="android.support.FILE_PROVIDER_PATHS"\n'
                '                android:resource="@xml/opencelst_update_paths" />\n'
                "        </provider>\n"
            )
        if "rikka.shizuku.ShizukuProvider" not in mtxt:
            providers_to_add.append(
                "        <provider\n"
                '            android:name="rikka.shizuku.ShizukuProvider"\n'
                '            android:authorities="${applicationId}.shizuku"\n'
                '            android:enabled="true"\n'
                '            android:exported="true"\n'
                '            android:multiprocess="false"\n'
                '            android:permission="android.permission.INTERACT_ACROSS_USERS_FULL" />\n'
            )
        if (
            (android_dir / "app" / "src" / "main" / "kotlin" / pkg_rel / "UpdateCleanupReceiver.kt").is_file()
            and "UpdateCleanupReceiver" not in mtxt
        ):
            providers_to_add.append(
                "        <receiver\n"
                '            android:name=".UpdateCleanupReceiver"\n'
                '            android:exported="false">\n'
                "            <intent-filter>\n"
                '                <action android:name="android.intent.action.MY_PACKAGE_REPLACED" />\n'
                "            </intent-filter>\n"
                "        </receiver>\n"
            )
        if (
            (android_dir / "app" / "src" / "main" / "kotlin" / pkg_rel / "UpdateForegroundService.kt").is_file()
            and "UpdateForegroundService" not in mtxt
        ):
            providers_to_add.append(
                "        <service\n"
                '            android:name=".UpdateForegroundService"\n'
                '            android:exported="false"\n'
                '            android:foregroundServiceType="dataSync" />\n'
            )
        if providers_to_add and "</application>" in mtxt:
            mtxt = mtxt.replace(
                "</application>",
                "".join(providers_to_add) + "    </application>",
                1,
            )
        manifest.write_text(mtxt, encoding="utf-8")
        print("[Android] AndroidManifest.xml updated (permissions + FileProvider + ShizukuProvider + label)")


def _configure_ios(root: Path, app_id: str) -> None:
    ios_dir = root / "ios"
    if not ios_dir.exists():
        return

    # 1. Patch ios/Runner.xcodeproj/project.pbxproj
    pbxproj = ios_dir / "Runner.xcodeproj" / "project.pbxproj"
    if not pbxproj.exists():
        raise FileNotFoundError("未找到 ios/Runner.xcodeproj/project.pbxproj")

    txt = pbxproj.read_text(encoding="utf-8")

    def _repl_bundle_id(m: re.Match[str]) -> str:
        prefix = m.group(1)
        val = m.group(2).strip().strip('"')
        suffix = m.group(3)
        if val.endswith(".RunnerTests"):
            return f"{prefix}{app_id}.RunnerTests{suffix}"
        return f"{prefix}{app_id}{suffix}"

    new_txt, count = re.subn(
        r'(PRODUCT_BUNDLE_IDENTIFIER\s*=\s*)([^;]+)(;)',
        _repl_bundle_id,
        txt,
    )
    if count == 0:
        raise RuntimeError(f"{pbxproj} 未找到 PRODUCT_BUNDLE_IDENTIFIER")
    if f"PRODUCT_BUNDLE_IDENTIFIER = {app_id};" not in new_txt:
        raise RuntimeError(f"{pbxproj} 写入校验失败: 未找到 {app_id}")

    # Bump IPHONEOS_DEPLOYMENT_TARGET < 13.0 -> 13.0 (required by media_kit/record/audioplayers)
    def _bump_ios_target(m: re.Match[str]) -> str:
        prefix, ver, suffix = m.group(1), m.group(2), m.group(3)
        try:
            major = int(ver.split(".")[0])
        except ValueError:
            return m.group(0)
        return f"{prefix}13.0{suffix}" if major < 13 else m.group(0)

    new_txt, bumped = re.subn(
        r"(IPHONEOS_DEPLOYMENT_TARGET\s*=\s*)(\d+(?:\.\d+)?)(;)",
        _bump_ios_target,
        new_txt,
    )
    pbxproj.write_text(new_txt, encoding="utf-8")

    confirmed = sorted(
        {l.strip() for l in new_txt.splitlines() if "PRODUCT_BUNDLE_IDENTIFIER" in l}
    )
    print(f"[iOS] {pbxproj.relative_to(root)} ({count} bundle IDs, {bumped} deployment targets checked):")
    for line in confirmed:
        print(f"  {line}")

    # 2. Patch ios/Runner/Info.plist
    plist = ios_dir / "Runner" / "Info.plist"
    if plist.exists():
        ptxt = plist.read_text(encoding="utf-8")
        ptxt = re.sub(
            r'(<key>CFBundleDisplayName</key>\s*<string>)(?:[Oo]pencelst)(</string>)',
            r'\1OpenCELST\2',
            ptxt,
        )
        if "<key>NSMicrophoneUsageDescription</key>" not in ptxt:
            mic_entry = (
                "\t<key>NSMicrophoneUsageDescription</key>\n"
                f"\t<string>{MIC_USAGE_ZH}</string>\n"
            )
            last_dict = ptxt.rfind("</dict>")
            if last_dict != -1:
                ptxt = ptxt[:last_dict] + mic_entry + ptxt[last_dict:]
        for bool_key in ("UIFileSharingEnabled", "LSSupportsOpeningDocumentsInPlace"):
            if f"<key>{bool_key}</key>" not in ptxt:
                entry = f"\t<key>{bool_key}</key>\n\t<true/>\n"
                last_dict = ptxt.rfind("</dict>")
                if last_dict != -1:
                    ptxt = ptxt[:last_dict] + entry + ptxt[last_dict:]
        for pkey, pdesc in (
            ("NSCameraUsageDescription", "用于拍摄题目照片并发送给学习助手 Aure 进行解答。"),
            ("NSPhotoLibraryUsageDescription", "用于从相册选择照片发送给学习助手 Aure 进行解答。"),
        ):
            if f"<key>{pkey}</key>" not in ptxt:
                entry = f"\t<key>{pkey}</key>\n\t<string>{pdesc}</string>\n"
                last_dict = ptxt.rfind("</dict>")
                if last_dict != -1:
                    ptxt = ptxt[:last_dict] + entry + ptxt[last_dict:]
        plist.write_text(ptxt, encoding="utf-8")
        print(f"[iOS] {plist.relative_to(root)} updated (display name + mic permission + file sharing)")

    # 3. Bump ios/Flutter/AppFrameworkInfo.plist MinimumOSVersion if < 13.0
    fw_plist = ios_dir / "Flutter" / "AppFrameworkInfo.plist"
    if fw_plist.exists():
        ftxt = fw_plist.read_text(encoding="utf-8")
        ftxt_new = re.sub(
            r"(<key>MinimumOSVersion</key>\s*<string>)(?:[0-9]|1[0-2])(?:\.[0-9]+)*(</string>)",
            r"\g<1>13.0\g<2>",
            ftxt,
        )
        if ftxt_new != ftxt:
            fw_plist.write_text(ftxt_new, encoding="utf-8")
            print(f"[iOS] {fw_plist.relative_to(root)} bumped MinimumOSVersion -> 13.0")

    # 4. Patch ios/Podfile if present to enforce iOS 13.0 across all pods
    podfile = ios_dir / "Podfile"
    if podfile.exists():
        podtxt = podfile.read_text(encoding="utf-8")
        if re.search(r"^\s*#\s*platform\s+:ios\s*,", podtxt, flags=re.MULTILINE):
            podtxt = re.sub(
                r"^\s*#\s*platform\s+:ios\s*,\s*['\"][^'\"]+['\"]",
                "platform :ios, '13.0'",
                podtxt,
                count=1,
                flags=re.MULTILINE,
            )
        elif re.search(r"^\s*platform\s+:ios\s*,", podtxt, flags=re.MULTILINE):
            podtxt = re.sub(
                r"^(\s*platform\s+:ios\s*,\s*)['\"](?:[0-9]|1[0-2])(?:\.[0-9]+)*['\"]",
                r"\1'13.0'",
                podtxt,
                count=1,
                flags=re.MULTILINE,
            )
        else:
            podtxt = "platform :ios, '13.0'\n" + podtxt

        if "IPHONEOS_DEPLOYMENT_TARGET" not in podtxt and "flutter_additional_ios_build_settings(target)" in podtxt:
            podtxt = podtxt.replace(
                "flutter_additional_ios_build_settings(target)",
                "flutter_additional_ios_build_settings(target)\n"
                "    target.build_configurations.each do |config|\n"
                "      config.build_settings['IPHONEOS_DEPLOYMENT_TARGET'] = '13.0'\n"
                "    end",
                1,
            )
        podfile.write_text(podtxt, encoding="utf-8")
        print(f"[iOS] {podfile.relative_to(root)} updated (platform :ios, '13.0')")

    # 5. Patch ios/Runner/AppDelegate.swift with local notifications MethodChannel
    app_delegate = ios_dir / "Runner" / "AppDelegate.swift"
    if app_delegate.exists():
        ad_txt = app_delegate.read_text(encoding="utf-8")
        if (
            "cv.opencelst.app/notifications" not in ad_txt
            or "showProgress" not in ad_txt
            or "cv.opencelst.app/wakelock" not in ad_txt
            or "screenKeepAwakeEnabled" not in ad_txt
        ):
            swift_src = (
                "import Flutter\n"
                "import UIKit\n"
                "import UserNotifications\n\n"
                "@main\n"
                "@objc class AppDelegate: FlutterAppDelegate {\n"
                "  private var notifyChannel: FlutterMethodChannel?\n"
                "  private var wakelockChannel: FlutterMethodChannel?\n"
                "  private var pendingNotifyPayload: String?\n"
                "  private var screenKeepAwakeEnabled = false\n\n"
                "  override func application(\n"
                "    _ application: UIApplication,\n"
                "    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?\n"
                "  ) -> Bool {\n"
                "    GeneratedPluginRegistrant.register(with: self)\n"
                "    UNUserNotificationCenter.current().delegate = self\n"
                "    if let controller = window?.rootViewController as? FlutterViewController {\n"
                '      let channel = FlutterMethodChannel(name: "cv.opencelst.app/notifications", binaryMessenger: controller.binaryMessenger)\n'
                "      self.notifyChannel = channel\n"
                "      channel.setMethodCallHandler { [weak self] call, result in\n"
                "        switch call.method {\n"
                '        case "requestPermission":\n'
                "          UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { granted, _ in\n"
                "            result(granted)\n"
                "          }\n"
                '        case "getInitialPayload":\n'
                "          let p = self?.pendingNotifyPayload\n"
                "          self?.pendingNotifyPayload = nil\n"
                "          result(p)\n"
                '        case "show":\n'
                "          let args = call.arguments as? [String: Any]\n"
                '          let title = (args?["title"] as? String) ?? "OpenCELST"\n'
                '          let body = (args?["body"] as? String) ?? ""\n'
                '          let payload = (args?["payload"] as? String) ?? ""\n'
                '          let tag = (args?["tag"] as? String) ?? ""\n'
                "          let content = UNMutableNotificationContent()\n"
                "          content.title = title\n"
                "          content.body = body\n"
                "          content.sound = .default\n"
                '          if !payload.isEmpty { content.userInfo = ["payload": payload] }\n'
                "          let identifier = tag.isEmpty ? UUID().uuidString : tag\n"
                "          let req = UNNotificationRequest(identifier: identifier, content: content, trigger: nil)\n"
                "          UNUserNotificationCenter.current().add(req) { err in\n"
                "            result(err == nil)\n"
                "          }\n"
                '        case "showProgress":\n'
                "          let args = call.arguments as? [String: Any]\n"
                '          let showPopup = (args?["showPopup"] as? Bool) ?? false\n'
                "          guard showPopup else {\n"
                "            result(true)\n"
                "            return\n"
                "          }\n"
                '          let title = (args?["title"] as? String) ?? "OpenCELST"\n'
                '          let body = (args?["body"] as? String) ?? ""\n'
                '          let payload = (args?["payload"] as? String) ?? "app_update_progress"\n'
                '          let tag = (args?["tag"] as? String) ?? "app_update"\n'
                "          let content = UNMutableNotificationContent()\n"
                "          content.title = title\n"
                "          content.body = body\n"
                '          content.userInfo = ["payload": payload]\n'
                "          let req = UNNotificationRequest(identifier: tag, content: content, trigger: nil)\n"
                "          UNUserNotificationCenter.current().add(req) { err in\n"
                "            result(err == nil)\n"
                "          }\n"
                '        case "cancel":\n'
                "          let args = call.arguments as? [String: Any]\n"
                '          let tag = (args?["tag"] as? String) ?? ""\n'
                "          if !tag.isEmpty {\n"
                "            UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: [tag])\n"
                "            UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [tag])\n"
                "          }\n"
                "          result(true)\n"
                "        default:\n"
                "          result(FlutterMethodNotImplemented)\n"
                "        }\n"
                "      }\n"
                '      let wlChannel = FlutterMethodChannel(name: "cv.opencelst.app/wakelock", binaryMessenger: controller.binaryMessenger)\n'
                "      self.wakelockChannel = wlChannel\n"
                "      wlChannel.setMethodCallHandler { [weak self] call, result in\n"
                "        switch call.method {\n"
                '        case "setScreenKeepAwake":\n'
                '          let enabled = ((call.arguments as? [String: Any])?["enabled"] as? Bool) ?? false\n'
                "          self?.screenKeepAwakeEnabled = enabled\n"
                "          DispatchQueue.main.async {\n"
                "            UIApplication.shared.isIdleTimerDisabled = enabled\n"
                "          }\n"
                "          result(true)\n"
                "        default:\n"
                "          result(FlutterMethodNotImplemented)\n"
                "        }\n"
                "      }\n"
                "    }\n"
                "    return super.application(application, didFinishLaunchingWithOptions: launchOptions)\n"
                "  }\n\n"
                "  override func applicationDidBecomeActive(_ application: UIApplication) {\n"
                "    super.applicationDidBecomeActive(application)\n"
                "    if screenKeepAwakeEnabled {\n"
                "      UIApplication.shared.isIdleTimerDisabled = true\n"
                "    }\n"
                "  }\n\n"
                "  override func userNotificationCenter(\n"
                "    _ center: UNUserNotificationCenter,\n"
                "    willPresent notification: UNNotification,\n"
                "    withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void\n"
                "  ) {\n"
                "    if #available(iOS 14.0, *) {\n"
                "      completionHandler([.banner, .sound])\n"
                "    } else {\n"
                "      completionHandler([.alert, .sound])\n"
                "    }\n"
                "  }\n\n"
                "  override func userNotificationCenter(\n"
                "    _ center: UNUserNotificationCenter,\n"
                "    didReceive response: UNNotificationResponse,\n"
                "    withCompletionHandler completionHandler: @escaping () -> Void\n"
                "  ) {\n"
                '    if let payload = response.notification.request.content.userInfo["payload"] as? String, !payload.isEmpty {\n'
                "      if let ch = notifyChannel {\n"
                '        ch.invokeMethod("onNotificationTap", arguments: payload)\n'
                "      } else {\n"
                "        pendingNotifyPayload = payload\n"
                "      }\n"
                "    }\n"
                "    completionHandler()\n"
                "  }\n"
                "}\n"
            )
            app_delegate.write_text(swift_src, encoding="utf-8")
            print(f"[iOS] {app_delegate.relative_to(root)} updated (notifications channel)")


def _parse_version_tuple(ver: str) -> tuple[int, int] | None:
    parts = ver.strip().split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
        return (major, minor)
    except (ValueError, IndexError):
        return None


def _configure_macos(root: Path, app_id: str) -> None:
    macos_dir = root / "macos"
    if not macos_dir.exists():
        return

    # 1. Patch macos/Runner/Configs/AppInfo.xcconfig
    appinfo = macos_dir / "Runner" / "Configs" / "AppInfo.xcconfig"
    if appinfo.exists():
        txt = appinfo.read_text(encoding="utf-8")
        new_txt, name_count = re.subn(
            r'^([ \t]*PRODUCT_NAME\s*=\s*).*$',
            r'\1OpenCELST',
            txt,
            flags=re.MULTILINE,
        )
        new_txt, id_count = re.subn(
            r'^([ \t]*PRODUCT_BUNDLE_IDENTIFIER\s*=\s*).*$',
            rf'\1{app_id}',
            new_txt,
            flags=re.MULTILINE,
        )
        if name_count == 0:
            new_txt = new_txt.rstrip() + "\nPRODUCT_NAME = OpenCELST\n"
        if id_count == 0:
            new_txt = new_txt.rstrip() + f"\nPRODUCT_BUNDLE_IDENTIFIER = {app_id}\n"
        appinfo.write_text(new_txt, encoding="utf-8")

        if "PRODUCT_NAME = OpenCELST" not in new_txt or f"PRODUCT_BUNDLE_IDENTIFIER = {app_id}" not in new_txt:
            raise RuntimeError(f"{appinfo} 写入校验失败: PRODUCT_NAME / PRODUCT_BUNDLE_IDENTIFIER")
        print(f"[MacOS] {appinfo.relative_to(root)} updated (OpenCELST, {app_id})")

    # 2. Patch macos/Runner.xcodeproj/project.pbxproj
    pbxproj = macos_dir / "Runner.xcodeproj" / "project.pbxproj"
    if pbxproj.exists():
        txt = pbxproj.read_text(encoding="utf-8")

        def _repl_mac_bundle_id(m: re.Match[str]) -> str:
            prefix, raw_val, suffix = m.group(1), m.group(2), m.group(3)
            val = raw_val.strip().strip('"')
            if "$(" in val:
                return m.group(0)
            if val.endswith(".RunnerTests"):
                return f"{prefix}{app_id}.RunnerTests{suffix}"
            return f"{prefix}{app_id}{suffix}"

        new_txt, bid_count = re.subn(
            r'(PRODUCT_BUNDLE_IDENTIFIER\s*=\s*)([^;]+)(;)',
            _repl_mac_bundle_id,
            txt,
        )

        def _bump_mac_target(m: re.Match[str]) -> str:
            prefix, ver, suffix = m.group(1), m.group(2), m.group(3)
            vt = _parse_version_tuple(ver)
            if vt is None:
                return m.group(0)
            return f"{prefix}11.0{suffix}" if vt < (11, 0) else m.group(0)

        new_txt, tgt_count = re.subn(
            r'(MACOSX_DEPLOYMENT_TARGET\s*=\s*)(\d+(?:\.\d+)?)(;)',
            _bump_mac_target,
            new_txt,
        )
        pbxproj.write_text(new_txt, encoding="utf-8")
        print(f"[MacOS] {pbxproj.relative_to(root)} ({bid_count} bundle IDs, {tgt_count} deployment targets checked)")

    # 3. Patch macos/Runner/Info.plist (preserve $(PRODUCT_BUNDLE_IDENTIFIER) & $(PRODUCT_NAME))
    plist_path = macos_dir / "Runner" / "Info.plist"
    if plist_path.exists():
        with plist_path.open("rb") as f:
            info = plistlib.load(f)
        if not str(info.get("NSMicrophoneUsageDescription", "")).strip():
            info["NSMicrophoneUsageDescription"] = MIC_USAGE_ZH
        info["CFBundleDisplayName"] = "OpenCELST"
        with plist_path.open("wb") as f:
            plistlib.dump(info, f, sort_keys=False)
        print(f"[MacOS] {plist_path.relative_to(root)} updated (display name + mic permission)")

    # 4. Patch MacOS entitlements (sandbox + network client + audio input + user-selected read-only)
    required_entitlements = {
        "com.apple.security.app-sandbox": True,
        "com.apple.security.network.client": True,
        "com.apple.security.device.audio-input": True,
        "com.apple.security.files.user-selected.read-only": True,
        "com.apple.security.files.user-selected.read-write": True,
        "com.apple.security.files.downloads.read-write": True,
    }
    for ent_name in ("DebugProfile.entitlements", "Release.entitlements"):
        ent_path = macos_dir / "Runner" / ent_name
        if not ent_path.exists():
            continue
        with ent_path.open("rb") as f:
            ent = plistlib.load(f)
        if not isinstance(ent, dict):
            ent = {}
        ent.update(required_entitlements)
        with ent_path.open("wb") as f:
            plistlib.dump(ent, f, sort_keys=False)
        print(f"[MacOS] {ent_path.relative_to(root)} updated (sandbox/network/audio-input/file-picker)")

    # 5. Patch macos/Podfile to enforce MacOS 11.0 across all pods
    podfile = macos_dir / "Podfile"
    if podfile.exists():
        podtxt = podfile.read_text(encoding="utf-8")
        commented_re = r"^\s*#\s*platform\s+:(osx|macos)\s*,\s*['\"][^'\"]+['\"]"
        active_re = r"^(\s*platform\s+:(osx|macos)\s*,\s*)['\"]([^'\"]+)['\"]"
        if re.search(commented_re, podtxt, flags=re.MULTILINE):
            podtxt = re.sub(
                commented_re,
                "platform :osx, '11.0'",
                podtxt,
                count=1,
                flags=re.MULTILINE,
            )
        elif re.search(active_re, podtxt, flags=re.MULTILINE):
            def _bump_pod_platform(m: re.Match[str]) -> str:
                vt = _parse_version_tuple(m.group(3))
                if vt is not None and vt < (11, 0):
                    return "platform :osx, '11.0'"
                return m.group(0)

            podtxt = re.sub(
                active_re,
                _bump_pod_platform,
                podtxt,
                count=1,
                flags=re.MULTILINE,
            )
        else:
            podtxt = "platform :osx, '11.0'\n" + podtxt

        if (
            "MACOSX_DEPLOYMENT_TARGET" not in podtxt
            and "flutter_additional_macos_build_settings(target)" in podtxt
        ):
            podtxt = podtxt.replace(
                "flutter_additional_macos_build_settings(target)",
                "flutter_additional_macos_build_settings(target)\n"
                "    target.build_configurations.each do |config|\n"
                "      config.build_settings['MACOSX_DEPLOYMENT_TARGET'] = '11.0'\n"
                "    end",
                1,
            )
        podfile.write_text(podtxt, encoding="utf-8")
        print(f"[MacOS] {podfile.relative_to(root)} updated (platform :osx, '11.0')")

    # 6. Patch macos/Runner/MainFlutterWindow.swift (desktop default & minimum size + title + notifications)
    win_swift = macos_dir / "Runner" / "MainFlutterWindow.swift"
    if win_swift.exists():
        stxt = win_swift.read_text(encoding="utf-8")
        if "cv.opencelst.app/notifications" not in stxt and "RegisterGeneratedPlugins" in stxt:
            swift_mac = (
                "import Cocoa\n"
                "import FlutterMacOS\n"
                "import UserNotifications\n\n"
                "private final class _OpenCelstNotificationDelegate: NSObject, UNUserNotificationCenterDelegate {\n"
                "  weak var window: NSWindow?\n"
                "  var channel: FlutterMethodChannel?\n"
                "  var pendingPayload: String?\n\n"
                "  func userNotificationCenter(\n"
                "    _ center: UNUserNotificationCenter,\n"
                "    willPresent notification: UNNotification,\n"
                "    withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void\n"
                "  ) {\n"
                "    if #available(macOS 11.0, *) {\n"
                "      completionHandler([.banner, .sound])\n"
                "    } else {\n"
                "      completionHandler([.alert, .sound])\n"
                "    }\n"
                "  }\n\n"
                "  func userNotificationCenter(\n"
                "    _ center: UNUserNotificationCenter,\n"
                "    didReceive response: UNNotificationResponse,\n"
                "    withCompletionHandler completionHandler: @escaping () -> Void\n"
                "  ) {\n"
                '    let payload = (response.notification.request.content.userInfo["payload"] as? String) ?? ""\n'
                "    DispatchQueue.main.async { [weak self] in\n"
                "      NSApp.activate(ignoringOtherApps: true)\n"
                "      self?.window?.deminiaturize(nil)\n"
                "      self?.window?.makeKeyAndOrderFront(nil)\n"
                "      if !payload.isEmpty {\n"
                "        if let ch = self?.channel {\n"
                '          ch.invokeMethod("onNotificationTap", arguments: payload)\n'
                "        } else {\n"
                "          self?.pendingPayload = payload\n"
                "        }\n"
                "      }\n"
                "    }\n"
                "    completionHandler()\n"
                "  }\n"
                "}\n\n"
                "class MainFlutterWindow: NSWindow {\n"
                "  private let notifyDelegate = _OpenCelstNotificationDelegate()\n"
                "  private var notifyChannel: FlutterMethodChannel?\n"
                "  private var updaterChannel: FlutterMethodChannel?\n"
                "  private var wakelockChannel: FlutterMethodChannel?\n"
                "  private var updateActivity: NSObjectProtocol?\n"
                "  private var screenWakeActivity: NSObjectProtocol?\n\n"
                "  override func awakeFromNib() {\n"
                "    let flutterViewController = FlutterViewController()\n"
                "    let windowFrame = self.frame\n"
                "    self.contentViewController = flutterViewController\n"
                "    self.setFrame(windowFrame, display: true)\n"
                "    self.setContentSize(NSSize(width: 1200, height: 780))\n"
                "    self.minSize = NSSize(width: 900, height: 640)\n"
                '    self.title = "OpenCELST"\n'
                "    self.center()\n\n"
                "    RegisterGeneratedPlugins(registry: flutterViewController)\n\n"
                "    notifyDelegate.window = self\n"
                "    UNUserNotificationCenter.current().delegate = notifyDelegate\n\n"
                '    let nch = FlutterMethodChannel(name: "cv.opencelst.app/notifications", binaryMessenger: flutterViewController.engine.binaryMessenger)\n'
                "    self.notifyChannel = nch\n"
                "    self.notifyDelegate.channel = nch\n"
                "    nch.setMethodCallHandler { [weak self] call, result in\n"
                "      switch call.method {\n"
                '      case "requestPermission":\n'
                "        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { granted, _ in\n"
                "          result(granted)\n"
                "        }\n"
                '      case "getInitialPayload":\n'
                "        let p = self?.notifyDelegate.pendingPayload\n"
                "        self?.notifyDelegate.pendingPayload = nil\n"
                "        result(p)\n"
                '      case "show":\n'
                "        let args = call.arguments as? [String: Any]\n"
                '        let title = (args?["title"] as? String) ?? "OpenCELST"\n'
                '        let body = (args?["body"] as? String) ?? ""\n'
                '        let payload = (args?["payload"] as? String) ?? ""\n'
                '        let tag = (args?["tag"] as? String) ?? ""\n'
                "        let content = UNMutableNotificationContent()\n"
                "        content.title = title\n"
                "        content.body = body\n"
                "        content.sound = .default\n"
                '        if !payload.isEmpty { content.userInfo = ["payload": payload] }\n'
                "        let identifier = tag.isEmpty ? UUID().uuidString : tag\n"
                "        let req = UNNotificationRequest(identifier: identifier, content: content, trigger: nil)\n"
                "        UNUserNotificationCenter.current().add(req) { err in\n"
                "          result(err == nil)\n"
                "        }\n"
                '      case "showProgress":\n'
                "        let args = call.arguments as? [String: Any]\n"
                '        let showPopup = (args?["showPopup"] as? Bool) ?? false\n'
                "        guard showPopup else {\n"
                "          result(true)\n"
                "          return\n"
                "        }\n"
                '        let title = (args?["title"] as? String) ?? "OpenCELST"\n'
                '        let body = (args?["body"] as? String) ?? ""\n'
                '        let payload = (args?["payload"] as? String) ?? "app_update_progress"\n'
                '        let tag = (args?["tag"] as? String) ?? "app_update"\n'
                "        let content = UNMutableNotificationContent()\n"
                "        content.title = title\n"
                "        content.body = body\n"
                '        content.userInfo = ["payload": payload]\n'
                "        let req = UNNotificationRequest(identifier: tag, content: content, trigger: nil)\n"
                "        UNUserNotificationCenter.current().add(req) { err in\n"
                "          result(err == nil)\n"
                "        }\n"
                '      case "cancel":\n'
                "        let args = call.arguments as? [String: Any]\n"
                '        let tag = (args?["tag"] as? String) ?? ""\n'
                "        if !tag.isEmpty {\n"
                "          UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: [tag])\n"
                "          UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [tag])\n"
                "        }\n"
                "        result(true)\n"
                "      default:\n"
                "        result(FlutterMethodNotImplemented)\n"
                "      }\n"
                "    }\n\n"
                '    let uch = FlutterMethodChannel(name: "cv.opencelst.app/updater", binaryMessenger: flutterViewController.engine.binaryMessenger)\n'
                "    self.updaterChannel = uch\n"
                "    uch.setMethodCallHandler { [weak self] call, result in\n"
                "      switch call.method {\n"
                '      case "startBackgroundUpdateService":\n'
                "        if self?.updateActivity == nil {\n"
                '          self?.updateActivity = ProcessInfo.processInfo.beginActivity(options: .idleSystemSleepDisabled, reason: "OpenCELST update download")\n'
                "        }\n"
                "        result(true)\n"
                '      case "updateBackgroundUpdateService":\n'
                "        result(true)\n"
                '      case "stopBackgroundUpdateService":\n'
                "        if let act = self?.updateActivity {\n"
                "          ProcessInfo.processInfo.endActivity(act)\n"
                "          self?.updateActivity = nil\n"
                "        }\n"
                "        result(true)\n"
                '      case "setKeepAwake":\n'
                "        let enabled = (call.arguments as? Bool) ?? false\n"
                "        if enabled {\n"
                "          if self?.updateActivity == nil {\n"
                '            self?.updateActivity = ProcessInfo.processInfo.beginActivity(options: .idleSystemSleepDisabled, reason: "OpenCELST update download")\n'
                "          }\n"
                "        } else if let act = self?.updateActivity {\n"
                "          ProcessInfo.processInfo.endActivity(act)\n"
                "          self?.updateActivity = nil\n"
                "        }\n"
                "        result(true)\n"
                "      default:\n"
                "        result(FlutterMethodNotImplemented)\n"
                "      }\n"
                "    }\n\n"
                '    let wlch = FlutterMethodChannel(name: "cv.opencelst.app/wakelock", binaryMessenger: flutterViewController.engine.binaryMessenger)\n'
                "    self.wakelockChannel = wlch\n"
                "    wlch.setMethodCallHandler { [weak self] call, result in\n"
                "      switch call.method {\n"
                '      case "setScreenKeepAwake":\n'
                '        let enabled = ((call.arguments as? [String: Any])?["enabled"] as? Bool) ?? false\n'
                "        if enabled {\n"
                "          if self?.screenWakeActivity == nil {\n"
                '            self?.screenWakeActivity = ProcessInfo.processInfo.beginActivity(options: [.idleDisplaySleepDisabled, .idleSystemSleepDisabled], reason: "OpenCELST exam active")\n'
                "          }\n"
                "        } else if let act = self?.screenWakeActivity {\n"
                "          ProcessInfo.processInfo.endActivity(act)\n"
                "          self?.screenWakeActivity = nil\n"
                "        }\n"
                "        result(true)\n"
                "      default:\n"
                "        result(FlutterMethodNotImplemented)\n"
                "      }\n"
                "    }\n\n"
                "    super.awakeFromNib()\n"
                "  }\n"
                "}\n"
            )
            win_swift.write_text(swift_mac, encoding="utf-8")
            print(f"[MacOS] {win_swift.relative_to(root)} updated (1200x780, min 900x640, centered, notifications)")
        elif "self.minSize" not in stxt:
            marker = "self.setFrame(windowFrame, display: true)"
            if marker in stxt:
                snippet = (
                    f"{marker}\n"
                    "    self.setContentSize(NSSize(width: 1200, height: 780))\n"
                    "    self.minSize = NSSize(width: 900, height: 640)\n"
                    '    self.title = "OpenCELST"\n'
                    "    self.center()"
                )
                stxt = stxt.replace(marker, snippet, 1)
                win_swift.write_text(stxt, encoding="utf-8")
                print(f"[MacOS] {win_swift.relative_to(root)} updated (1200x780, min 900x640, centered)")

    # 6b. Patch macos/Runner/AppDelegate.swift (single-instance guard + Dock reopen)
    app_delegate = macos_dir / "Runner" / "AppDelegate.swift"
    if app_delegate.exists():
        ad_txt = app_delegate.read_text(encoding="utf-8")
        if "OpenCELST_SingleInstance" not in ad_txt:
            single_instance_methods = (
                "\n  // OpenCELST_SingleInstance\n"
                "  override func applicationWillFinishLaunching(_ notification: Notification) {\n"
                "    super.applicationWillFinishLaunching(notification)\n"
                "    if let bundleId = Bundle.main.bundleIdentifier {\n"
                "      let myPid = ProcessInfo.processInfo.processIdentifier\n"
                "      let others = NSRunningApplication.runningApplications(withBundleIdentifier: bundleId)\n"
                "        .filter { $0.processIdentifier != myPid }\n"
                "      if let existing = others.first {\n"
                "        existing.activate(options: [.activateIgnoringOtherApps, .activateAllWindows])\n"
                "        NSApp.terminate(nil)\n"
                "        return\n"
                "      }\n"
                "    }\n"
                "  }\n\n"
                "  override func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {\n"
                "    if !flag {\n"
                "      if let win = mainFlutterWindow ?? sender.windows.first {\n"
                "        win.deminiaturize(nil)\n"
                "        win.makeKeyAndOrderFront(nil)\n"
                "      }\n"
                "      sender.activate(ignoringOtherApps: true)\n"
                "    }\n"
                "    return true\n"
                "  }\n"
            )
            anchor_close = "  override func applicationShouldTerminateAfterLastWindowClosed"
            if anchor_close in ad_txt:
                ad_txt = ad_txt.replace(anchor_close, single_instance_methods + "\n" + anchor_close, 1)
            else:
                last_brace = ad_txt.rfind("}")
                if last_brace != -1:
                    ad_txt = ad_txt[:last_brace] + single_instance_methods + "}\n"
            app_delegate.write_text(ad_txt, encoding="utf-8")
            print(f"[MacOS] {app_delegate.relative_to(root)} updated (single-instance + Dock reopen)")

    # 7. Patch macos/Runner/Base.lproj/MainMenu.xib menu titles
    main_menu = macos_dir / "Runner" / "Base.lproj" / "MainMenu.xib"
    if main_menu.exists():
        xtxt = main_menu.read_text(encoding="utf-8")
        new_xtxt = xtxt
        for old, new in (
            ("About opencelst", "About OpenCELST"),
            ("Hide opencelst", "Hide OpenCELST"),
            ("Quit opencelst", "Quit OpenCELST"),
            ('title="opencelst"', 'title="OpenCELST"'),
        ):
            new_xtxt = new_xtxt.replace(old, new)
        if new_xtxt != xtxt:
            main_menu.write_text(new_xtxt, encoding="utf-8")
            print(f"[MacOS] {main_menu.relative_to(root)} updated (menu titles -> OpenCELST)")


def _configure_windows(root: Path, app_id: str) -> None:
    _ = app_id
    win_dir = root / "windows"
    if not win_dir.exists():
        return
    runner_dir = win_dir / "runner"
    if not runner_dir.exists():
        return

    # 1. Window title + single-instance named mutex in main.cpp
    main_cpp = runner_dir / "main.cpp"
    if main_cpp.exists():
        mtxt = main_cpp.read_text(encoding="utf-8")
        new_mtxt = mtxt.replace('L"opencelst"', 'L"OpenCELST"')
        if "OpenCELST_SingleInstance_Mutex" not in new_mtxt:
            mutex_guard = (
                '  HANDLE oc_mutex = ::CreateMutexW(nullptr, TRUE, L"Local\\\\OpenCELST_SingleInstance_Mutex");\n'
                '  if (oc_mutex != nullptr && ::GetLastError() == ERROR_ALREADY_EXISTS) {\n'
                '    HWND existing = ::FindWindowW(nullptr, L"OpenCELST");\n'
                '    if (existing != nullptr) {\n'
                '      if (::IsIconic(existing)) ::ShowWindow(existing, SW_RESTORE);\n'
                '      ::SetForegroundWindow(existing);\n'
                '    }\n'
                '    ::CloseHandle(oc_mutex);\n'
                '    return EXIT_SUCCESS;\n'
                '  }\n'
            )
            anchor = "  if (!::AttachConsole"
            if anchor in new_mtxt:
                new_mtxt = new_mtxt.replace(anchor, mutex_guard + anchor, 1)
            elif "wWinMain(" in new_mtxt and "{" in new_mtxt:
                pos = new_mtxt.find("{", new_mtxt.find("wWinMain("))
                if pos != -1:
                    new_mtxt = new_mtxt[: pos + 1] + "\n" + mutex_guard + new_mtxt[pos + 1 :]
        if new_mtxt != mtxt:
            main_cpp.write_text(new_mtxt, encoding="utf-8")
            print(f"[Windows] {main_cpp.relative_to(root)} updated (title + single-instance mutex)")

    # 2. Ensure shell32.lib is linked for Shell_NotifyIconW
    cmake_path = runner_dir / "CMakeLists.txt"
    if cmake_path.exists():
        ctxt = cmake_path.read_text(encoding="utf-8")
        if '"shell32.lib"' not in ctxt and "shell32.lib" not in ctxt:
            marker = 'target_link_libraries(${BINARY_NAME} PRIVATE "dwmapi.lib")'
            if marker in ctxt:
                ctxt = ctxt.replace(
                    marker,
                    marker + '\ntarget_link_libraries(${BINARY_NAME} PRIVATE "shell32.lib")',
                    1,
                )
            else:
                ctxt = ctxt.rstrip() + '\ntarget_link_libraries(${BINARY_NAME} PRIVATE "shell32.lib")\n'
            cmake_path.write_text(ctxt, encoding="utf-8")
            print(f"[Windows] {cmake_path.relative_to(root)} linked shell32.lib")

    # 2b. Silence MSVC 14.52+ experimental/coroutine deprecation error for webview_windows
    top_cmake = runner_dir.parent / "CMakeLists.txt"
    if top_cmake.exists():
        tctxt = top_cmake.read_text(encoding="utf-8")
        macro_name = "_SILENCE_EXPERIMENTAL_COROUTINE_DEPRECATION_WARNINGS"
        if macro_name not in tctxt:
            def_line = f"\nadd_compile_definitions({macro_name})\n"
            match = re.search(r"(project\([^\)]*\))", tctxt)
            if match:
                insert_at = match.end()
                tctxt = tctxt[:insert_at] + def_line + tctxt[insert_at:]
            else:
                tctxt = def_line + tctxt
            top_cmake.write_text(tctxt, encoding="utf-8")
            print(f"[Windows] {top_cmake.relative_to(root)} defined {macro_name}")

    # 3. Patch flutter_window.h & flutter_window.cpp with tray/toast notifications & keep-awake channels
    win_h = runner_dir / "flutter_window.h"
    win_cpp = runner_dir / "flutter_window.cpp"
    if win_h.exists() and win_cpp.exists():
        cpp_existing = win_cpp.read_text(encoding="utf-8")
        if (
            "cv.opencelst.app/notifications" not in cpp_existing
            or "BringToForeground" not in cpp_existing
            or "cv.opencelst.app/wakelock" not in cpp_existing
            or "case WM_SETFOCUS:" not in cpp_existing
        ):
            header_src = (
                "#ifndef RUNNER_FLUTTER_WINDOW_H_\n"
                "#define RUNNER_FLUTTER_WINDOW_H_\n\n"
                "#include <flutter/dart_project.h>\n"
                "#include <flutter/encodable_value.h>\n"
                "#include <flutter/flutter_view_controller.h>\n"
                "#include <flutter/method_channel.h>\n"
                "#include <flutter/standard_method_codec.h>\n"
                "#include <shellapi.h>\n\n"
                "#include <memory>\n"
                "#include <string>\n\n"
                '#include "win32_window.h"\n\n'
                "// A window that hosts a Flutter view plus tray/toast notifications and keep-awake.\n"
                "class FlutterWindow : public Win32Window {\n"
                " public:\n"
                "  // Creates a new FlutterWindow hosting a Flutter view running |project|.\n"
                "  explicit FlutterWindow(const flutter::DartProject& project);\n"
                "  virtual ~FlutterWindow();\n\n"
                " protected:\n"
                "  // Win32Window:\n"
                "  bool OnCreate() override;\n"
                "  void OnDestroy() override;\n"
                "  LRESULT MessageHandler(HWND window, UINT const message, WPARAM const wparam,\n"
                "                         LPARAM const lparam) noexcept override;\n\n"
                " private:\n"
                "  void BringToForeground();\n"
                "  void ShowOrUpdateTrayNotification(const std::string& title,\n"
                "                                    const std::string& body,\n"
                "                                    const std::string& payload,\n"
                "                                    bool show_popup,\n"
                "                                    bool silent);\n"
                "  void RemoveTrayNotification();\n"
                "  void SetKeepAwake(bool enabled);\n"
                "  void SetScreenKeepAwake(bool enabled);\n"
                "  void UpdateExecutionState();\n\n"
                "  // The project to run.\n"
                "  flutter::DartProject project_;\n\n"
                "  // The Flutter instance hosted by this window.\n"
                "  std::unique_ptr<flutter::FlutterViewController> flutter_controller_;\n"
                "  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>>\n"
                "      notify_channel_;\n"
                "  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>>\n"
                "      updater_channel_;\n"
                "  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>>\n"
                "      wakelock_channel_;\n"
                "  NOTIFYICONDATAW tray_nid_{};\n"
                "  bool tray_icon_added_ = false;\n"
                "  bool keep_awake_ = false;\n"
                "  bool screen_keep_awake_ = false;\n"
                "  std::string last_notify_payload_;\n"
                "  std::string pending_notify_payload_;\n"
                "};\n\n"
                "#endif  // RUNNER_FLUTTER_WINDOW_H_\n"
            )
            cpp_src = (
                '#include "flutter_window.h"\n\n'
                "#include <optional>\n\n"
                '#include "flutter/generated_plugin_registrant.h"\n'
                '#include "resource.h"\n\n'
                "namespace {\n"
                "constexpr UINT kUpdateTrayCallbackMessage = WM_APP + 101;\n"
                "constexpr UINT kUpdateTrayIconId = 1;\n\n"
                "std::wstring Utf8ToWide(const std::string& utf8) {\n"
                "  if (utf8.empty()) return std::wstring();\n"
                "  const int src_len = static_cast<int>(utf8.size());\n"
                "  const int needed = ::MultiByteToWideChar(CP_UTF8, 0, utf8.c_str(), src_len,\n"
                "                                           nullptr, 0);\n"
                "  if (needed <= 0) return std::wstring();\n"
                "  std::wstring out(static_cast<size_t>(needed), L'\\0');\n"
                "  ::MultiByteToWideChar(CP_UTF8, 0, utf8.c_str(), src_len, out.data(), needed);\n"
                "  return out;\n"
                "}\n\n"
                "void CopyWideTruncated(wchar_t* dest, size_t dest_count,\n"
                "                       const std::wstring& src) {\n"
                "  if (dest_count == 0) return;\n"
                "  wcsncpy_s(dest, dest_count, src.c_str(), _TRUNCATE);\n"
                "}\n\n"
                "std::string ReadStringArg(const flutter::EncodableMap* args,\n"
                "                          const char* key) {\n"
                "  if (!args) return std::string();\n"
                "  const auto it = args->find(flutter::EncodableValue(key));\n"
                "  if (it == args->end()) return std::string();\n"
                "  if (const auto* s = std::get_if<std::string>(&it->second)) {\n"
                "    return *s;\n"
                "  }\n"
                "  return std::string();\n"
                "}\n\n"
                "bool ReadBoolArg(const flutter::EncodableMap* args, const char* key,\n"
                "                 bool fallback) {\n"
                "  if (!args) return fallback;\n"
                "  const auto it = args->find(flutter::EncodableValue(key));\n"
                "  if (it == args->end()) return fallback;\n"
                "  if (const auto* b = std::get_if<bool>(&it->second)) {\n"
                "    return *b;\n"
                "  }\n"
                "  return fallback;\n"
                "}\n"
                "}  // namespace\n\n"
                "FlutterWindow::FlutterWindow(const flutter::DartProject& project)\n"
                "    : project_(project) {}\n\n"
                "FlutterWindow::~FlutterWindow() {}\n\n"
                "void FlutterWindow::BringToForeground() {\n"
                "  HWND hwnd = GetHandle();\n"
                "  if (!hwnd) return;\n"
                "  if (::IsIconic(hwnd)) {\n"
                "    ::ShowWindow(hwnd, SW_RESTORE);\n"
                "  } else {\n"
                "    ::ShowWindow(hwnd, SW_SHOW);\n"
                "  }\n"
                "  HWND fg = ::GetForegroundWindow();\n"
                "  const DWORD fg_tid = fg ? ::GetWindowThreadProcessId(fg, nullptr) : 0;\n"
                "  const DWORD cur_tid = ::GetCurrentThreadId();\n"
                "  const bool attached = (fg_tid != 0 && fg_tid != cur_tid &&\n"
                "                         ::AttachThreadInput(fg_tid, cur_tid, TRUE) != 0);\n"
                "  ::BringWindowToTop(hwnd);\n"
                "  ::SetForegroundWindow(hwnd);\n"
                "  ::SetActiveWindow(hwnd);\n"
                "  if (attached) {\n"
                "    ::AttachThreadInput(fg_tid, cur_tid, FALSE);\n"
                "  }\n"
                "  if (flutter_controller_ && flutter_controller_->view()) {\n"
                "    ::SetFocus(flutter_controller_->view()->GetNativeWindow());\n"
                "  }\n"
                "}\n\n"
                "void FlutterWindow::ShowOrUpdateTrayNotification(const std::string& title,\n"
                "                                                 const std::string& body,\n"
                "                                                 const std::string& payload,\n"
                "                                                 bool show_popup,\n"
                "                                                 bool silent) {\n"
                "  HWND hwnd = GetHandle();\n"
                "  if (!hwnd) return;\n"
                "  if (!payload.empty()) {\n"
                "    last_notify_payload_ = payload;\n"
                "  }\n"
                "  const std::wstring wtitle = Utf8ToWide(title.empty() ? \"OpenCELST\" : title);\n"
                "  const std::wstring wbody = Utf8ToWide(body);\n"
                "  std::wstring wtip = wtitle;\n"
                "  if (!wbody.empty()) {\n"
                "    wtip += L\" - \";\n"
                "    wtip += wbody;\n"
                "  }\n\n"
                "  ZeroMemory(&tray_nid_, sizeof(tray_nid_));\n"
                "  tray_nid_.cbSize = sizeof(NOTIFYICONDATAW);\n"
                "  tray_nid_.hWnd = hwnd;\n"
                "  tray_nid_.uID = kUpdateTrayIconId;\n"
                "  tray_nid_.uCallbackMessage = kUpdateTrayCallbackMessage;\n"
                "  HICON icon = ::LoadIconW(::GetModuleHandleW(nullptr),\n"
                "                           MAKEINTRESOURCEW(IDI_APP_ICON));\n"
                "  if (!icon) {\n"
                "    icon = ::LoadIconW(nullptr, IDI_APPLICATION);\n"
                "  }\n"
                "  tray_nid_.hIcon = icon;\n"
                "  tray_nid_.uFlags = NIF_ICON | NIF_TIP | NIF_MESSAGE;\n"
                "  CopyWideTruncated(tray_nid_.szTip, _countof(tray_nid_.szTip), wtip);\n"
                "  if (show_popup) {\n"
                "    tray_nid_.uFlags |= NIF_INFO;\n"
                "    tray_nid_.dwInfoFlags = silent ? (NIIF_INFO | NIIF_NOSOUND) : NIIF_INFO;\n"
                "    CopyWideTruncated(tray_nid_.szInfoTitle, _countof(tray_nid_.szInfoTitle),\n"
                "                      wtitle);\n"
                "    CopyWideTruncated(tray_nid_.szInfo, _countof(tray_nid_.szInfo), wbody);\n"
                "  }\n\n"
                "  if (!tray_icon_added_) {\n"
                "    if (::Shell_NotifyIconW(NIM_ADD, &tray_nid_)) {\n"
                "      tray_icon_added_ = true;\n"
                "    } else if (::Shell_NotifyIconW(NIM_MODIFY, &tray_nid_)) {\n"
                "      tray_icon_added_ = true;\n"
                "    }\n"
                "  } else {\n"
                "    ::Shell_NotifyIconW(NIM_MODIFY, &tray_nid_);\n"
                "  }\n"
                "}\n\n"
                "void FlutterWindow::RemoveTrayNotification() {\n"
                "  if (!tray_icon_added_) return;\n"
                "  ::Shell_NotifyIconW(NIM_DELETE, &tray_nid_);\n"
                "  tray_icon_added_ = false;\n"
                "  ZeroMemory(&tray_nid_, sizeof(tray_nid_));\n"
                "}\n\n"
                "void FlutterWindow::UpdateExecutionState() {\n"
                "  if (screen_keep_awake_) {\n"
                "    ::SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED |\n"
                "                              ES_DISPLAY_REQUIRED);\n"
                "  } else if (keep_awake_) {\n"
                "    ::SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED);\n"
                "  } else {\n"
                "    ::SetThreadExecutionState(ES_CONTINUOUS);\n"
                "  }\n"
                "}\n\n"
                "void FlutterWindow::SetKeepAwake(bool enabled) {\n"
                "  keep_awake_ = enabled;\n"
                "  UpdateExecutionState();\n"
                "}\n\n"
                "void FlutterWindow::SetScreenKeepAwake(bool enabled) {\n"
                "  screen_keep_awake_ = enabled;\n"
                "  UpdateExecutionState();\n"
                "}\n\n"
                "bool FlutterWindow::OnCreate() {\n"
                "  if (!Win32Window::OnCreate()) {\n"
                "    return false;\n"
                "  }\n\n"
                "  RECT frame = GetClientArea();\n\n"
                "  // The size here must match the window dimensions to avoid unnecessary surface\n"
                "  // creation / destruction in the startup path.\n"
                "  flutter_controller_ = std::make_unique<flutter::FlutterViewController>(\n"
                "      frame.right - frame.left, frame.bottom - frame.top, project_);\n"
                "  // Ensure that basic setup of the controller was successful.\n"
                "  if (!flutter_controller_->engine() || !flutter_controller_->view()) {\n"
                "    return false;\n"
                "  }\n"
                "  RegisterPlugins(flutter_controller_->engine());\n\n"
                "  notify_channel_ =\n"
                "      std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(\n"
                "          flutter_controller_->engine()->messenger(),\n"
                '          "cv.opencelst.app/notifications",\n'
                "          &flutter::StandardMethodCodec::GetInstance());\n"
                "  notify_channel_->SetMethodCallHandler(\n"
                "      [this](const flutter::MethodCall<flutter::EncodableValue>& call,\n"
                "             std::unique_ptr<flutter::MethodResult<flutter::EncodableValue>>\n"
                "                 result) {\n"
                "        const std::string& method = call.method_name();\n"
                '        if (method == "requestPermission") {\n'
                "          result->Success(flutter::EncodableValue(true));\n"
                '        } else if (method == "getInitialPayload") {\n'
                "          if (pending_notify_payload_.empty()) {\n"
                "            result->Success(flutter::EncodableValue());\n"
                "          } else {\n"
                "            std::string p = std::move(pending_notify_payload_);\n"
                "            pending_notify_payload_.clear();\n"
                "            result->Success(flutter::EncodableValue(p));\n"
                "          }\n"
                '        } else if (method == "show") {\n'
                "          const auto* args =\n"
                "              std::get_if<flutter::EncodableMap>(call.arguments());\n"
                '          ShowOrUpdateTrayNotification(ReadStringArg(args, "title"),\n'
                '                                       ReadStringArg(args, "body"),\n'
                '                                       ReadStringArg(args, "payload"),\n'
                "                                       true, false);\n"
                "          result->Success(flutter::EncodableValue(true));\n"
                '        } else if (method == "showProgress") {\n'
                "          const auto* args =\n"
                "              std::get_if<flutter::EncodableMap>(call.arguments());\n"
                '          const bool show_popup = ReadBoolArg(args, "showPopup", false);\n'
                '          ShowOrUpdateTrayNotification(ReadStringArg(args, "title"),\n'
                '                                       ReadStringArg(args, "body"),\n'
                '                                       ReadStringArg(args, "payload"),\n'
                "                                       show_popup, true);\n"
                "          result->Success(flutter::EncodableValue(true));\n"
                '        } else if (method == "cancel") {\n'
                "          RemoveTrayNotification();\n"
                "          result->Success(flutter::EncodableValue(true));\n"
                "        } else {\n"
                "          result->NotImplemented();\n"
                "        }\n"
                "      });\n\n"
                "  updater_channel_ =\n"
                "      std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(\n"
                "          flutter_controller_->engine()->messenger(),\n"
                '          "cv.opencelst.app/updater",\n'
                "          &flutter::StandardMethodCodec::GetInstance());\n"
                "  updater_channel_->SetMethodCallHandler(\n"
                "      [this](const flutter::MethodCall<flutter::EncodableValue>& call,\n"
                "             std::unique_ptr<flutter::MethodResult<flutter::EncodableValue>>\n"
                "                 result) {\n"
                "        const std::string& method = call.method_name();\n"
                '        if (method == "startBackgroundUpdateService") {\n'
                "          SetKeepAwake(true);\n"
                "          result->Success(flutter::EncodableValue(true));\n"
                '        } else if (method == "updateBackgroundUpdateService") {\n'
                "          result->Success(flutter::EncodableValue(true));\n"
                '        } else if (method == "stopBackgroundUpdateService") {\n'
                "          SetKeepAwake(false);\n"
                "          result->Success(flutter::EncodableValue(true));\n"
                '        } else if (method == "setKeepAwake") {\n'
                "          bool enabled = false;\n"
                "          if (const auto* b = std::get_if<bool>(call.arguments())) {\n"
                "            enabled = *b;\n"
                "          }\n"
                "          SetKeepAwake(enabled);\n"
                "          result->Success(flutter::EncodableValue(true));\n"
                "        } else {\n"
                "          result->NotImplemented();\n"
                "        }\n"
                "      });\n\n"
                "  wakelock_channel_ =\n"
                "      std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(\n"
                "          flutter_controller_->engine()->messenger(),\n"
                '          "cv.opencelst.app/wakelock",\n'
                "          &flutter::StandardMethodCodec::GetInstance());\n"
                "  wakelock_channel_->SetMethodCallHandler(\n"
                "      [this](const flutter::MethodCall<flutter::EncodableValue>& call,\n"
                "             std::unique_ptr<flutter::MethodResult<flutter::EncodableValue>>\n"
                "                 result) {\n"
                '        if (call.method_name() == "setScreenKeepAwake") {\n'
                "          const auto* args =\n"
                "              std::get_if<flutter::EncodableMap>(call.arguments());\n"
                '          const bool enabled = ReadBoolArg(args, "enabled", false);\n'
                "          SetScreenKeepAwake(enabled);\n"
                "          result->Success(flutter::EncodableValue(true));\n"
                "        } else {\n"
                "          result->NotImplemented();\n"
                "        }\n"
                "      });\n\n"
                "  SetChildContent(flutter_controller_->view()->GetNativeWindow());\n\n"
                "  flutter_controller_->engine()->SetNextFrameCallback([&]() {\n"
                "    this->Show();\n"
                "  });\n\n"
                "  // Flutter can complete the first frame before the \"show window\" callback is\n"
                "  // registered. The following call ensures a frame is pending to ensure the\n"
                "  // window is shown. It is a no-op if the first frame hasn't completed yet.\n"
                "  flutter_controller_->ForceRedraw();\n\n"
                "  return true;\n"
                "}\n\n"
                "void FlutterWindow::OnDestroy() {\n"
                "  RemoveTrayNotification();\n"
                "  SetKeepAwake(false);\n"
                "  SetScreenKeepAwake(false);\n"
                "  notify_channel_.reset();\n"
                "  updater_channel_.reset();\n"
                "  wakelock_channel_.reset();\n"
                "  if (flutter_controller_) {\n"
                "    flutter_controller_ = nullptr;\n"
                "  }\n\n"
                "  Win32Window::OnDestroy();\n"
                "}\n\n"
                "LRESULT\n"
                "FlutterWindow::MessageHandler(HWND hwnd, UINT const message,\n"
                "                              WPARAM const wparam,\n"
                "                              LPARAM const lparam) noexcept {\n"
                "  // Give Flutter, including plugins, an opportunity to handle window messages.\n"
                "  if (flutter_controller_) {\n"
                "    std::optional<LRESULT> result =\n"
                "        flutter_controller_->HandleTopLevelWindowProc(hwnd, message, wparam,\n"
                "                                                      lparam);\n"
                "    if (result) {\n"
                "      return *result;\n"
                "    }\n"
                "  }\n\n"
                "  switch (message) {\n"
                "    case WM_SETFOCUS:\n"
                "      // Keep Win32 IMM32 focus on the Flutter child view so CJK IME commits Hanzi reliably.\n"
                "      if (flutter_controller_ && flutter_controller_->view()) {\n"
                "        ::SetFocus(flutter_controller_->view()->GetNativeWindow());\n"
                "      }\n"
                "      return 0;\n"
                "    case WM_FONTCHANGE:\n"
                "      flutter_controller_->engine()->ReloadSystemFonts();\n"
                "      break;\n"
                "    case kUpdateTrayCallbackMessage: {\n"
                "      const UINT evt = static_cast<UINT>(LOWORD(lparam));\n"
                "      if (evt == NIN_BALLOONUSERCLICK || evt == NIN_SELECT ||\n"
                "          evt == NIN_KEYSELECT || evt == WM_LBUTTONUP ||\n"
                "          evt == WM_LBUTTONDBLCLK) {\n"
                "        BringToForeground();\n"
                "        if (notify_channel_ && tray_icon_added_) {\n"
                "          const std::string payload =\n"
                "              !last_notify_payload_.empty()\n"
                "                  ? last_notify_payload_\n"
                '                  : std::string("app_update_progress");\n'
                "          notify_channel_->InvokeMethod(\n"
                '              "onNotificationTap",\n'
                "              std::make_unique<flutter::EncodableValue>(payload));\n"
                "        }\n"
                "      }\n"
                "      return 0;\n"
                "    }\n"
                "  }\n\n"
                "  return Win32Window::MessageHandler(hwnd, message, wparam, lparam);\n"
                "}\n"
            )
            win_h.write_text(header_src, encoding="utf-8")
            win_cpp.write_text(cpp_src, encoding="utf-8")
            print(f"[Windows] {win_cpp.relative_to(root)} updated (notifications + keep-awake channels)")


def _configure_linux(root: Path, app_id: str) -> None:
    linux_dir = root / "linux"
    if not linux_dir.exists():
        return

    cmake_path = linux_dir / "CMakeLists.txt"
    if not cmake_path.exists():
        return

    txt = cmake_path.read_text(encoding="utf-8")
    new_txt, count = re.subn(
        r'(set\(\s*APPLICATION_ID\s+")[^"]+("\s*\))',
        rf"\g<1>{app_id}\g<2>",
        txt,
    )
    if count == 0:
        raise RuntimeError(f"{cmake_path} 未匹配到 set(APPLICATION_ID \"...\")")
    if f'set(APPLICATION_ID "{app_id}")' not in new_txt:
        raise RuntimeError(f"{cmake_path} 写入校验失败: {app_id}")
    cmake_path.write_text(new_txt, encoding="utf-8")
    print(f"[Linux] {cmake_path.relative_to(root)} updated (APPLICATION_ID = {app_id})")

    # Patch linux/runner/my_application.cc for single-instance + wakelock MethodChannel
    my_app = linux_dir / "runner" / "my_application.cc"
    if my_app.exists():
        mtxt = my_app.read_text(encoding="utf-8")
        # Ensure single-instance GTK application (avoid G_APPLICATION_NON_UNIQUE).
        # Use ((GApplicationFlags)0) for compatibility with both GLib < 2.74 and >= 2.74.
        mtxt = mtxt.replace("G_APPLICATION_NON_UNIQUE", "((GApplicationFlags)0)")
        if "gtk_application_get_windows(GTK_APPLICATION(application))" not in mtxt:
            mtxt = re.sub(
                r"(static void my_application_activate\(GApplication\* application\)\s*\{\s*)",
                (
                    r"\1"
                    "  GList* existing_windows = gtk_application_get_windows(GTK_APPLICATION(application));\n"
                    "  if (existing_windows != nullptr) {\n"
                    "    gtk_window_present(GTK_WINDOW(existing_windows->data));\n"
                    "    return;\n"
                    "  }\n"
                ),
                mtxt,
                count=1,
            )
        if "cv.opencelst.app/wakelock" not in mtxt:
            updated = mtxt
            if "guint inhibit_cookie;" not in updated:
                updated = re.sub(
                    r"(struct\s+_MyApplication\s*\{\s*[^}]*?)(\};)",
                    r"\1  guint inhibit_cookie;\n  FlMethodChannel* wakelock_channel;\n\2",
                    updated,
                    count=1,
                    flags=re.S,
                )
            helper_code = (
                "\nstatic void opencelst_wakelock_method_call_cb(\n"
                "    FlMethodChannel* /*channel*/,\n"
                "    FlMethodCall* method_call,\n"
                "    gpointer user_data) {\n"
                "  MyApplication* self = MY_APPLICATION(user_data);\n"
                '  const gchar* method = fl_method_call_get_name(method_call);\n'
                '  if (strcmp(method, "setScreenKeepAwake") == 0) {\n'
                "    gboolean enabled = FALSE;\n"
                "    FlValue* args = fl_method_call_get_args(method_call);\n"
                "    if (args != nullptr && fl_value_get_type(args) == FL_VALUE_TYPE_MAP) {\n"
                '      FlValue* val = fl_value_lookup_string(args, "enabled");\n'
                "      if (val != nullptr && fl_value_get_type(val) == FL_VALUE_TYPE_BOOL) {\n"
                "        enabled = fl_value_get_bool(val);\n"
                "      }\n"
                "    }\n"
                "    if (enabled) {\n"
                "      if (self->inhibit_cookie == 0) {\n"
                "        GtkWindow* win = gtk_application_get_active_window(GTK_APPLICATION(self));\n"
                "        self->inhibit_cookie = gtk_application_inhibit(\n"
                "            GTK_APPLICATION(self),\n"
                "            win,\n"
                "            static_cast<GtkApplicationInhibitFlags>(GTK_APPLICATION_INHIBIT_IDLE | GTK_APPLICATION_INHIBIT_SUSPEND),\n"
                '            "OpenCELST exam active");\n'
                "      }\n"
                "    } else if (self->inhibit_cookie != 0) {\n"
                "      gtk_application_uninhibit(GTK_APPLICATION(self), self->inhibit_cookie);\n"
                "      self->inhibit_cookie = 0;\n"
                "    }\n"
                "    g_autoptr(FlValue) result = fl_value_new_bool(TRUE);\n"
                "    fl_method_call_respond_success(method_call, result, nullptr);\n"
                "  } else {\n"
                "    fl_method_call_respond_not_implemented(method_call, nullptr);\n"
                "  }\n"
                "}\n"
            )
            anchor = "fl_register_plugins(FL_PLUGIN_REGISTRY(view));"
            if anchor in updated:
                if "opencelst_wakelock_method_call_cb" not in updated:
                    act_pos = updated.find("static void my_application_activate(")
                    if act_pos != -1:
                        updated = updated[:act_pos] + helper_code + "\n" + updated[act_pos:]
                    else:
                        updated = helper_code + "\n" + updated
                reg_snippet = (
                    f"{anchor}\n"
                    "  g_autoptr(FlStandardMethodCodec) wl_codec = fl_standard_method_codec_new();\n"
                    "  self->wakelock_channel = fl_method_channel_new(\n"
                    "      fl_engine_get_binary_messenger(fl_view_get_engine(view)),\n"
                    '      "cv.opencelst.app/wakelock", FL_METHOD_CODEC(wl_codec));\n'
                    "  fl_method_channel_set_method_call_handler(\n"
                    "      self->wakelock_channel, opencelst_wakelock_method_call_cb, self, nullptr);"
                )
                updated = updated.replace(anchor, reg_snippet, 1)
                dispose_anchor = "G_OBJECT_CLASS(my_application_parent_class)->dispose(object);"
                if dispose_anchor in updated and "g_clear_object(&self->wakelock_channel);" not in updated:
                    cleanup_snippet = (
                        "  if (self->inhibit_cookie != 0) {\n"
                        "    gtk_application_uninhibit(GTK_APPLICATION(self), self->inhibit_cookie);\n"
                        "    self->inhibit_cookie = 0;\n"
                        "  }\n"
                        "  g_clear_object(&self->wakelock_channel);\n"
                        f"  {dispose_anchor}"
                    )
                    updated = updated.replace(dispose_anchor, cleanup_snippet, 1)
                if updated != mtxt:
                    my_app.write_text(updated, encoding="utf-8")
                    print(f"[Linux] {my_app.relative_to(root)} updated (wakelock channel)")


def main() -> int:
    ap = argparse.ArgumentParser(description="统一配置 Android 包名、iOS Bundle ID 与 MacOS/Linux 应用配置")
    ap.add_argument("--id", dest="app_id", default=DEFAULT_APP_ID, help=f"目标应用 ID（默认 {DEFAULT_APP_ID}）")
    ap.add_argument("--root", default=".", help="Flutter 项目根目录（默认当前目录）")
    args = ap.parse_args()

    app_id = args.app_id.strip()
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+", app_id):
        print(f"错误：非法包名/Bundle ID: {app_id}", file=sys.stderr)
        return 2

    root = Path(args.root).resolve()
    _configure_android(root, app_id)
    _configure_ios(root, app_id)
    _configure_macos(root, app_id)
    _configure_windows(root, app_id)
    _configure_linux(root, app_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
