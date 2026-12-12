loot give @s loot hata:gift
advancement grant @s only hata:ny/gift
scoreboard players set @s hata.got 1
scoreboard players set @s podarunok 0
playsound minecraft:entity.player.levelup player @s ~ ~ ~ 1 1.5
particle minecraft:totem_of_undying ~ ~1 ~ 0.4 0.8 0.4 0.3 60 normal @s
title @s actionbar {text:"★ Подарунок від Святого Миколая! ★",color:"gold"}
tellraw @s {text:"Наступний подарунок — завтра після опівночі.",color:"gray"}
