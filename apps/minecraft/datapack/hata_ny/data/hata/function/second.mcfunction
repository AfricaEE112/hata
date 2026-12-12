execute as @a[tag=!hata.seen] run function hata:welcome
execute as @a[tag=hata.seen,tag=!hata.decor2] run function hata:decor_hint
execute as @a unless score @s hata.got matches 1 run scoreboard players enable @s podarunok
execute as @a[scores={podarunok=1..}] at @s run function hata:gift
advancement grant @a[scores={snizhky=100..}] only hata:ny/snowballs
execute as @a unless score @s hata.wish matches 1 run scoreboard players enable @s pobazhannia
execute as @a[scores={pobazhannia=1..}] run function hata:wish
execute at @e[type=minecraft:marker,tag=hata.hunt] if block ~ ~ ~ minecraft:chest if data block ~ ~ ~ LootTable run particle minecraft:end_rod ~ ~1.6 ~ 0.05 0.6 0.05 0.01 2 force
execute as @e[type=minecraft:marker,tag=hata.hunt] at @s unless block ~ ~ ~ minecraft:chest run kill @s
execute as @e[type=minecraft:marker,tag=hata.hunt] at @s if block ~ ~ ~ minecraft:chest unless data block ~ ~ ~ LootTable run function hata:hunt_found
schedule function hata:second 1s replace
