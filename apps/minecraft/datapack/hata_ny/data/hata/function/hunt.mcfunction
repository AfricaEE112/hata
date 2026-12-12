# Кличе Хата («as @r at @s»): Святий Миколай ховає до 6 подарунків на поверхні в радіусі ~45 блоків
# (16 спроб у випадкових місцях; над водою й на листі не ставить).
scoreboard players set #hunt hata.rnd 0
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
function hata:hunt_try
execute if score #hunt hata.rnd matches 1.. run tellraw @a [{text:"🎁 Святий Миколай сховав подарунки біля ",color:"aqua"},{selector:"@s",color:"gold"},{text:"! Шукайте скрині з вогником над ними.",color:"aqua"}]
execute if score #hunt hata.rnd matches 1.. run playsound minecraft:block.note_block.chime master @a ~ ~ ~ 1 1.8
