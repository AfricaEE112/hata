# На поверхні: місце вільне, під ним — твердий блок (не вода, не листя).
execute unless block ~ ~ ~ #minecraft:replaceable run return 0
execute if block ~ ~ ~ minecraft:water run return 0
execute if block ~ ~-1 ~ #minecraft:replaceable run return 0
execute if block ~ ~-1 ~ #minecraft:leaves run return 0
execute if entity @e[type=minecraft:marker,tag=hata.hunt,distance=..6] run return 0
setblock ~ ~ ~ minecraft:chest{CustomName:{text:"Подарунок від Миколая",color:"red"},LootTable:"hata:gift"} replace
execute unless block ~ ~ ~ minecraft:chest run return 0
summon minecraft:marker ~ ~ ~ {Tags:["hata.hunt"]}
scoreboard players add #hunt hata.rnd 1
particle minecraft:firework ~ ~1 ~ 0.3 0.5 0.3 0.05 20 force
