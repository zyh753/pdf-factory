"""Generate a 20-page scanned fixture with known content for local acceptance."""
from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont


def sample(destination):
    topics = ["电阻分压", "节点电流方程", "反相器真值表", "数字逻辑反相器", "NMOS 共源级"]
    font = ImageFont.truetype("C:/Windows/Fonts/simsun.ttc", 26)
    with pymupdf.open() as book:
        for i in range(20):
            image = Image.new("RGB", (740, 780), "white")
            draw = ImageDraw.Draw(image)
            topic = i % len(topics)
            draw.text((45, 45), f"练习 {i+1}   {topics[topic]}", fill="black",font=font)
            def label(x,y,text):
                draw.text((x,y),text,font=font,fill="black")
            def line(*points):
                draw.line(points,fill="black",width=3)
            if topic == 0:
                label(45,130,"两个相同电阻串联接在理想电压源两端。")
                label(45,184,"求中点相对地的电压，说明负载的影响。")
            elif topic == 1:
                label(45,130,"给定电阻 R 和电容 C，写出节点方程。")
                label(70,220,"i(t) = C · dv(t)/dt + v(t)/R")
            elif topic == 2:
                for x in (70,250,430): line((x,150),(x,330))
                for y in (150,210,270,330): line((70,y),(430,y))
                for y,a,b in [(160,"输入 A","输出 Y"),(220,"0","1"),(280,"1","0")]:
                    label(95,y,a)
                    label(275,y,b)
            elif topic == 3:
                label(60,180,"A")
                line((100,200),(200,200))
                line((200,140),(200,260),(300,200),(200,140))
                draw.ellipse((300,192,316,208),outline="black",width=3)
                line((316,200),(420,200))
                label(430,180,"Y")
            else:
                label(295,100,"VDD")
                line((320,140),(320,170))
                draw.rectangle((308,170,332,225),outline="black",width=3)
                label(345,180,"RD")
                line((320,225),(320,278),(280,278),(280,338),(320,338),(320,390))
                line((268,280),(268,336))
                line((155,308),(268,308))
                label(70,288,"Vin")
                line((320,250),(415,250))
                label(420,233,"Vout")
                draw.ellipse((316,246,324,254),fill="black")
                for y,w in [(390,25),(399,16),(408,7)]: line((320-w,y),(320+w,y))
            label(60,700,f"原始测试页 {i+1}")
            buffer = BytesIO()
            image.save(buffer,"PNG")
            page = book.new_page(width=370,height=390)
            page.insert_image(page.rect,stream=buffer.getvalue())
        destination.parent.mkdir(exist_ok=True,parents=True)
        book.save(destination)


if __name__ == "__main__":
    sample(Path("input/factory-20-synthetic.pdf"))
