# Хата: Новий рік. Подарунок — раз на добу (Хата скидає hata.got о 00:00), трігер podarunok вмикаємо тим, хто ще не брав.
scoreboard objectives add podarunok trigger
scoreboard objectives add hata.got dummy
schedule function hata:second 1s replace
# Сніжкова війна: скільки сніжок кинув кожен — у списку гравців (Tab)
scoreboard objectives add snizhky minecraft.used:minecraft.snowball {text:"❄ Сніжки",color:"aqua"}
scoreboard objectives setdisplay list snizhky
# Передбачення раз на добу (Хата скидає hata.wish опівночі), сани й схованки Миколая
scoreboard objectives add pobazhannia trigger
scoreboard objectives add hata.wish dummy
scoreboard objectives add hata.rnd dummy
scoreboard objectives add hata.sl dummy
