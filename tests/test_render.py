from microcap_mcp.render import render_schematic

CIR = """[Main]
Version=12.00

[shapedef]
Name=Resistor
PolyOpen=3
PolyLine=0,0
PolyLine=24,-4
PolyLine=48,0

[shapedef]
Name=Ground
Line=0,0,12,0
Line=12,-8,12,8

[compdef]
Name=Resistor
Shape=Resistor
PinCnt=2
Pin="Plus",6,0
Pin="Minus",0,0

[compdef]
Name=Ground
Shape=Ground
PinCnt=1
Pin="PinA",0,0

[Circuit]

[Comp]
Name=Resistor
Px=200,200
Rot=1

[Attr]
ON=-16,18,PART
V=R1
Style=8192

[Attr]
ON=-16,32,RESISTANCE
V=100
Style=8192

[Comp]
Name=Ground
Px=200,300
Rot=7

[Wire]
Pxs=200,248,200,300

[Grid Text]
Text="1"
Px=160,220

[Schematic]
"""


def test_render_resistor_ground():
    data, info = render_schematic(CIR)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert info["components"] == 2 and info["wires"] == 1
    assert info["warnings"] == []
    assert info["size"][0] > 100 and info["size"][1] > 100


def test_render_bad_label_warns():
    _data, info = render_schematic(CIR, labels=[{"text": "x"}])
    assert info["warnings"]


def test_render_empty():
    try:
        render_schematic("[Main]\n")
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def _red_blobs(data):
    from collections import deque
    from io import BytesIO

    from PIL import Image
    px = Image.open(BytesIO(data)).convert("RGB")
    w, h = px.size
    red = [[px.getpixel((x, y))[0] > 200 and px.getpixel((x, y))[1] < 80
            and px.getpixel((x, y))[2] < 80 for x in range(w)] for y in range(h)]
    seen = [[False] * w for _ in range(h)]
    blobs = 0
    for y in range(h):
        for x in range(w):
            if red[y][x] and not seen[y][x]:
                blobs += 1
                q = deque([(y, x)])
                seen[y][x] = True
                while q:
                    cy, cx = q.popleft()
                    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < h and 0 <= nx < w and red[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True
                            q.append((ny, nx))
    return blobs


def test_junction_dots_only_at_t_and_degree2_pins():
    # (224,300): 3 wires -> dot. (248,200): Plus pin, 2 wires -> dot.
    # (200,300): Ground pin, 2 wires -> dot.
    # (248,300), (224,200): corner / single end -> no dot.
    cir = CIR.replace("Rot=1", "Rot=0").replace("""[Wire]
Pxs=200,248,200,300""", """[Wire]
Pxs=200,200,200,300
[Wire]
Pxs=248,200,248,300
[Wire]
Pxs=248,200,300,200
[Wire]
Pxs=200,300,224,300
[Wire]
Pxs=224,300,248,300
[Wire]
Pxs=224,200,224,300""")
    data, _info = render_schematic(cir, scale=2)
    assert _red_blobs(data) == 3
