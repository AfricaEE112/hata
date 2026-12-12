# Кличе Хата («as @r at @s»): Святий Миколай ховає 6 подарунків на поверхні в радіусі 20–60 блоків.
summon minecraft:marker ~ ~ ~ {Tags:["hata.hunt_new"]}
summon minecraft:marker ~ ~ ~ {Tags:["hata.hunt_new"]}
summon minecraft:marker ~ ~ ~ {Tags:["hata.hunt_new"]}
summon minecraft:marker ~ ~ ~ {Tags:["hata.hunt_new"]}
summon minecraft:marker ~ ~ ~ {Tags:["hata.hunt_new"]}
summon minecraft:marker ~ ~ ~ {Tags:["hata.hunt_new"]}
spreadplayers ~ ~ 16 60 false @e[type=minecraft:marker,tag=hata.hunt_new]
execute as @e[type=minecraft:marker,tag=hata.hunt_new] at @s run function hata:hunt_place
tellraw @a [{text:"🎁 Святий Миколай сховав подарунки біля ",color:"aqua"},{selector:"@s",color:"gold"},{text:"! Шукайте скрині з вогником над ними.",color:"aqua"}]
playsound minecraft:block.note_block.chime master @a ~ ~ ~ 1 1.8
