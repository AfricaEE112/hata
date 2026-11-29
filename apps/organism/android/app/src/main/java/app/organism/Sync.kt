package app.organism

import android.content.Context
import android.os.Build
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ActiveCaloriesBurnedRecord
import androidx.health.connect.client.records.DistanceRecord
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.HeartRateVariabilityRmssdRecord
import androidx.health.connect.client.records.OxygenSaturationRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.util.concurrent.TimeUnit
import kotlin.reflect.KClass

/** Адреса Хати, ключ і стан відправки. */
class Prefs(ctx: Context) {
    private val p = ctx.getSharedPreferences("organism", Context.MODE_PRIVATE)
    var url: String get() = p.getString("url", "") ?: ""; set(v) = p.edit().putString("url", v.trim().trimEnd('/')).apply()
    var key: String get() = p.getString("key", "") ?: ""; set(v) = p.edit().putString("key", v.trim()).apply()
    var syncedDay: String? get() = p.getString("syncedDay", null); set(v) = p.edit().putString("syncedDay", v).apply()
    var lastOk: Long get() = p.getLong("lastOk", 0); set(v) = p.edit().putLong("lastOk", v).apply()
    var lastError: String? get() = p.getString("lastError", null); set(v) = p.edit().putString("lastError", v).apply()
    var lastDays: Int get() = p.getInt("lastDays", 0); set(v) = p.edit().putInt("lastDays", v).apply()
    val configured get() = url.isNotEmpty() && key.isNotEmpty()
}

/** Вид запису для сервера (k у пакеті) ↔ тип Health Connect. */
private val SYNC_KINDS: List<Pair<String, KClass<out Record>>> = listOf(
    "sleep" to SleepSessionRecord::class,
    "steps" to StepsRecord::class,
    "distance" to DistanceRecord::class,
    "kcal" to ActiveCaloriesBurnedRecord::class,
    "hr" to HeartRateRecord::class,
    "rhr" to RestingHeartRateRecord::class,
    "spo2" to OxygenSaturationRecord::class,
    "hrv" to HeartRateVariabilityRmssdRecord::class,
    "exercise" to ExerciseSessionRecord::class,
)

class SyncError(msg: String, val retry: Boolean = true) : Exception(msg)

object Sync {
    const val WORK = "organism-sync"

    /**
     * Надсилає на Хату доби від останньої надісланої (з запасом 2 доби — Mi Fitness досинхронізовує пізніше)
     * до сьогодні. Уперше — історію: 90 днів, якщо є дозвіл на історію, інакше 30.
     * Кожна доба — окремий запит: сервер замінює все, що лежить у цьому вікні.
     */
    suspend fun run(ctx: Context, progress: (Int, Int) -> Unit = { _, _ -> }): Int {
        val prefs = Prefs(ctx)
        if (!prefs.configured) throw SyncError("Телефон ще не підключено до Хати", retry = false)
        if (HealthConnectClient.getSdkStatus(ctx, HC_PACKAGE) != HealthConnectClient.SDK_AVAILABLE)
            throw SyncError("Health Connect недоступний", retry = false)
        val client = HealthConnectClient.getOrCreate(ctx)
        val granted = client.permissionController.getGrantedPermissions()
        val kinds = SYNC_KINDS.filter { HealthPermission.getReadPermission(it.second) in granted }
        if (kinds.isEmpty()) throw SyncError("Немає дозволів Health Connect", retry = false)

        val zone = ZoneId.systemDefault()
        val today = LocalDate.now(zone)
        val history = HealthPermission.PERMISSION_READ_HEALTH_DATA_HISTORY in granted
        val first = prefs.syncedDay?.let { runCatching { LocalDate.parse(it).minusDays(2) }.getOrNull() }
            ?: today.minusDays(if (history) 89 else 29)
        val days = generateSequence(first) { it.plusDays(1) }.takeWhile { !it.isAfter(today) }.toList()

        try {
            days.forEachIndexed { i, day ->
                progress(i, days.size)
                val from = day.atStartOfDay(zone).toInstant()
                val to = minOf(day.plusDays(1).atStartOfDay(zone).toInstant(), Instant.now())
                val records = JSONArray()
                val seen = HashSet<String>()
                for ((k, type) in kinds) {
                    for (r in readAll(client, type, TimeRangeFilter.between(from, to))) {
                        if (seen.add(k + r.metadata.id)) toJson(k, r)?.let(records::put)
                    }
                }
                val body = JSONObject()
                    .put("device", "${Build.MANUFACTURER} ${Build.MODEL}")
                    .put("app", BuildConfig.VERSION_NAME)
                    .put("from", from.toEpochMilli())
                    .put("to", to.toEpochMilli())
                    .put("kinds", JSONArray(kinds.map { it.first }))
                    .put("records", records)
                post(prefs, body)
                prefs.syncedDay = day.toString()
            }
        } catch (e: SyncError) {
            prefs.lastError = e.message; throw e
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            prefs.lastError = e.message ?: e.javaClass.simpleName; throw SyncError(prefs.lastError!!)
        }
        progress(days.size, days.size)
        prefs.lastOk = System.currentTimeMillis()
        prefs.lastError = null
        prefs.lastDays = days.size
        return days.size
    }

    /** Щоденна відправка у фоні: раз на 6 год, коли є мережа (WorkManager сам вибирає момент). */
    fun schedule(ctx: Context) {
        val req = PeriodicWorkRequestBuilder<SyncWorker>(6, TimeUnit.HOURS)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build()
        WorkManager.getInstance(ctx).enqueueUniquePeriodicWork(WORK, ExistingPeriodicWorkPolicy.KEEP, req)
    }

    @Suppress("UNCHECKED_CAST")
    private suspend fun readAll(client: HealthConnectClient, kind: KClass<out Record>, range: TimeRangeFilter): List<Record> {
        val type = kind as KClass<Record>
        val out = mutableListOf<Record>()
        var token: String? = null
        do {
            val resp = client.readRecords(ReadRecordsRequest(recordType = type, timeRangeFilter = range, pageToken = token))
            out += resp.records
            token = resp.pageToken
        } while (!token.isNullOrEmpty() && out.size < 50_000)
        return out
    }

    private fun toJson(k: String, r: Record): JSONObject? {
        val o = JSONObject().put("k", k).put("id", r.metadata.id).put("src", r.metadata.dataOrigin.packageName)
        fun span(s: Instant, e: Instant) = o.put("s", s.toEpochMilli()).put("e", e.toEpochMilli())
        when (r) {
            is SleepSessionRecord -> {
                span(r.startTime, r.endTime)
                o.put("stages", JSONArray(r.stages.map { JSONArray(listOf(it.startTime.toEpochMilli(), it.endTime.toEpochMilli(), it.stage)) }))
            }
            is StepsRecord -> span(r.startTime, r.endTime).put("v", r.count)
            is DistanceRecord -> span(r.startTime, r.endTime).put("v", r.distance.inMeters)
            is ActiveCaloriesBurnedRecord -> span(r.startTime, r.endTime).put("v", r.energy.inKilocalories)
            is HeartRateRecord -> {
                if (r.samples.isEmpty()) return null
                span(r.startTime, r.endTime)
                o.put("samples", JSONArray(r.samples.map { JSONArray(listOf(it.time.toEpochMilli(), it.beatsPerMinute)) }))
            }
            is RestingHeartRateRecord -> o.put("s", r.time.toEpochMilli()).put("v", r.beatsPerMinute)
            is OxygenSaturationRecord -> o.put("s", r.time.toEpochMilli()).put("v", r.percentage.value)
            is HeartRateVariabilityRmssdRecord -> o.put("s", r.time.toEpochMilli()).put("v", r.heartRateVariabilityMillis)
            is ExerciseSessionRecord -> span(r.startTime, r.endTime).put("type", r.exerciseType).put("title", r.title ?: "")
            else -> return null
        }
        return o
    }

    private suspend fun post(prefs: Prefs, body: JSONObject) = withContext(Dispatchers.IO) {
        val c = URL(prefs.url + "/api/organism/ingest").openConnection() as HttpURLConnection
        try {
            c.requestMethod = "POST"
            c.connectTimeout = 15_000
            c.readTimeout = 30_000
            c.doOutput = true
            c.setRequestProperty("Content-Type", "application/json")
            c.setRequestProperty("X-Hata-Key", prefs.key)
            c.outputStream.use { it.write(body.toString().toByteArray()) }
            when (val code = c.responseCode) {
                in 200..299 -> Unit
                401 -> throw SyncError("Хата не прийняла ключ — підключи телефон знову", retry = false)
                400 -> throw SyncError("Хата відкинула пакет: " + (c.errorStream?.bufferedReader()?.readText() ?: ""), retry = false)
                404 -> throw SyncError("На Хаті ще немає «Організму» — онови Хату", retry = false)
                else -> throw SyncError("Хата відповіла $code")
            }
        } catch (e: java.io.IOException) {
            throw SyncError("Немає зв’язку з Хатою (${e.javaClass.simpleName})")
        } finally {
            c.disconnect()
        }
    }
}

class SyncWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result = try {
        Sync.run(applicationContext)
        Result.success()
    } catch (e: SyncError) {
        if (e.retry && runAttemptCount < 3) Result.retry() else Result.failure()
    } catch (e: Exception) {
        Result.retry()
    }
}
