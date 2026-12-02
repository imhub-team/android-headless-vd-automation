import sys
from PIL import Image, ImageOps

src, dst = sys.argv[1], sys.argv[2]
im = Image.open(src).convert("L")
w, h = im.size
box = (int(w * 0.80), int(h * 0.50), w, int(h * 0.90))
crop = im.crop(box)
crop = crop.resize((crop.width * 4, crop.height * 4), Image.LANCZOS)
crop = ImageOps.autocontrast(crop)
crop = crop.point(lambda p: 255 if p > 140 else 0)
crop = ImageOps.invert(crop)
crop.save(dst)
print("ok", crop.size)