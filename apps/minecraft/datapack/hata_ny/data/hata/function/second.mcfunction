execute as @a[tag=!hata.seen] run function hata:welcome
execute as @a[tag=hata.seen,tag=!hata.decor] run function hata:decor_hint
execute as @a unless score @s hata.got matches 1 run scoreboard players enable @s podarunok
execute as @a[scores={podarunok=1..}] at @s run function hata:gift
advancement grant @a[scores={snizhky=100..}] only hata:ny/snowballs
schedule function hata:second 1s replace
