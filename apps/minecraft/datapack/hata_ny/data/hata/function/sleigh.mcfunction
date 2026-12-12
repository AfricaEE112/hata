# Кличе Хата («as @r at @s»): сани Святого Миколая пролітають над гравцем (16 с, 8 блоків/с) і скидають подарунок.
summon minecraft:item_display ~-64 ~28 ~ {Tags:["hata.sleigh"],teleport_duration:20,billboard:"vertical",view_range:4f,brightness:{sky:15,block:15},item_display:"fixed",item:{id:"minecraft:stick",count:1,components:{"minecraft:item_model":"hata:sleigh"}},transformation:{left_rotation:[0f,0f,0f,1f],right_rotation:[0f,0f,0f,1f],translation:[0f,0f,0f],scale:[9f,9f,9f]}}
scoreboard players set @e[type=minecraft:item_display,tag=hata.sleigh] hata.sl 0
tellraw @a [{text:"🦌 Дивіться в небо! Святий Миколай летить над ",color:"aqua"},{selector:"@s",color:"gold"},{text:"!",color:"aqua"}]
schedule function hata:sleigh_step 1s replace
