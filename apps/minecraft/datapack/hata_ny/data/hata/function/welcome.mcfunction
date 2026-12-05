tellraw @s [{text:"❄ З прийдешніми святами! ",color:"aqua"},{text:"Щодня на тебе чекає подарунок — ",color:"white"},{text:"[забрати]",color:"gold",underlined:true,click_event:{action:"run_command",command:"/trigger podarunok"},hover_event:{action:"show_text",value:"/trigger podarunok"}}]
tag @s add hata.seen
