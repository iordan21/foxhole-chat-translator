"""Desenha o ícone do tradutor (icone.ico + icone.png). Rode de novo se quiser mudar."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

PASTA = Path(__file__).resolve().parent
T = 1024  # desenha grande e reduz, para ficar liso


def desenhar() -> Image.Image:
    img = Image.new("RGBA", (T, T), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # fundo: quadrado arredondado verde-oliva
    d.rounded_rectangle((40, 40, T - 40, T - 40), radius=200, fill=(62, 74, 46, 255))
    d.rounded_rectangle((40, 40, T - 40, T - 40), radius=200, outline=(38, 46, 28, 255), width=24)
    # balão de trás (claro) com 文
    d.rounded_rectangle((330, 150, 900, 560), radius=110, fill=(232, 226, 205, 255))
    d.polygon([(760, 540), (860, 540), (880, 680)], fill=(232, 226, 205, 255))
    # balão da frente (amarelo) com A
    d.rounded_rectangle((120, 400, 690, 820), radius=110, fill=(255, 196, 60, 255),
                        outline=(62, 74, 46, 255), width=26)
    d.polygon([(200, 800), (320, 800), (160, 940)], fill=(255, 196, 60, 255))
    d.line([(210, 812), (160, 940), (330, 812)], fill=(62, 74, 46, 255), width=26, joint="curve")
    d.rectangle((215, 790, 315, 806), fill=(255, 196, 60, 255))
    f_cjk = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 290)
    f_lat = ImageFont.truetype("C:/Windows/Fonts/seguibl.ttf", 330)
    d.text((660, 345), "文", font=f_cjk, fill=(62, 74, 46, 255), anchor="mm")
    d.text((405, 605), "A", font=f_lat, fill=(40, 40, 36, 255), anchor="mm")
    return img


if __name__ == "__main__":
    img = desenhar()
    img.resize((256, 256), Image.LANCZOS).save(PASTA / "icone.png")
    img.save(PASTA / "icone.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    # prévia lado a lado em vários tamanhos, para conferir se dá para ver pequeno
    previa = Image.new("RGBA", (256 + 128 + 64 + 32 + 16 + 60, 260), (30, 30, 30, 255))
    x = 5
    for s in (256, 128, 64, 32, 16):
        previa.paste(img.resize((s, s), Image.LANCZOS), (x, 260 - s - 2), img.resize((s, s), Image.LANCZOS))
        x += s + 10
    previa.save(PASTA / "icone_previa.png")
    print("ok")
