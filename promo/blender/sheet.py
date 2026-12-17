import sys
from PIL import Image
d, out = sys.argv[1], sys.argv[2]; fr = [int(x) for x in sys.argv[3:]]
s = Image.new('RGB', (1280, 268 * ((len(fr) + 1) // 2)))
for i, f in enumerate(fr):
    s.paste(Image.open(f'{d}/f_{f:04d}.png').convert('RGB').resize((640, 268)), ((i % 2) * 640, (i // 2) * 268))
s.save(out)
