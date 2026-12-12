execute if score #hunt hata.rnd matches 6.. run return 0
execute store result storage hata:hunt x int 1 run random value -45..45
execute store result storage hata:hunt z int 1 run random value -45..45
function hata:hunt_spot with storage hata:hunt
