package com.v2ray.ang.pamir

import android.content.Context
import android.util.Log
import com.v2ray.ang.AngApplication
import com.v2ray.ang.dto.V2rayConfig
import com.v2ray.ang.handler.MmkvManager
import java.io.File
import java.io.RandomAccessFile

/**
 * «Без рекламы»: рекламные и следящие адреса (geosite:category-ads-all, список уже лежит в geosite.dat ядра)
 * уходят в отдельный выход-«чёрную дыру» adblock, а не в общий block — так их можно сосчитать.
 *
 * Не через общий block нарочно: для block-правил v2rayNG подменяет DNS на 127.0.0.1, и такие запросы до ядра не
 * доходят — считать было бы нечего. Здесь имя резолвится как обычно, ядро узнаёт адрес по SNI/HTTP (sniffing) и
 * отбрасывает соединение.
 *
 * Счётчик: ядро пишет журнал соединений в файл приложения (только пока функция включена); процесс ядра
 * (PamirWatch) каждые 10 секунд считает строки «… adblock]» и сразу очищает файл. Журнал не покидает телефон,
 * а копится не дольше 10 секунд. Два счёта: за текущее подключение (главный экран) и за всё время (Настройки).
 */
object PamirAds {
    const val K_ENABLED = "pamir_adblock"
    private const val K_TOTAL = "pamir_ads_total"
    private const val K_SESSION = "pamir_ads_session"
    const val TAG = "adblock"
    private const val LIST = "geosite:category-ads-all"

    /** Never in the Google Play build: store policy forbids VPN apps to interfere with other apps' ads. */
    fun enabled(): Boolean = !PamirBuild.PLAY && MmkvManager.decodeSettingsBool(K_ENABLED, false)

    fun setEnabled(on: Boolean) = MmkvManager.encodeSettings(K_ENABLED, on)

    private fun logFile(ctx: Context): File = File(ctx.filesDir, "pamir_access.log")

    /** Called by CoreConfigManager (patched in brand.py) for every core config it builds. */
    fun apply(config: V2rayConfig) {
        if (!enabled()) return
        runCatching {
            if (config.outbounds.none { it.tag == TAG }) {
                config.outbounds.add(V2rayConfig.OutboundBean(tag = TAG, protocol = "blackhole", mux = null))
            }
            val rules = config.routing.rules
            // after the core's own DNS rules (they carry an inboundTag), before every user rule
            val at = rules.indexOfFirst { it.inboundTag.isNullOrEmpty() }.let { if (it < 0) rules.size else it }
            rules.add(at, V2rayConfig.RoutingBean.RulesBean(domain = listOf(LIST), outboundTag = TAG))
            config.log.access = logFile(AngApplication.application).absolutePath
        }.onFailure { Log.w("Pamir", "adblock config: ${it.message}") }
    }

    /** Counts blocked connections written since the last call and empties the log. Daemon process. */
    fun collect(ctx: Context) {
        val f = logFile(ctx)
        if (!f.exists() || f.length() == 0L) return
        runCatching {
            var n = 0
            RandomAccessFile(f, "rw").use { raf ->
                f.forEachLine { if (it.contains("$TAG]")) n++ }
                raf.setLength(0)
            }
            if (n > 0) add(n)
        }.onFailure { Log.w("Pamir", "adblock count: ${it.message}") }
    }

    private fun add(n: Int) {
        MmkvManager.encodeSettings(K_TOTAL, MmkvManager.decodeSettingsLong(K_TOTAL, 0L) + n)
        MmkvManager.encodeSettings(K_SESSION, MmkvManager.decodeSettingsLong(K_SESSION, 0L) + n)
    }

    /** A new connection starts its own count. Daemon process, on core start. */
    fun startSession() = MmkvManager.encodeSettings(K_SESSION, 0L)

    fun total(): Long = MmkvManager.decodeSettingsLong(K_TOTAL, 0L)

    /** Blocked since the current connection started. */
    fun session(): Long = MmkvManager.decodeSettingsLong(K_SESSION, 0L)

    /** «1 284» — a space between thousands. */
    fun num(n: Long): String = String.format(java.util.Locale("ru"), "%,d", n).replace(',', ' ').replace('\u00A0', ' ')

    private fun form(n: Long, one: String, few: String, many: String): String {
        val m10 = n % 10; val m100 = n % 100
        return when {
            m10 == 1L && m100 != 11L -> one
            m10 in 2..4 && m100 !in 12..14 -> few
            else -> many
        }
    }

    /** «1 284 рекламы» — the number and the right word form. */
    fun phrase(n: Long): String = "${num(n)} ${form(n, "рекламу", "рекламы", "реклам")}"

    /** Words after the number on the home counter: «1 реклама съедена», «3 рекламы съедено», «127 реклам съедено». */
    fun eatenLabel(n: Long): String = form(n, "реклама съедена", "рекламы съедено", "реклам съедено")
}
