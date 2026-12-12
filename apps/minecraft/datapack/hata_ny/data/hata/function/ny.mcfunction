# Опівночі 1 січня (кличе Хата через RCON разом із заголовком «З Новим роком!»).
execute at @a run function hata:fireworks
execute as @a at @s run playsound minecraft:ui.toast.challenge_complete master @s ~ ~ ~ 1 1
execute as @a at @s run particle minecraft:totem_of_undying ~ ~1 ~ 1 1 1 0.4 200 normal @s
schedule function hata:ny_more 2s replace
schedule function hata:ny_more2 4s replace
schedule function hata:ny_more3 6s replace
advancement grant @a only hata:ny/new_year
