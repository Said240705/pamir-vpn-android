package com.v2ray.ang.pamir

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.TrafficStats
import android.os.Build
import android.os.PowerManager
import android.os.Process
import android.util.Log
import androidx.core.app.NotificationCompat
import com.v2ray.ang.AppConfig
import com.v2ray.ang.BuildConfig
import com.v2ray.ang.R
import com.v2ray.ang.core.CoreServiceManager
import com.v2ray.ang.core.LauncherManager
import com.v2ray.ang.dto.entities.ProfileItem
import com.v2ray.ang.handler.MmkvManager
import com.v2ray.ang.helper.MessageHelper
import com.v2ray.ang.util.HttpUtil
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.net.InetSocketAddress
import java.net.Socket
import org.json.JSONObject

/**
 * Pamir background logic that lives next to the VPN core (":daemon" process):
 *  - remembers when the connection started and the traffic counters at that moment;
 *  - shows a notification when the VPN drops without the user pressing "stop";
 *  - watchdog: while the screen is on, checks that traffic really goes through the server;
 *    if it does not, switches to another server that answers, then to "LTE Обход" (smart LTE),
 *    or tells the user.
 * Also holds helpers shared with the UI (server names, LTE detection).
 */
object PamirWatch {
    const val EXTRA_RECONNECT = "pamir_reconnect"
    const val EXTRA_SERVERS = "pamir_servers"
    const val EXTRA_RENEW = "pamir_renew"

    const val K_CONN_AT = "pamir_conn_at"
    const val K_BASE_RX = "pamir_base_rx"
    const val K_BASE_TX = "pamir_base_tx"
    const val K_ALERTS = "pamir_drop_alerts"
    const val K_SMART_LTE = "pamir_smart_lte"
    const val K_AUTO_SWITCH = "pamir_auto_switch"
    const val K_AUTO_LTE_ACTIVE = "pamir_auto_lte_active"
    const val K_PREFERRED = "pamir_preferred"
    const val K_REMIND = "pamir_remind"
    private const val K_REMIND_LAST = "pamir_remind_last"
    /** {subscription url: expiry epoch ms, 0 = none} from the subscription-userinfo header. */
    private const val K_SUB_EXPIRE = "pamir_sub_expire"
    /** Oldest app version that may still connect ("" = any); set from the release info by the update check. */
    private const val K_MIN_VERSION = "pamir_min_version"
    private const val K_USER_STOP = "pamir_user_stop"
    /** Last automatic switch by the watchdog: "epoch ms|from|to" — the app explains it once when opened. */
    private const val K_LAST_SWITCH = "pamir_last_switch"
    private const val SWITCH_NOTE_MS = 6 * 3600_000L
    // Same keys as PREF_USER_CHOSE / PREF_AUTO_BEST in PamirActivity.
    private const val K_USER_CHOSE = "pamir_user_chose"
    private const val K_AUTO_BEST = "pamir_auto_best"

    private const val CHANNEL = "pamir_status"
    const val ALERT_ID = 7311
    const val REMIND_ID = 7312
    private const val TAG = "Pamir"

    private var job: Job? = null
    private var adsJob: Job? = null
    /** Servers the watchdog already left during the current outage; forgotten after [SWITCH_WINDOW_MS]. */
    private val leftServers = mutableSetOf<String>()
    private var lastSwitchAt = 0L
    private const val SWITCH_WINDOW_MS = 10 * 60_000L

    // ---------- shared helpers ----------

    fun cleanName(remarks: String): Pair<String, String> {
        var s = remarks.substringBefore("|").trim()
        s = s.replace(Regex("-?\\s*user_[^\\s|]*"), "")
        val flagMatch = Regex("^([\\x{1F1E6}-\\x{1F1FF}]{2})").find(s)
        val flag = flagMatch?.value ?: "🌐"
        if (flagMatch != null) s = s.removePrefix(flagMatch.value)
        s = s.replace(Regex("\\s*-\\s*(\\d+)"), " $1").replace(Regex("\\s{2,}"), " ").trim().trim('-').trim()
        if (s.isEmpty()) s = "Сервер"
        return flag to s
    }

    /** "🇪🇸 Испания 1" for notifications, tile and widget. */
    fun title(remarks: String?): String {
        if (remarks.isNullOrBlank()) return "Mognu"
        val (flag, name) = cleanName(remarks)
        return "$flag $name"
    }

    fun isLte(p: ProfileItem): Boolean =
        cleanName(p.remarks).second.contains("LTE", true) || p.network == "xhttp"

    fun isStub(p: ProfileItem): Boolean {
        val h = p.server.orEmpty()
        return h.startsWith("127.") || h == "localhost"
    }

    fun selectedTitle(): String =
        MmkvManager.getSelectServer()?.let { MmkvManager.decodeServerConfig(it) }?.let { title(it.remarks) } ?: "Mognu"

    // ---------- required update ----------

    /** True when [remote] is a higher dotted version than [local] ("1.6.10" > "1.6.9"). */
    fun versionNewer(remote: String, local: String): Boolean {
        val r = remote.split(".").map { it.trim().toIntOrNull() ?: 0 }
        val l = local.split(".").map { it.trim().toIntOrNull() ?: 0 }
        for (i in 0 until maxOf(r.size, l.size)) {
            val a = r.getOrElse(i) { 0 }; val b = l.getOrElse(i) { 0 }
            if (a != b) return a > b
        }
        return false
    }

    fun setMinVersion(v: String?) = MmkvManager.encodeSettings(K_MIN_VERSION, v.orEmpty())

    /**
     * The release marked as required is newer than this build: the app shows only the update screen, which
     * cannot be closed. The VPN itself is not stopped (tile, widget and boot start keep working). Remembered,
     * so it holds offline.
     */
    fun updateRequired(): Boolean {
        if (PamirBuild.PLAY) return false // Google Play delivers updates itself
        val min = MmkvManager.decodeSettingsString(K_MIN_VERSION, "").orEmpty()
        return min.isNotBlank() && versionNewer(min, BuildConfig.VERSION_NAME)
    }

    /** Called by every "stop"/"restart" request, so the following stop is not treated as a drop. */
    fun markUserStop() {
        MmkvManager.encodeSettings(K_USER_STOP, System.currentTimeMillis())
    }

    // ---------- core lifecycle hooks (daemon process) ----------

    fun onStarted(ctx: Context) {
        runCatching {
            val uid = Process.myUid()
            MmkvManager.encodeSettings(K_CONN_AT, System.currentTimeMillis())
            MmkvManager.encodeSettings(K_BASE_RX, TrafficStats.getUidRxBytes(uid))
            MmkvManager.encodeSettings(K_BASE_TX, TrafficStats.getUidTxBytes(uid))
            cancelAlert(ctx)
            startWatchdog(ctx.applicationContext)
            startAdsCounter(ctx.applicationContext)
        }.onFailure { Log.w(TAG, "onStarted: ${it.message}") }
    }

    fun onStopped(ctx: Context) {
        runCatching {
            job?.cancel()
            job = null
            adsJob?.cancel()
            adsJob = null
            PamirAds.collect(ctx)
            MmkvManager.encodeSettings(K_CONN_AT, 0L)
            val byUser = System.currentTimeMillis() - MmkvManager.decodeSettingsLong(K_USER_STOP, 0L) < 15_000
            Log.w(TAG, "core stopped, byUser=$byUser")
            if (!byUser && alertsOn()) {
                notify(
                    ctx, "Mognu отключился",
                    "Соединение прервано. Нажмите, чтобы подключиться снова",
                    EXTRA_RECONNECT, "Подключить"
                )
            }
        }.onFailure { Log.w(TAG, "onStopped: ${it.message}") }
    }

    private fun alertsOn() = true // always on

    /** «Без рекламы»: a fresh count per connection, refreshed every 10 s so the home counter feels alive. */
    private fun startAdsCounter(ctx: Context) {
        adsJob?.cancel()
        PamirAds.startSession()
        adsJob = CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            while (isActive) {
                delay(10_000)
                if (PamirAds.enabled()) PamirAds.collect(ctx)
            }
        }
    }

    private fun startWatchdog(ctx: Context) {
        job?.cancel()
        job = CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            var fails = 0
            var alerted = false
            delay(25_000)
            while (isActive) {
                if (screenOn(ctx) && hasUnderlyingNetwork(ctx)) {
                    val t = CoreServiceManager.pamirProbe()
                    when {
                        t == -2L -> Unit // core is reloading or not running
                        t >= 0 -> {
                            fails = 0
                            if (alerted) { cancelAlert(ctx); alerted = false }
                        }
                        else -> {
                            fails++
                            Log.w(TAG, "watchdog: no response ($fails)")
                            if (fails >= 2 && !alerted) {
                                alerted = true
                                if (switchToNextServer(ctx)) return@launch
                                if (switchToLte(ctx)) return@launch
                                if (alertsOn()) {
                                    notify(
                                        ctx, "Нет связи через ${selectedTitle()}",
                                        "Сервер не отвечает из вашей сети. Нажмите, чтобы выбрать другой",
                                        EXTRA_SERVERS, "Сменить сервер"
                                    )
                                }
                            }
                        }
                    }
                }
                delay(if (fails > 0) 20_000 else 60_000)
            }
        }
    }

    /**
     * Regular server stopped answering -> restart on the regular server that answers fastest (TCP connect from
     * this process, which bypasses the tunnel). Each server is left at most once per [SWITCH_WINDOW_MS], so a
     * dead network does not make the watchdog cycle through the list; then smart LTE takes over.
     */
    private suspend fun switchToNextServer(ctx: Context): Boolean {
        if (!MmkvManager.decodeSettingsBool(K_AUTO_SWITCH, true)) return false
        val cur = MmkvManager.getSelectServer() ?: return false
        val curP = MmkvManager.decodeServerConfig(cur) ?: return false
        if (isLte(curP)) return false
        val now = System.currentTimeMillis()
        if (now - lastSwitchAt > SWITCH_WINDOW_MS) leftServers.clear()
        leftServers += cur
        val candidates = MmkvManager.decodeAllServerList().mapNotNull { g ->
            MmkvManager.decodeServerConfig(g)?.takeIf { g !in leftServers && !isLte(it) && !isStub(it) }?.let { g to it }
        }
        // locations the status page reports as down go last: try them only when nothing else answers
        val (healthy, down) = candidates.partition { !PamirLocations.isDown(it.second.remarks) }
        if (candidates.isEmpty()) return false
        suspend fun fastest(list: List<Pair<String, ProfileItem>>) = coroutineScope {
            list.map { (g, p) -> async { g to tcpConnectMs(p) } }.awaitAll()
        }.filter { it.second >= 0 }.minByOrNull { it.second }
        val best = (if (healthy.isNotEmpty()) fastest(healthy) else null) ?: fastest(down) ?: return false
        val next = MmkvManager.decodeServerConfig(best.first) ?: return false
        Log.w(TAG, "watchdog: switching server (${best.second} ms)")
        lastSwitchAt = now
        MmkvManager.setSelectServer(best.first)
        MmkvManager.encodeSettings(K_USER_CHOSE, true) // keep the choice when the app reloads the list
        MmkvManager.encodeSettings(K_AUTO_BEST, false)
        markUserStop()
        MessageHelper.sendMsg2Service(ctx, AppConfig.MSG_STATE_RESTART, "")
        rememberSwitch(title(curP.remarks), title(next.remarks))
        notify(
            ctx, "🔄 Переключили на ${title(next.remarks)}",
            "${title(curP.remarks)} перестал отвечать в вашей сети, и Mognu сам подключил вас к другому серверу. " +
                "Короткая пауза — это переключение, а не сбой: ничего делать не нужно.",
            EXTRA_SERVERS, "Выбрать сервер"
        )
        return true
    }

    private fun rememberSwitch(from: String, to: String) =
        MmkvManager.encodeSettings(K_LAST_SWITCH, "${System.currentTimeMillis()}|${from.replace("|", " ")}|${to.replace("|", " ")}")

    /**
     * The automatic switch the app has not explained yet ("from" to "to"), at most [SWITCH_NOTE_MS] old; reading it
     * clears it, so it is told once. Null when there was none.
     */
    fun takeSwitchNote(now: Long = System.currentTimeMillis()): Pair<String, String>? {
        val raw = MmkvManager.decodeSettingsString(K_LAST_SWITCH, "").orEmpty()
        if (raw.isEmpty()) return null
        MmkvManager.encodeSettings(K_LAST_SWITCH, "")
        return parseSwitchNote(raw, now)
    }

    internal fun parseSwitchNote(raw: String, now: Long): Pair<String, String>? {
        val p = raw.split("|")
        val at = p.getOrNull(0)?.toLongOrNull() ?: return null
        if (p.size != 3 || now - at !in 0..SWITCH_NOTE_MS) return null
        return p[1] to p[2]
    }

    private fun tcpConnectMs(p: ProfileItem): Long = runCatching {
        val t0 = System.nanoTime()
        Socket().use { it.connect(InetSocketAddress(p.server.orEmpty(), p.serverPort?.toIntOrNull() ?: 443), 3000) }
        (System.nanoTime() - t0) / 1_000_000
    }.getOrDefault(-1L)

    /** Smart LTE in background: regular server is dead -> switch to "LTE Обход" once. */
    private fun switchToLte(ctx: Context): Boolean {
        if (!MmkvManager.decodeSettingsBool(K_SMART_LTE, true)) return false
        val cur = MmkvManager.getSelectServer() ?: return false
        val curP = MmkvManager.decodeServerConfig(cur) ?: return false
        if (isLte(curP)) return false
        val lte = MmkvManager.decodeAllServerList().firstOrNull { g ->
            MmkvManager.decodeServerConfig(g)?.let { isLte(it) && !isStub(it) } == true
        } ?: return false
        Log.w(TAG, "watchdog: switching to LTE")
        MmkvManager.encodeSettings(K_PREFERRED, cur)
        MmkvManager.encodeSettings(K_AUTO_LTE_ACTIVE, true)
        MmkvManager.setSelectServer(lte)
        markUserStop()
        MessageHelper.sendMsg2Service(ctx, AppConfig.MSG_STATE_RESTART, "")
        rememberSwitch(title(curP.remarks), "LTE Обход")
        if (alertsOn()) {
            notify(
                ctx, "🔄 Включили LTE Обход",
                "Обычные серверы не отвечают в вашей сети (похоже на «белые списки»), и Mognu сам переключил вас на обход. " +
                    "Короткая пауза — это переключение, а не сбой: ничего делать не нужно.",
                EXTRA_SERVERS, null
            )
        }
        return true
    }

    private fun screenOn(ctx: Context): Boolean =
        (ctx.getSystemService(Context.POWER_SERVICE) as? PowerManager)?.isInteractive ?: true

    /** True when the phone itself has Wi-Fi / mobile internet (so "no answer" is the server's fault). */
    @Suppress("DEPRECATION")
    private fun hasUnderlyingNetwork(ctx: Context): Boolean {
        val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return true
        return runCatching {
            cm.allNetworks.any { n ->
                val c = cm.getNetworkCapabilities(n) ?: return@any false
                !c.hasTransport(NetworkCapabilities.TRANSPORT_VPN) &&
                    c.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
                    (c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ||
                        c.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) ||
                        c.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET))
            }
        }.getOrDefault(true)
    }

    // ---------- subscription expiry ----------

    /**
     * Saves the expiry from the subscription response header ("subscription-userinfo: upload=…; expire=<unix s>").
     * Called by HttpUtil (patched in brand.py) for every subscription download; 0 / absent = no expiry.
     */
    fun saveSubInfo(url: String?, header: String?) {
        if (url.isNullOrBlank() || header.isNullOrBlank()) return
        runCatching {
            val map = JSONObject(MmkvManager.decodeSettingsString(K_SUB_EXPIRE, null) ?: "{}")
            map.put(url, parseExpire(header) ?: 0L)
            MmkvManager.encodeSettings(K_SUB_EXPIRE, map.toString())
        }.onFailure { Log.w("Pamir", "sub info: ${it.message}") }
    }

    /** Expiry in epoch milliseconds from a subscription-userinfo header; null when it has none. */
    internal fun parseExpire(header: String): Long? {
        val v = Regex("""(?:^|;)\s*expire\s*=\s*(\d+)""", RegexOption.IGNORE_CASE).find(header)
            ?.groupValues?.get(1)?.toLongOrNull()?.takeIf { it > 0 } ?: return null
        return if (v < 100_000_000_000L) v * 1000 else v // seconds (3x-ui) or already milliseconds
    }

    /** Whole days left until [expireMs]: 0 = ends today (less than a day left), null = already expired. */
    internal fun daysUntil(expireMs: Long, now: Long = System.currentTimeMillis()): Int? =
        if (expireMs <= now) null else ((expireMs - now) / 86_400_000L).toInt()

    /**
     * Days left of the subscription the selected server comes from (or of any subscription when none is selected),
     * null = unknown / unlimited / expired. Taken from the subscription header; the "…|⏳3D" tail in server names
     * is the fallback for subscriptions downloaded before the header was saved.
     */
    fun daysLeft(): Int? {
        val known = runCatching { JSONObject(MmkvManager.decodeSettingsString(K_SUB_EXPIRE, null) ?: "{}") }.getOrNull()
        val subs = MmkvManager.decodeSubscriptions()
        val selectedSub = MmkvManager.getSelectServer()?.let { MmkvManager.decodeServerConfig(it)?.subscriptionId }
        val ordered = subs.sortedByDescending { it.guid == selectedSub }
        for (sub in ordered) {
            val url = sub.subscription.url
            if (known == null || url.isBlank()) continue
            val key = listOf(url, runCatching { HttpUtil.toIdnUrl(url) }.getOrDefault(url)).firstOrNull { known.has(it) } ?: continue
            val expire = known.optLong(key, 0L)
            return if (expire > 0) daysUntil(expire) else null
        }
        return MmkvManager.decodeAllServerList().asSequence()
            .mapNotNull { MmkvManager.decodeServerConfig(it)?.remarks }
            .mapNotNull { Regex("⏳\\s*(\\d+)\\s*D").find(it)?.groupValues?.get(1)?.toIntOrNull() }
            .firstOrNull()
    }

    /** Reminder 3 days, 1 day and on the last day. Called by [PamirReminderWorker] every 6 hours. */
    fun checkExpiry(ctx: Context) {
        val d = daysLeft() ?: return
        if (d !in setOf(0, 1, 3)) return
        val key = "${System.currentTimeMillis() / 86_400_000L}:$d"
        if (MmkvManager.decodeSettingsString(K_REMIND_LAST, "") == key) return
        MmkvManager.encodeSettings(K_REMIND_LAST, key)
        val title = when (d) {
            0 -> "Подписка заканчивается сегодня"
            1 -> "Подписка закончится завтра"
            else -> "Подписка закончится через 3 дня"
        }
        Log.w(TAG, "expiry reminder d=$d")
        // Play build: information only — no «Продлить» and no call to pay outside Google Play; a tap opens the cabinet
        if (PamirBuild.PLAY) notify(ctx, title, "Срок ключа и устройства — в кабинете Mognu", EXTRA_RENEW, null, REMIND_ID)
        else notify(ctx, title, "Продлите заранее, чтобы VPN не отключился в неподходящий момент", EXTRA_RENEW, "Продлить", REMIND_ID)
    }

    // ---------- notifications ----------

    fun cancelAlert(ctx: Context) {
        runCatching { (ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager).cancel(ALERT_ID) }
    }

    /** Notification that opens the app with [extra]; news use their own [channel] so people can mute them separately. */
    internal fun notify(
        ctx: Context, title: String, text: String, extra: String, action: String?, id: Int = ALERT_ID,
        channel: String = CHANNEL, channelName: String = "Состояние подключения", channelDesc: String = "Обрыв VPN и проблемы с сервером",
    ) {
        if (Build.VERSION.SDK_INT >= 33 &&
            ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) return
        val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(
                NotificationChannel(channel, channelName, NotificationManager.IMPORTANCE_DEFAULT).apply {
                    description = channelDesc
                }
            )
        }
        val open = Intent(ctx, PamirHome::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .putExtra(extra, true)
        val pi = PendingIntent.getActivity(
            ctx, extra.hashCode(), open,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val b = NotificationCompat.Builder(ctx, channel)
            .setSmallIcon(R.drawable.ic_stat_name)
            .setColor(0xFFC8FF2E.toInt())
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(pi)
        if (action != null) b.addAction(0, action, pi)
        runCatching { nm.notify(id, b.build()) }
    }
}
