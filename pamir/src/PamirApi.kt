package com.v2ray.ang.pamir

import android.content.Context
import android.os.Build
import android.util.Base64
import android.util.Log
import com.v2ray.ang.BuildConfig
import com.v2ray.ang.handler.MmkvManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.URL
import java.util.UUID

/** Small client for the cabinet API (<host>/api on every mirror from [PamirHosts]). */
object PamirApi {
    private const val K_TOKEN = "pamir_api_token"
    private const val K_PING_DAY = "pamir_ping_day"
    /** Install id, the same one subscription requests send as x-hwid (brand.py, HttpUtil). */
    private const val K_HWID = "pamir_hwid"

    class ApiError(val code: Int, message: String) : Exception(message)

    var token: String?
        get() = MmkvManager.decodeSettingsString(K_TOKEN, "")?.takeIf { it.isNotBlank() }
        set(v) {
            MmkvManager.encodeSettings(K_TOKEN, v ?: "")
        }

    /**
     * Blocking call, run on Dispatchers.IO.
     * [proxyPort] — local HTTP proxy of the running VPN core (the app itself is excluded from the tunnel,
     * so under "white lists" the server is reachable only through it). Falls back to a direct request.
     */
    /**
     * Once a day: install id, app version and device for the admin statistics (installs, versions in use).
     * No account data; works without sign-in. Blocking, run on Dispatchers.IO.
     */
    fun pingInstall(ctx: Context, proxyPort: Int? = null) {
        val day = System.currentTimeMillis() / 86_400_000L
        if (MmkvManager.decodeSettingsLong(K_PING_DAY, -1L) == day) return
        var id = hwid()
        if (id.isBlank()) {
            id = UUID.randomUUID().toString().replace("-", "")
            MmkvManager.encodeSettings(K_HWID, id)
        }
        val model = listOfNotNull(Build.MANUFACTURER, Build.MODEL).joinToString(" ").trim()
        val body = JSONObject()
            .put("id", id)
            .put("version", BuildConfig.VERSION_NAME)
            .put("android", Build.VERSION.RELEASE.orEmpty())
            .put("model", model.take(80))
            .put("tv", PamirTv.isTv(ctx))
        runCatching { call("/app-stats/ping", "POST", body, auth = false, proxyPort = proxyPort) }
            .onSuccess { MmkvManager.encodeSettings(K_PING_DAY, day) }
            .onFailure { Log.w("Pamir", "ping: ${it.message}") }
    }

    /**
     * Tries every mirror (last working first), each through the VPN proxy and then directly. Only a connection
     * failure or a page that is not our API (operator block page, CDN error) moves on; an API error is final.
     */
    fun call(path: String, method: String = "GET", body: JSONObject? = null, auth: Boolean = true, proxyPort: Int? = null): JSONObject {
        val ports: List<Int?> = if (proxyPort != null) listOf(proxyPort, null) else listOf(null)
        var last: Exception? = null
        var attempt = 0
        for (host in PamirHosts.ordered()) {
            for (port in ports) {
                try {
                    val r = once(host, path, method, body, auth, port, if (attempt++ == 0) 8_000 else 5_000)
                    PamirHosts.markGood(host)
                    return r
                } catch (e: ApiError) {
                    PamirHosts.markGood(host)
                    throw e
                } catch (e: IOException) {
                    last = e
                    Log.w("Pamir", "api $path at $host via ${port ?: "direct"}: ${e.message}")
                }
            }
        }
        throw ApiError(0, "Нет связи с сервером. Проверьте интернет или включите VPN")
            .also { it.initCause(last) }
    }

    // Mirrors behind Yandex CDN accept only GET/HEAD/OPTIONS and answer 405/413/501 to a request with a body.
    // Then the same request goes as GET with the method and body in X-Mognu-Method / X-Mognu-Body; the backend
    // (patch_cdn_tunnel.py) turns it back into the original request. Hosts that needed it are remembered for the run.
    private val tunnelHosts = java.util.Collections.synchronizedSet(mutableSetOf<String>())

    private fun once(host: String, path: String, method: String, body: JSONObject?, auth: Boolean, port: Int?, connectMs: Int): JSONObject {
        if (method != "GET" && host in tunnelHosts) return tunnel(host, path, method, body, auth, port, connectMs)
        val url = URL("$host/api$path")
        val conn = (if (port != null) url.openConnection(Proxy(Proxy.Type.HTTP, InetSocketAddress("127.0.0.1", port)))
        else url.openConnection()) as HttpURLConnection
        conn.connectTimeout = connectMs
        conn.readTimeout = 20_000
        conn.requestMethod = method
        conn.setRequestProperty("Accept", "application/json")
        conn.setRequestProperty("Cache-Control", "no-cache")
        conn.setRequestProperty("User-Agent", "PamirVPN-Android/${BuildConfig.VERSION_NAME}")
        if (auth) token?.let { conn.setRequestProperty("Authorization", "Bearer $it") }
        if (body != null) {
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
        }
        val code = conn.responseCode
        if (method != "GET" && code in CDN_NO_BODY) {
            conn.disconnect()
            tunnelHosts.add(host)
            return tunnel(host, path, method, body, auth, port, connectMs)
        }
        return read(conn, code)
    }

    private val CDN_NO_BODY = setOf(405, 413, 501)

    private fun tunnel(host: String, path: String, method: String, body: JSONObject?, auth: Boolean, port: Int?, connectMs: Int): JSONObject {
        val sep = if (path.contains('?')) '&' else '?'
        val url = URL("$host/api$path${sep}_=${System.currentTimeMillis()}")
        val conn = (if (port != null) url.openConnection(Proxy(Proxy.Type.HTTP, InetSocketAddress("127.0.0.1", port)))
        else url.openConnection()) as HttpURLConnection
        conn.connectTimeout = connectMs
        conn.readTimeout = 20_000
        conn.requestMethod = "GET"
        conn.setRequestProperty("Accept", "application/json")
        conn.setRequestProperty("Cache-Control", "no-cache")
        conn.setRequestProperty("User-Agent", "PamirVPN-Android/${BuildConfig.VERSION_NAME}")
        conn.setRequestProperty("X-Mognu-Method", method)
        if (auth) token?.let { conn.setRequestProperty("Authorization", "Bearer $it") }
        if (body != null) {
            val flags = Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING
            conn.setRequestProperty("X-Mognu-Body", Base64.encodeToString(body.toString().toByteArray(), flags))
        }
        return read(conn, conn.responseCode)
    }

    private fun read(conn: HttpURLConnection, code: Int): JSONObject {
        val text = (if (code in 200..299) conn.inputStream else conn.errorStream)
            ?.bufferedReader()?.use { it.readText() }.orEmpty()
        conn.disconnect()
        // Not our API: an operator block page or a CDN error page (HTML) — try the next mirror.
        if (text.trimStart().startsWith("<")) throw IOException("not an API answer ($code)")
        if (code !in 200..299) {
            val detail = runCatching { JSONObject(text).opt("detail") }.getOrNull()
            val msg = when (detail) {
                is String -> detail
                is JSONArray -> "Проверьте введённые данные"
                else -> "Ошибка сервера ($code)"
            }
            throw ApiError(code, msg)
        }
        // Some endpoints answer with a bare value (true, "ok"); keep it instead of failing on success.
        return if (text.isBlank()) JSONObject() else runCatching { JSONObject(text) }.getOrElse { JSONObject().put("result", text) }
    }

    fun deviceName(): String =
        listOfNotNull(Build.MANUFACTURER, Build.MODEL).joinToString(" ").trim()

    fun hwid(): String = MmkvManager.decodeSettingsString(K_HWID, "") ?: ""

    fun appVersion(ctx: Context): String =
        runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull() ?: ""

    fun report(ctx: Context, kind: String, text: String, log: String, proxyPort: Int? = null, contact: String = "") {
        call(
            "/app/report", "POST",
            JSONObject()
                .put("kind", kind).put("text", text.take(1500)).put("log", log.takeLast(150_000))
                .put("version", appVersion(ctx)).put("device", deviceName())
                .put("android", Build.VERSION.RELEASE ?: "").put("hwid", hwid().take(12))
                .put("contact", contact.take(80)),
            auth = true, proxyPort = proxyPort
        )
    }

    /** Recent log lines of this app (an app may read only its own logs). */
    fun recentLog(): String = runCatching {
        val p = Runtime.getRuntime().exec(arrayOf("logcat", "-d", "-t", "600", "-v", "time"))
        p.inputStream.bufferedReader().use { it.readText() }
    }.getOrDefault("")
}

/** Saves uncaught exceptions to files; they are sent the next time the app is opened. */
object PamirCrash {
    private const val DIR = "pamir_crash"

    fun install(ctx: Context) {
        val app = ctx.applicationContext
        val prev = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, e ->
            runCatching {
                val dir = File(app.filesDir, DIR).apply { mkdirs() }
                val proc = runCatching { File("/proc/self/cmdline").readText().trim('\u0000', ' ') }.getOrDefault("?")
                val text = buildString {
                    append("process: ").append(proc).append('\n')
                    append("thread: ").append(thread.name).append('\n')
                    append("time: ").append(java.util.Date()).append('\n')
                    append("version: ").append(PamirApi.appVersion(app)).append("\n\n")
                    append(android.util.Log.getStackTraceString(e))
                }
                File(dir, "crash_${System.currentTimeMillis()}.txt").writeText(text)
            }
            prev?.uncaughtException(thread, e)
        }
    }

    /** Sends saved crash reports (max 3 per launch). Run on Dispatchers.IO. */
    fun sendPending(ctx: Context, proxyPort: Int?) {
        val dir = File(ctx.filesDir, DIR)
        val files = dir.listFiles()?.sortedBy { it.name } ?: return
        files.filter { System.currentTimeMillis() - it.lastModified() > 7L * 86_400_000 }.forEach { it.delete() }
        files.filter { it.exists() }.take(3).forEach { f ->
            runCatching {
                val log = f.readText()
                val title = log.lineSequence().dropWhile { !it.contains("Exception") && !it.contains("Error") }
                    .firstOrNull()?.take(200) ?: "Падение приложения"
                PamirApi.report(ctx, "crash", title, log, proxyPort)
                f.delete()
            }.onFailure { Log.w("Pamir", "crash report not sent: ${it.message}") }
        }
    }
}
