# Бібліотеки (Compose, Health Connect, WorkManager) приносять свої правила самі.
# SyncWorker WorkManager створює за назвою класу.
-keep class app.organism.SyncWorker { <init>(...); }
