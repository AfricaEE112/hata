package app.organism

import android.app.Application
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.roundToInt

// Кольори — схема «Чай» з панелі Хати
private object P {
    val bg = Color(0xFF161511); val bg2 = Color(0xFF1D1B16); val bg3 = Color(0xFF28251E)
    val line = Color(0xFF4D473D); val fg = Color(0xFFECE4D2); val mute = Color(0xFFA39A86)
    val acc = Color(0xFF7CC6B1); val acc2 = Color(0xFFE3C16F); val on = Color(0xFF14130F)
    val bad = Color(0xFFE07A5F)
}

private val Mono = FontFamily(Font(R.font.dejavu_mono, FontWeight.Normal), Font(R.font.dejavu_mono_bold, FontWeight.Bold))
private val Display = FontFamily(Font(R.font.inter_display_extrabold, FontWeight.ExtraBold))
private fun mono(s: TextUnit, w: FontWeight = FontWeight.Normal) = TextStyle(fontFamily = Mono, fontWeight = w, fontSize = s, lineHeight = s * 1.35f, color = P.fg)
private fun body(s: TextUnit = 15.sp, c: Color = P.fg) = TextStyle(fontSize = s, lineHeight = s * 1.42f, color = c)

data class UiState(
    val status: Int = HealthConnectClient.SDK_UNAVAILABLE,
    val wanted: Set<String> = emptySet(),
    val granted: Set<String> = emptySet(),
    val daysBack: Int = 30,
    val loading: Boolean = false,
    val report: Report? = null,
    val error: String? = null,
    val sync: SyncUi = SyncUi(),
)

/** Зв'язок з Хатою: адреса, стан відправки. */
data class SyncUi(
    val url: String = "",
    val configured: Boolean = false,
    val running: Boolean = false,
    val progress: String? = null,
    val lastOk: Long = 0,
    val lastDays: Int = 0,
    val error: String? = null,
)

class OrganismVM(app: Application) : AndroidViewModel(app) {
    val health = Health(app)
    private val prefs = Prefs(app)
    val state = MutableStateFlow(UiState(sync = syncUi()))

    private fun syncUi(running: Boolean = false, progress: String? = null) = SyncUi(
        url = prefs.url, configured = prefs.configured, running = running, progress = progress,
        lastOk = prefs.lastOk, lastDays = prefs.lastDays, error = prefs.lastError,
    )

    /** Адреса й ключ — з кнопки «Підключити телефон» у панелі або вписані вручну. */
    fun pair(url: String, key: String) {
        val u = url.trim().trimEnd('/')
        if (!(u.startsWith("http://") || u.startsWith("https://")) || key.isBlank()) {
            state.update { it.copy(sync = it.sync.copy(error = "Потрібні адреса Хати (http://… або https://…) і ключ")) }
            return
        }
        if (u != prefs.url) prefs.syncedDay = null       // нова Хата — надсилаємо історію заново
        prefs.url = u; prefs.key = key
        prefs.lastError = null
        Sync.schedule(getApplication())
        state.update { it.copy(sync = syncUi()) }
        sync()
    }

    fun sync() {
        if (state.value.sync.running) return
        viewModelScope.launch {
            state.update { it.copy(sync = syncUi(running = true, progress = "готуюсь…")) }
            runCatching {
                Sync.run(getApplication()) { i, n -> state.update { it.copy(sync = it.sync.copy(progress = "доба ${minOf(i + 1, n)} з $n")) } }
            }
            state.update { it.copy(sync = syncUi()) }
        }
    }

    fun refresh() = viewModelScope.launch {
        val st = health.status()
        if (st != HealthConnectClient.SDK_AVAILABLE) { state.update { it.copy(status = st) }; return@launch }
        runCatching {
            val wanted = health.wanted()
            val granted = health.granted()
            state.update { it.copy(status = st, wanted = wanted, granted = granted, error = null) }
            if (granted.isNotEmpty() && state.value.report == null) read()
            if (prefs.configured) Sync.schedule(getApplication())
            state.update { it.copy(sync = if (it.sync.running) it.sync else syncUi()) }
        }.onFailure { e -> state.update { it.copy(status = st, error = e.message) } }
    }

    fun setDays(n: Int) { state.update { it.copy(daysBack = n) }; read() }

    fun read() = viewModelScope.launch {
        state.update { it.copy(loading = true, error = null) }
        runCatching { health.read(state.value.daysBack) }
            .onSuccess { r -> state.update { it.copy(loading = false, report = r) } }
            .onFailure { e -> state.update { it.copy(loading = false, error = e.message) } }
    }
}

class MainActivity : ComponentActivity() {
    private val vm by lazy { androidx.lifecycle.ViewModelProvider(this)[OrganismVM::class.java] }

    private val askPermissions = registerForActivityResult(
        PermissionController.createRequestPermissionResultContract()
    ) { vm.refresh() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) handlePair(intent)
        setContent {
            val s by vm.state.collectAsStateWithLifecycle()
            Screen(
                s,
                onPermissions = { askPermissions.launch(s.wanted) },
                onPair = vm::pair,
                onSync = vm::sync,
                onRead = vm::read,
                onDays = vm::setDays,
                onInstall = {
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$HC_PACKAGE&url=healthconnect%3A%2F%2Fonboarding"))
                        .setPackage("com.android.vending"))
                },
                appName = ::appName,
            )
        }
    }

    override fun onResume() { super.onResume(); vm.refresh() }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handlePair(intent)
    }

    private fun handlePair(i: Intent?) {
        val u = i?.data ?: return
        if (u.scheme != "organism" || u.host != "pair") return
        val url = u.getQueryParameter("url").orEmpty()
        val key = u.getQueryParameter("key").orEmpty()
        vm.pair(url, key)
        android.widget.Toast.makeText(this, "Підключено до Хати: $url", android.widget.Toast.LENGTH_LONG).show()
    }

    @Suppress("DEPRECATION")
    private fun appName(pkg: String): String = runCatching {
        packageManager.getApplicationLabel(packageManager.getApplicationInfo(pkg, 0)).toString()
    }.getOrDefault(pkg)
}

@Composable
private fun Screen(
    s: UiState,
    onPermissions: () -> Unit,
    onPair: (String, String) -> Unit,
    onSync: () -> Unit,
    onRead: () -> Unit,
    onDays: (Int) -> Unit,
    onInstall: () -> Unit,
    appName: (String) -> String,
) {
    LazyColumn(
        Modifier.fillMaxSize().background(P.bg).systemBarsPadding().padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        contentPadding = PaddingValues(vertical = 16.dp),
    ) {
        item {
            Text("Організм", style = TextStyle(fontFamily = Display, fontWeight = FontWeight.ExtraBold, fontSize = 34.sp, letterSpacing = (-0.025).em, color = P.fg))
            Text("~/health \$ дані з Health Connect", style = mono(13.sp).copy(color = P.mute))
        }

        if (s.status != HealthConnectClient.SDK_AVAILABLE) {
            item {
                Card {
                    Text(
                        if (s.status == HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED) "Health Connect треба оновити."
                        else "Health Connect недоступний на цьому телефоні.",
                        style = body(),
                    )
                    if (s.status == HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED) Btn("оновити в Google Play", onInstall)
                }
            }
            return@LazyColumn
        }

        item { Permissions(s, onPermissions) }
        if (s.granted.isNotEmpty()) item { HataCard(s.sync, onPair, onSync) }

        if (s.granted.isNotEmpty()) item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                listOf(7, 30, 90).forEach { n -> Chip("$n днів", s.daysBack == n) { onDays(n) } }
                Spacer(Modifier.weight(1f))
                Btn(if (s.loading) "читаю…" else "оновити", onRead)
            }
        }

        s.error?.let { e -> item { Card { Text("Помилка: $e", style = body(14.sp, P.bad)) } } }

        val r = s.report ?: return@LazyColumn
        item { Summary(r) }
        item { Sources(r, appName) }
        if (r.errors.isNotEmpty()) item { Card { r.errors.forEach { Text(it, style = body(13.sp, P.bad)) } } }
        item { Text("ПО ДОБАХ", style = mono(12.sp, FontWeight.Bold).copy(color = P.mute)) }
        items(r.days, key = { it.date.toString() }) { DayRow(it) }
        item { Text("Прочитано ${r.readAt.atZone(java.time.ZoneId.systemDefault()).toLocalTime().format(HM)}. Тут — те, що бачить телефон; на Хаті — те саме, плюс історія.", style = body(12.sp, P.mute)) }
    }
}

@Composable
private fun Permissions(s: UiState, onPermissions: () -> Unit) {
    val missing = KINDS.filter { it.permission !in s.granted }
    val all = s.wanted.isNotEmpty() && s.wanted.all { it in s.granted }
    Card {
        Text("Дозволи", style = mono(14.sp, FontWeight.Bold))
        Text(
            when {
                all -> "Усе дозволено (${s.granted.size} із ${s.wanted.size})."
                s.granted.isEmpty() -> "Організм ще нічого не бачить. Дозволь читати дані — лише читання, нічого не змінює."
                else -> "Дозволено ${s.granted.count { it in s.wanted }} із ${s.wanted.size}. Без дозволу: ${missing.joinToString { it.name }.ifEmpty { "історія або фон" }}."
            },
            style = body(14.sp, if (all) P.mute else P.fg),
        )
        if (!all) Btn("дати дозволи", onPermissions)
    }
}

@Composable
private fun HataCard(s: SyncUi, onPair: (String, String) -> Unit, onSync: () -> Unit) {
    var manual by remember { mutableStateOf(false) }
    var url by remember(s.url) { mutableStateOf(s.url) }
    var key by remember { mutableStateOf("") }
    Card {
        Text("Хата", style = mono(14.sp, FontWeight.Bold))
        if (s.configured) {
            Stat("Адреса", s.url.removePrefix("https://").removePrefix("http://"))
            Stat("Надіслано", when {
                s.running -> s.progress ?: "надсилаю…"
                s.lastOk == 0L -> "ще ні"
                else -> "${ago(s.lastOk)} · діб: ${s.lastDays}"
            }, if (s.running) P.acc else P.fg)
            s.error?.let { if (!s.running) Text(it, style = body(13.sp, P.bad)) }
            Text("Телефон сам надсилає нове раз на кілька годин, коли є інтернет.", style = body(12.sp, P.mute))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Btn(if (s.running) "надсилаю…" else "надіслати зараз", onSync)
                Chip("змінити", false) { manual = !manual }
            }
        } else {
            Text("Відкрий на телефоні панель Хати → «6 організм» → «Підключити телефон». Або впиши адресу й ключ із тієї сторінки.", style = body(14.sp))
            s.error?.let { Text(it, style = body(13.sp, P.bad)) }
            if (!manual) Chip("вписати вручну", false) { manual = true }
        }
        if (manual) {
            Field("адреса, напр. https://hata.xxx.ts.net", url) { url = it }
            Field("ключ", key) { key = it }
            Btn("зберегти") { onPair(url, key); manual = false }
        }
    }
}

@Composable
private fun Field(hint: String, v: String, on: (String) -> Unit) {
    androidx.compose.foundation.text.BasicTextField(
        v, on, singleLine = true,
        textStyle = mono(14.sp),
        cursorBrush = androidx.compose.ui.graphics.SolidColor(P.acc),
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).background(P.bg).border(1.dp, P.line, RoundedCornerShape(8.dp)).padding(10.dp),
        decorationBox = { inner -> Box { if (v.isEmpty()) Text(hint, style = mono(13.sp).copy(color = P.mute)); inner() } },
    )
}

private fun ago(ms: Long): String {
    val m = (System.currentTimeMillis() - ms) / 60000
    return when {
        m < 2 -> "щойно"
        m < 60 -> "$m хв тому"
        m < 24 * 60 -> "${m / 60} год тому"
        else -> "${m / 1440} д тому"
    }
}

@Composable
private fun Summary(r: Report) {
    val sleep = r.days.mapNotNull { it.sleepMin }
    val steps = r.days.mapNotNull { it.steps }.filter { it > 0 }
    val rhr = r.days.mapNotNull { it.restingHr }
    val spo2 = r.days.mapNotNull { it.spo2 }
    val hrv = r.days.mapNotNull { it.hrvMs }
    val beds = r.days.mapNotNull { it.bedtime }
    Card {
        Text("Середнє за ${r.days.size} днів", style = mono(14.sp, FontWeight.Bold))
        Stat("Сон", if (sleep.isEmpty()) "—" else "${hm(sleep.average().roundToInt().toLong())} · ночей ${sleep.size}, < 7 год: ${sleep.count { it < 420 }}")
        Stat("Відбій", if (beds.isEmpty()) "—" else avgClock(beds))
        Stat("Кроки", if (steps.isEmpty()) "—" else "${num(steps.average().roundToInt().toLong())} · днів ${steps.size}")
        Stat("Пульс спокою", if (rhr.isEmpty()) "—" else "${rhr.average().roundToInt()} уд/хв")
        Stat("SpO₂", if (spo2.isEmpty()) "—" else "${"%.1f".format(Locale.ROOT, spo2.average())} %")
        Stat("HRV", if (hrv.isEmpty()) "—" else "${hrv.average().roundToInt()} мс")
        Stat("Тренування", "${r.days.sumOf { it.workouts }} · ${hm(r.days.sumOf { it.workoutMin })}")
    }
}

@Composable
private fun Sources(r: Report, appName: (String) -> String) {
    Card {
        Text("Що є в Health Connect", style = mono(14.sp, FontWeight.Bold))
        KINDS.forEach { k ->
            val n = r.counts[k.name]
            val from = r.sources[k.name]?.joinToString { appName(it) }
            Stat(k.name, when { n == null -> "немає дозволу"; n == 0 -> "порожньо"; else -> "$n записів · $from" }, if (n == 0 || n == null) P.mute else P.fg)
        }
    }
}

@Composable
private fun DayRow(d: Day) {
    val empty = d.sleepMin == null && (d.steps ?: 0) == 0L && d.restingHr == null
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(P.bg2).border(1.dp, P.bg3, RoundedCornerShape(10.dp)).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        Text(d.date.format(DAY).replaceFirstChar { it.uppercase() }, style = mono(13.sp, FontWeight.Bold).copy(color = if (d.date == LocalDate.now()) P.acc else P.fg))
        if (empty) { Text("немає даних", style = body(13.sp, P.mute)); return@Column }
        d.sleepMin?.let { m ->
            val stages = listOfNotNull(d.deepMin?.takeIf { it > 0 }?.let { "глиб. ${hm(it)}" }, d.lightMin?.takeIf { it > 0 }?.let { "легк. ${hm(it)}" },
                d.remMin?.takeIf { it > 0 }?.let { "REM ${hm(it)}" }, d.awakeMin?.takeIf { it > 0 }?.let { "проб. ${hm(it)}" })
            Text("сон ${hm(m)}  ${d.bedtime?.format(HM) ?: ""}–${d.wakeup?.format(HM) ?: ""}", style = body(14.sp, if (m < 420) P.acc2 else P.fg))
            if (stages.isNotEmpty()) Text(stages.joinToString(" · "), style = body(12.sp, P.mute))
        }
        val line = listOfNotNull(
            d.steps?.takeIf { it > 0 }?.let { "${num(it)} кроків" },
            d.distanceKm?.takeIf { it > 0.05 }?.let { "%.1f км".format(Locale.ROOT, it) },
            d.activeKcal?.takeIf { it > 1 }?.let { "${it.roundToInt()} ккал" },
        )
        if (line.isNotEmpty()) Text(line.joinToString(" · "), style = body(14.sp))
        val heart = listOfNotNull(
            d.restingHr?.let { "спокій $it" },
            d.hrAvg?.let { "сер. $it (${d.hrMin}–${d.hrMax})" },
            d.spo2?.let { "SpO₂ %.0f%%".format(Locale.ROOT, it) },
            d.hrvMs?.let { "HRV ${it.roundToInt()}" },
        )
        if (heart.isNotEmpty()) Text("♥ " + heart.joinToString(" · "), style = body(13.sp, P.mute))
        if (d.workouts > 0) Text("тренувань ${d.workouts} · ${hm(d.workoutMin)}", style = body(13.sp, P.acc))
    }
}

@Composable
private fun Card(content: @Composable ColumnScope.() -> Unit) = Column(
    Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(P.bg2).border(1.dp, P.line, RoundedCornerShape(12.dp)).padding(14.dp),
    verticalArrangement = Arrangement.spacedBy(8.dp),
    content = content,
)

@Composable
private fun Stat(k: String, v: String, c: Color = P.fg) = Row(Modifier.fillMaxWidth()) {
    Text(k, style = body(14.sp, P.mute), modifier = Modifier.weight(0.42f))
    Text(v, style = body(14.sp, c), modifier = Modifier.weight(0.58f))
}

@Composable
private fun Btn(label: String, onClick: () -> Unit) = Text(
    "[ $label ]",
    style = mono(14.sp, FontWeight.Bold).copy(color = P.on),
    modifier = Modifier.clip(RoundedCornerShape(8.dp)).background(P.acc).clickable(onClick = onClick).padding(horizontal = 12.dp, vertical = 8.dp),
)

@Composable
private fun Chip(label: String, on: Boolean, onClick: () -> Unit) = Text(
    label,
    style = mono(13.sp, if (on) FontWeight.Bold else FontWeight.Normal).copy(color = if (on) P.on else P.fg),
    modifier = Modifier.clip(RoundedCornerShape(8.dp)).background(if (on) P.acc2 else P.bg3).clickable(onClick = onClick).padding(horizontal = 10.dp, vertical = 6.dp),
)

private val HM = DateTimeFormatter.ofPattern("HH:mm")
private val DAY = DateTimeFormatter.ofPattern("EEE, d MMMM", Locale.forLanguageTag("uk"))
private fun hm(min: Long) = "${min / 60}:${"%02d".format(min % 60)}"
private fun num(n: Long) = "%,d".format(Locale.ROOT, n).replace(',', ' ')

/** Середній час відбою: після 18:00 рахуємо як «вчора», щоб 23:30 і 00:30 дали 00:00, а не 12:00. */
private fun avgClock(ts: List<LocalTime>): String {
    val mins = ts.map { val m = it.hour * 60 + it.minute; if (m >= 18 * 60) m - 24 * 60 else m }
    val avg = mins.average().roundToInt().let { (it + 24 * 60) % (24 * 60) }
    val spread = (mins.maxOrNull()!! - mins.minOrNull()!!)
    return "%02d:%02d · розкид %s".format(avg / 60, avg % 60, hm(spread.toLong()))
}
