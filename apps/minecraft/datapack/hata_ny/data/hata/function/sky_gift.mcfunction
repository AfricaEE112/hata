# Кличе Хата раз на 35–70 хв: «as @r at @s». Подарунок падає з неба біля випадкового гравця.
particle minecraft:firework ~ ~6 ~ 1.5 1 1.5 0.05 120 force
playsound minecraft:entity.firework_rocket.twinkle master @a[distance=..40] ~ ~ ~ 1 1
playsound minecraft:block.note_block.chime master @a[distance=..40] ~ ~ ~ 1 1.5
loot spawn ~ ~5 ~ loot hata:gift
tellraw @a [{text:"❄ Святий Миколай пролітав над ",color:"aqua"},{selector:"@s",color:"gold"},{text:" і загубив подарунок!",color:"aqua"}]
