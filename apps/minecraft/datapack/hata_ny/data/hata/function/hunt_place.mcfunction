# Скриня лише на вільному місці й не на листі/воді; інакше цю схованку пропускаємо.
tag @s remove hata.hunt_new
execute unless block ~ ~ ~ #minecraft:replaceable run return run kill @s
execute if block ~ ~-1 ~ #minecraft:leaves run return run kill @s
execute unless block ~ ~-1 ~ #minecraft:replaceable unless block ~ ~-1 ~ minecraft:water run setblock ~ ~ ~ minecraft:chest{CustomName:{text:"Подарунок від Миколая",color:"red"},LootTable:"hata:gift"} replace
execute unless block ~ ~ ~ minecraft:chest run return run kill @s
tag @s add hata.hunt
particle minecraft:firework ~ ~1 ~ 0.3 0.5 0.3 0.05 20 force
