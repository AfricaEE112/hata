# Крок саней раз на секунду: летять, сиплять іскри, дзвенять; над гравцем — подарунок; за 16 кроків зникають.
execute as @e[type=minecraft:item_display,tag=hata.sleigh] at @s run tp @s ~8 ~ ~
execute at @e[type=minecraft:item_display,tag=hata.sleigh] run particle minecraft:end_rod ~-4 ~-1 ~ 2 0.4 0.4 0.02 30 force
execute at @e[type=minecraft:item_display,tag=hata.sleigh] run particle minecraft:snowflake ~-6 ~-1 ~ 3 0.5 0.5 0.02 30 force
execute at @e[type=minecraft:item_display,tag=hata.sleigh] run playsound minecraft:block.note_block.chime master @a[distance=..96] ~ ~ ~ 3 1.7
execute at @e[type=minecraft:item_display,tag=hata.sleigh] run playsound minecraft:block.note_block.bell master @a[distance=..96] ~ ~ ~ 2 1.2
scoreboard players add @e[type=minecraft:item_display,tag=hata.sleigh] hata.sl 1
execute at @e[type=minecraft:item_display,tag=hata.sleigh,scores={hata.sl=8}] run loot spawn ~ ~-2 ~ loot hata:gift
execute at @e[type=minecraft:item_display,tag=hata.sleigh,scores={hata.sl=8}] run particle minecraft:firework ~ ~-2 ~ 1 1 1 0.1 80 force
kill @e[type=minecraft:item_display,tag=hata.sleigh,scores={hata.sl=16..}]
execute if entity @e[type=minecraft:item_display,tag=hata.sleigh] run schedule function hata:sleigh_step 1s replace
