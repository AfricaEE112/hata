package app.organism

import android.content.Context
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.HealthConnectFeatures
import androidx.health.connect.client.aggregate.AggregateMetric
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
import androidx.health.connect.client.request.AggregateGroupByPeriodRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.Period
import java.time.ZoneId
import kotlin.reflect.KClass

const val HC_PACKAGE = "com.google.android.apps.healthdata"

/** Що читаємо: тип запису й людська назва (для списку дозволів і джерел). */
data class Kind(val name: String, val type: KClass<out Record>) {
    val permission: String get() = HealthPermission.getReadPermission(type)
}

val KINDS = listOf(
    Kind("Сон", SleepSessionRecord::class),
    Kind("Кроки", StepsRecord::class),
    Kind("Дистанція", DistanceRecord::class),
    Kind("Активні калорії", ActiveCaloriesBurnedRecord::class),
    Kind("Пульс", HeartRateRecord::class),
    Kind("Пульс спокою", RestingHeartRateRecord::class),
    Kind("Варіабельність пульсу (HRV)", HeartRateVariabilityRmssdRecord::class),
    Kind("Кисень у крові (SpO₂)", OxygenSaturationRecord::class),
    Kind("Тренування", ExerciseSessionRecord::class),
)

/** Одна доба. Сон належить до дня, коли прокинувся. Порожнє — null. */
data class Day(
    val date: LocalDate,
    var steps: Long? = null,
    var distanceKm: Double? = null,
    var activeKcal: Double? = null,
    var hrAvg: Long? = null,
    var hrMin: Long? = null,
    var hrMax: Long? = null,
    var restingHr: Long? = null,
    var sleepMin: Long? = null,
    var deepMin: Long? = null,
    var lightMin: Long? = null,
    var remMin: Long? = null,
    var awakeMin: Long? = null,
    var bedtime: LocalTime? = null,
    var wakeup: LocalTime? = null,
    var spo2: Double? = null,
    var hrvMs: Double? = null,
    var workouts: Int = 0,
    var workoutMin: Long = 0,
)

/** Що вдалося прочитати: доби, хто писав кожен тип, скільки записів, помилки. */
data class Report(
    val days: List<Day>,
    val sources: Map<String, Set<String>>,
    val counts: Map<String, Int>,
    val errors: List<String>,
    val readAt: Instant = Instant.now(),
)

class Health(private val ctx: Context) {

    fun status(): Int = HealthConnectClient.getSdkStatus(ctx, HC_PACKAGE)

    private val client by lazy { HealthConnectClient.getOrCreate(ctx) }

    /** Дозволи, які варто просити: типи даних + історія й фон, якщо телефон їх уміє. */
    fun wanted(): Set<String> {
        val s = KINDS.map { it.permission }.toMutableSet()
        val f = client.features
        if (f.getFeatureStatus(HealthConnectFeatures.FEATURE_READ_HEALTH_DATA_HISTORY) == HealthConnectFeatures.FEATURE_STATUS_AVAILABLE)
            s += HealthPermission.PERMISSION_READ_HEALTH_DATA_HISTORY
        if (f.getFeatureStatus(HealthConnectFeatures.FEATURE_READ_HEALTH_DATA_IN_BACKGROUND) == HealthConnectFeatures.FEATURE_STATUS_AVAILABLE)
            s += HealthPermission.PERMISSION_READ_HEALTH_DATA_IN_BACKGROUND
        return s
    }

    suspend fun granted(): Set<String> = client.permissionController.getGrantedPermissions()

    suspend fun read(daysBack: Int): Report {
        val zone = ZoneId.systemDefault()
        val today = LocalDate.now(zone)
        val first = today.minusDays(daysBack.toLong() - 1)
        val days = (0 until daysBack).associate { first.plusDays(it.toLong()).let { d -> d to Day(d) } }
        val sources = mutableMapOf<String, MutableSet<String>>()
        val counts = mutableMapOf<String, Int>()
        val errors = mutableListOf<String>()
        val ok = granted()
        fun has(t: KClass<out Record>) = HealthPermission.getReadPermission(t) in ok
        fun src(name: String, pkg: String) { sources.getOrPut(name) { mutableSetOf() } += pkg }
        fun count(name: String, n: Int) { counts[name] = (counts[name] ?: 0) + n }

        val from = first.atStartOfDay(zone).toInstant()
        val to = Instant.now()

        // Кроки, дистанція, калорії, пульс, пульс спокою — готові підсумки по добах від Health Connect
        val metrics = buildSet<AggregateMetric<*>> {
            if (has(StepsRecord::class)) add(StepsRecord.COUNT_TOTAL)
            if (has(DistanceRecord::class)) add(DistanceRecord.DISTANCE_TOTAL)
            if (has(ActiveCaloriesBurnedRecord::class)) add(ActiveCaloriesBurnedRecord.ACTIVE_CALORIES_TOTAL)
            if (has(HeartRateRecord::class)) { add(HeartRateRecord.BPM_AVG); add(HeartRateRecord.BPM_MIN); add(HeartRateRecord.BPM_MAX) }
            if (has(RestingHeartRateRecord::class)) add(RestingHeartRateRecord.BPM_AVG)
        }
        if (metrics.isNotEmpty()) runCatching {
            val groups = client.aggregateGroupByPeriod(
                AggregateGroupByPeriodRequest(
                    metrics = metrics,
                    timeRangeFilter = TimeRangeFilter.between(first.atStartOfDay(), today.plusDays(1).atStartOfDay()),
                    timeRangeSlicer = Period.ofDays(1),
                )
            )
            for (g in groups) {
                val d = days[g.startTime.toLocalDate()] ?: continue
                val r = g.result
                d.steps = r[StepsRecord.COUNT_TOTAL]
                d.distanceKm = r[DistanceRecord.DISTANCE_TOTAL]?.inKilometers
                d.activeKcal = r[ActiveCaloriesBurnedRecord.ACTIVE_CALORIES_TOTAL]?.inKilocalories
                d.hrAvg = r[HeartRateRecord.BPM_AVG]
                d.hrMin = r[HeartRateRecord.BPM_MIN]
                d.hrMax = r[HeartRateRecord.BPM_MAX]
                d.restingHr = r[RestingHeartRateRecord.BPM_AVG]
                r.dataOrigins.forEach { src("Підсумки по добах", it.packageName) }
            }
        }.onFailure { errors += "Підсумки: ${it.message}" }

        // Сирі записи: сон, SpO₂, HRV, тренування, а також лічильник записів кожного типу
        val time = TimeRangeFilter.between(from, to)
        // сон шукаємо з запасом на добу назад: ніч перед першим днем закінчується вже в ньому
        val sleepTime = TimeRangeFilter.between(from.minus(Duration.ofHours(18)), to)

        for (k in KINDS) {
            if (!has(k.type)) continue
            runCatching {
                val recs = readAll(k.type, if (k.type == SleepSessionRecord::class) sleepTime else time)
                count(k.name, recs.size)
                recs.forEach { src(k.name, it.metadata.dataOrigin.packageName) }
                when (k.type) {
                    SleepSessionRecord::class -> sleep(recs.filterIsInstance<SleepSessionRecord>(), days, zone)
                    OxygenSaturationRecord::class -> avgByDay(recs.filterIsInstance<OxygenSaturationRecord>(), days, zone,
                        { it.time }, { it.percentage.value }) { d, v -> d.spo2 = v }
                    HeartRateVariabilityRmssdRecord::class -> avgByDay(recs.filterIsInstance<HeartRateVariabilityRmssdRecord>(), days, zone,
                        { it.time }, { it.heartRateVariabilityMillis }) { d, v -> d.hrvMs = v }
                    ExerciseSessionRecord::class -> for (e in recs.filterIsInstance<ExerciseSessionRecord>()) {
                        val d = days[e.startTime.atZone(zone).toLocalDate()] ?: continue
                        d.workouts++
                        d.workoutMin += Duration.between(e.startTime, e.endTime).toMinutes()
                    }
                    else -> {}
                }
            }.onFailure { errors += "${k.name}: ${it.message}" }
        }

        return Report(days.values.sortedByDescending { it.date }, sources, counts, errors)
    }

    @Suppress("UNCHECKED_CAST")
    private suspend fun readAll(kind: KClass<out Record>, range: TimeRangeFilter): List<Record> {
        val type = kind as KClass<Record>
        val out = mutableListOf<Record>()
        var token: String? = null
        do {
            val resp = client.readRecords(ReadRecordsRequest(recordType = type, timeRangeFilter = range, pageToken = token))
            out += resp.records
            token = resp.pageToken
        } while (!token.isNullOrEmpty() && out.size < 200_000)
        return out
    }

    private fun sleep(recs: List<SleepSessionRecord>, days: Map<LocalDate, Day>, zone: ZoneId) {
        // кілька сесій за ніч (прокинувся й заснув знову) — сумуємо; найдовша задає час відбою
        for (s in recs.sortedBy { it.startTime }) {
            val d = days[s.endTime.atZone(zone).toLocalDate()] ?: continue
            val total = Duration.between(s.startTime, s.endTime).toMinutes()
            var deep = 0L; var light = 0L; var rem = 0L; var awake = 0L
            for (st in s.stages) {
                val m = Duration.between(st.startTime, st.endTime).toMinutes()
                when (st.stage) {
                    SleepSessionRecord.STAGE_TYPE_DEEP -> deep += m
                    SleepSessionRecord.STAGE_TYPE_LIGHT, SleepSessionRecord.STAGE_TYPE_SLEEPING -> light += m
                    SleepSessionRecord.STAGE_TYPE_REM -> rem += m
                    SleepSessionRecord.STAGE_TYPE_AWAKE, SleepSessionRecord.STAGE_TYPE_AWAKE_IN_BED,
                    SleepSessionRecord.STAGE_TYPE_OUT_OF_BED -> awake += m
                }
            }
            val asleep = if (s.stages.isEmpty()) total else total - awake
            val longest = (d.sleepMin ?: 0) < asleep
            d.sleepMin = (d.sleepMin ?: 0) + asleep
            d.deepMin = (d.deepMin ?: 0) + deep
            d.lightMin = (d.lightMin ?: 0) + light
            d.remMin = (d.remMin ?: 0) + rem
            d.awakeMin = (d.awakeMin ?: 0) + awake
            if (longest || d.bedtime == null) d.bedtime = s.startTime.atZone(zone).toLocalTime()
            d.wakeup = s.endTime.atZone(zone).toLocalTime()
        }
    }

    private fun <T> avgByDay(
        recs: List<T>, days: Map<LocalDate, Day>, zone: ZoneId,
        at: (T) -> Instant, value: (T) -> Double, set: (Day, Double) -> Unit,
    ) {
        recs.groupBy { at(it).atZone(zone).toLocalDate() }.forEach { (date, list) ->
            days[date]?.let { set(it, list.map(value).average()) }
        }
    }
}
