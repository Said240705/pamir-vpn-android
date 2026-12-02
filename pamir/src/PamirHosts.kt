package com.v2ray.ang.pamir

import android.util.Log
import com.v2ray.ang.handler.MmkvManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * Site/API mirrors, so one blocked domain never cuts the app off: the same site and API answer on every host.
 * Order: the host that worked last, then the built-in list, then hosts the server added later (hosts.json).
 * [PamirApi.call] walks the list on connection failures; links (cabinet, payment return, updates) use [web].
 */
object PamirHosts {
    /**
     * Built-in mirrors; the first one is the brand domain. The CDN mirrors are built in too: under «white lists»
     * a fresh install cannot reach the first three, so it could never download hosts.json to learn them and
     * sign-up failed. Beget and CDNvideo (*.trbcdn.net) pass sign-in and payment; Yandex only GET (pages,
     * hosts.json) — a POST there gets the CDN's HTML error page, which [PamirApi] skips to the next host.
     */
    val DEFAULT = listOf(
        "https://mognu.app", "https://mognu.net", "https://app.pamirlink.ru",
        "https://9yy3u3u15o.a.trbcdn.net", "https://ceboukahusibod.begetcdn.cloud", "https://yacdn.pamirlink.ru",
    )
    private const val K_GOOD = "pamir_host_good"
    private const val K_EXTRA = "pamir_hosts_extra"
    private const val K_PLAY_LIVE = "pamir_play_live"
    private const val MAX_EXTRA = 8

    /** Every known host, the last working one first. */
    fun ordered(): List<String> {
        val good = MmkvManager.decodeSettingsString(K_GOOD, "").orEmpty()
        val all = (DEFAULT + extra()).distinct()
        return if (good in all) listOf(good) + (all - good) else all
    }

    /** Preferred host for links shown to the user and pages opened in the browser. */
    fun current(): String = ordered().first()

    /** Absolute address on the preferred host, e.g. web("/pay-return.html"). */
    fun web(path: String): String = current() + path

    /**
     * Address on the first host whose site answers right now, for pages the user opens in the browser.
     * The API may have worked through the tunnel or a minute ago, while the browser goes straight to a
     * domain that «white lists» block — then the cabinet opens on the mirror that does answer
     * (ceboukahusibod.begetcdn.cloud from hosts.json). All hosts are asked at once, so a blocked one
     * costs at most [timeoutMs]; when none answers, the preferred host is used as before.
     */
    suspend fun reachableWeb(path: String, timeoutMs: Int = 2500): String = withContext(Dispatchers.IO) {
        val hosts = ordered()
        val answers = coroutineScope {
            hosts.map { h -> async { runCatching { fetch("$h/hosts.json", null, timeoutMs).getJSONArray("hosts") }.isSuccess } }.awaitAll()
        }
        (hosts.zip(answers).firstOrNull { it.second }?.first ?: current()) + path
    }

    /** True for any of our hosts (payment return page, deep links back from the site). */
    fun isOurs(url: String): Boolean = ordered().any { url.startsWith(it) }

    fun markGood(host: String) {
        if (MmkvManager.decodeSettingsString(K_GOOD, "") != host) MmkvManager.encodeSettings(K_GOOD, host)
    }

    private fun extra(): List<String> = runCatching {
        val a = JSONArray(MmkvManager.decodeSettingsString(K_EXTRA, "[]") ?: "[]")
        (0 until a.length()).map { a.getString(it) }
    }.getOrDefault(emptyList())

    /** Only plain https origins: no paths, no credentials, nothing the server could turn into a redirect elsewhere. */
    private fun valid(h: String): Boolean = Regex("""^https://[a-z0-9.-]+\.[a-z]{2,}$""").matches(h)

    /**
     * Blocking: fetch hosts.json ({"hosts": ["https://…", …]}) from the first host that answers and keep the new ones.
     * Called by the 6-hour worker and on app start; failures keep the current list.
     */
    fun refresh(proxyPort: Int? = null) {
        for (h in ordered()) {
            val doc = runCatching { fetch("$h/hosts.json", proxyPort) }
                .onFailure { Log.w("Pamir", "hosts $h: ${it.message}") }.getOrNull() ?: continue
            val a = doc.getJSONArray("hosts")
            val list = (0 until a.length()).map { a.getString(it).trim().trimEnd('/') }
            val fresh = list.filter(::valid).filter { it !in DEFAULT }.distinct().take(MAX_EXTRA)
            MmkvManager.encodeSettings(K_EXTRA, JSONArray(fresh).toString())
            MmkvManager.encodeSettings(K_PLAY_LIVE, doc.optBoolean("play", false))
            markGood(h)
            return
        }
    }

    /** «"play": true» in hosts.json: the app is published in Google Play (the site build may mention it). */
    fun playLive(): Boolean = MmkvManager.decodeSettingsBool(K_PLAY_LIVE, false)

    private fun fetch(url: String, proxyPort: Int?, timeoutMs: Int = 6000): JSONObject {
        val u = URL(url)
        val c = (if (proxyPort != null) u.openConnection(java.net.Proxy(java.net.Proxy.Type.HTTP, java.net.InetSocketAddress("127.0.0.1", proxyPort)))
        else u.openConnection()) as HttpURLConnection
        c.connectTimeout = timeoutMs; c.readTimeout = timeoutMs
        c.setRequestProperty("Cache-Control", "no-cache")
        try {
            if (c.responseCode != 200) error("HTTP ${c.responseCode}")
            return JSONObject(c.inputStream.bufferedReader().use { it.readText() })
        } finally {
            c.disconnect()
        }
    }
}
