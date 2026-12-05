# Хата: Новий рік. Подарунок — раз на добу (Хата скидає hata.got о 00:00), трігер podarunok вмикаємо тим, хто ще не брав.
scoreboard objectives add podarunok trigger
scoreboard objectives add hata.got dummy
schedule function hata:second 1s replace
