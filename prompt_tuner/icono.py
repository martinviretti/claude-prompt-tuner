"""Icono de bandeja dibujado con Pillow (sin archivos de imagen)."""
from PIL import Image, ImageDraw


def imagen_icono(tam: int = 64) -> Image.Image:
    img = Image.new("RGBA", (tam, tam), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = tam // 5
    d.rounded_rectangle((2, 2, tam - 3, tam - 3), radius=r, fill=(31, 33, 39, 255))
    # Tres barras de "ecualizador": afinar.
    ancho = tam // 9
    base = tam - tam // 4
    alturas = (0.38, 0.62, 0.48)
    x = tam // 2 - int(ancho * 2.5)
    for i, h in enumerate(alturas):
        x0 = x + i * ancho * 2
        y0 = base - int((tam * 0.6) * h)
        color = (224, 169, 92, 255) if i == 1 else (235, 232, 226, 255)
        d.rounded_rectangle((x0, y0, x0 + ancho, base), radius=ancho // 2, fill=color)
    return img
