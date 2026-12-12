# Скриню відкрили (подарунок згенеровано). Зламану прибирає second.
execute if block ~ ~ ~ minecraft:chest run tellraw @a [{text:"🎁 ",color:"aqua"},{selector:"@p[distance=..8]",color:"gold"},{text:" знайшов подарунок Миколая!",color:"aqua"}]
execute if block ~ ~ ~ minecraft:chest run advancement grant @p[distance=..8] only hata:ny/hunt
execute if block ~ ~ ~ minecraft:chest run particle minecraft:totem_of_undying ~ ~1 ~ 0.3 0.5 0.3 0.3 40 force
kill @s
