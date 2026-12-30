"""Generate the original artwork, sample assets and two-sheet .mym fixture.

Run from the repository root:
    python tests/sheet_studio_sample_generator.py

Everything is drawn here from geometric primitives; no third-party artwork,
characters, fonts files or network resources are used.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import random
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "web" / "sheet-studio" / "sample"
ASSETS = SAMPLE / "assets"
for folder in (SAMPLE, ASSETS):
    folder.mkdir(parents=True, exist_ok=True)

W, H = 720, 1141
NOW = "2026-12-29T00:00:00Z"


def gradient(top, bottom, height=H, width=W):
    a = np.array(top, dtype=np.float32)
    b = np.array(bottom, dtype=np.float32)
    t = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
    arr = a[None, None, :] * (1 - t) + b[None, None, :] * t
    arr = np.broadcast_to(arr, (height, width, 3)).copy()
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").convert("RGBA")


def glow(draw, cx, cy, radius, color, layers=5):
    for k in range(layers, 0, -1):
        r = int(radius * (1 + k * 0.35))
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*color, int(36 / k)))


def stars(draw, rng, count, max_y, color=(255, 244, 200)):
    for _ in range(count):
        x = rng.randint(14, W - 14)
        y = rng.randint(14, max_y)
        r = rng.choice([1, 1, 2, 2, 3])
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(*color, rng.randint(120, 230)))


def save_art(name, image):
    path = ASSETS / f"art-{name}.jpg"
    image.convert("RGB").save(path, "JPEG", quality=88, optimize=True, progressive=True)
    return path


def moon_garden():
    rng = random.Random(11)
    img = gradient((5, 20, 46), (17, 86, 91))
    d = ImageDraw.Draw(img, "RGBA")
    stars(d, rng, 95, 620)
    glow(d, 520, 220, 96, (255, 225, 150))
    d.ellipse((427, 127, 613, 313), fill=(255, 231, 166, 255))
    for cx, cy, r, a in [(475, 190, 16, 70), (550, 260, 23, 55), (522, 164, 8, 80), (467, 268, 10, 65)]:
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(203, 158, 88, a))
    d.ellipse((150, 705, 900, 1320), fill=(14, 67, 70, 255))
    d.ellipse((-260, 820, 610, 1450), fill=(8, 48, 56, 255))
    d.polygon([(0, 920), (200, 835), (390, 900), (600, 810), (720, 865), (720, 1141), (0, 1141)], fill=(7, 42, 51, 255))
    for _ in range(90):
        x = rng.randint(0, W)
        y = rng.randint(830, 1105)
        h = rng.randint(30, 110)
        d.line((x, y, x + rng.randint(-14, 14), y - h), fill=(42, 116, 91, 220), width=4)
    petals = [(242, 107, 84), (255, 213, 149), (211, 92, 132), (244, 157, 76), (151, 190, 147)]
    for i in range(11):
        x = rng.randint(35, 685)
        top = rng.randint(780, 990)
        bend = rng.randint(-46, 46)
        col = rng.choice(petals)
        d.line((x, 1130, x + bend // 2, top + 90, x + bend, top), fill=(38, 105, 78, 255), width=5, joint="curve")
        for side in (-1, 1):
            ly = top + rng.randint(65, 135)
            d.ellipse((x + bend // 2 + side * 22 - 17, ly - 8, x + bend // 2 + side * 22 + 17, ly + 8), fill=(42, 117, 88, 255))
        r = rng.choice([15, 19, 23, 27])
        for p in range(6):
            ang = p * math.pi / 3 + i * 0.3
            px = x + bend + math.cos(ang) * r * 0.68
            py = top + math.sin(ang) * r * 0.68
            d.ellipse((px - r * 0.6, py - r * 0.6, px + r * 0.6, py + r * 0.6), fill=(*col, 238))
        d.ellipse((x + bend - r * 0.34, top - r * 0.34, x + bend + r * 0.34, top + r * 0.34), fill=(255, 234, 170, 255))
    return save_art("moon-garden", img)


def paper_boat():
    rng = random.Random(23)
    img = gradient((255, 226, 180), (83, 170, 187))
    d = ImageDraw.Draw(img, "RGBA")
    glow(d, 555, 240, 82, (255, 210, 112))
    d.ellipse((485, 170, 625, 310), fill=(255, 210, 112, 255))
    for cx, cy, s in [(130, 240, 1.0), (480, 130, 0.62), (640, 410, 0.54)]:
        for ox, oy, rx, ry in [(-70, 15, 90, 34), (0, -8, 100, 44), (80, 16, 80, 30)]:
            d.ellipse((cx + ox * s - rx * s, cy + oy * s - ry * s, cx + ox * s + rx * s, cy + oy * s + ry * s), fill=(255, 250, 238, 175))
    for x, y, s in [(215, 480, 1.0), (320, 427, 0.6)]:
        d.arc((x - 28 * s, y - 12 * s, x, y + 15 * s), 210, 340, fill=(41, 79, 98, 210), width=max(2, int(4 * s)))
        d.arc((x, y - 12 * s, x + 28 * s, y + 15 * s), 200, 330, fill=(41, 79, 98, 210), width=max(2, int(4 * s)))
    sea_top = 700
    d.rectangle((0, sea_top, W, H), fill=(19, 113, 128, 255))
    d.rectangle((0, sea_top, W, sea_top + 165), fill=(16, 127, 139, 255))
    for i in range(24):
        y = sea_top + 22 + i * 21
        for x in range(-30 + (i % 3) * 42, W + 30, 104):
            w = 46 + (i * 13) % 48
            d.arc((x, y - 13, x + w, y + 18), 190, 350, fill=(153, 225, 220, 105 if i > 4 else 160), width=3)
    # Paper boat: folded cream triangles and a deep hull shadow.
    d.ellipse((205, 755, 535, 806), fill=(6, 57, 72, 105))
    d.polygon([(218, 692), (366, 516), (393, 692)], fill=(255, 246, 221, 255))
    d.polygon([(366, 516), (487, 690), (393, 692)], fill=(243, 224, 184, 255))
    d.polygon([(257, 694), (519, 694), (465, 764), (268, 764)], fill=(255, 246, 221, 255))
    d.polygon([(366, 580), (393, 692), (487, 690)], fill=(225, 202, 161, 70))
    d.line((366, 516, 393, 692), fill=(166, 130, 86, 120), width=3)
    d.line((257, 694, 519, 694), fill=(162, 123, 79, 160), width=4)
    d.polygon([(268, 764), (465, 764), (438, 791), (294, 791)], fill=(10, 81, 99, 170))
    for i, w in enumerate((120, 80, 42)):
        d.line((360 - w // 2, 839 + i * 20, 360 + w // 2, 839 + i * 20), fill=(219, 244, 231, 120 - i * 25), width=4)
    return save_art("paper-boat", img)


def lantern_lane():
    rng = random.Random(31)
    top = gradient((38, 27, 74), (247, 153, 101), height=780)
    lower = gradient((247, 153, 101), (84, 57, 82), height=H - 780)
    img = Image.new("RGB", (W, H))
    img.paste(top.convert("RGB"), (0, 0))
    img.paste(lower.convert("RGB"), (0, 780))
    img = img.convert("RGBA")
    d = ImageDraw.Draw(img, "RGBA")
    stars(d, rng, 35, 260)
    glow(d, 540, 260, 66, (255, 220, 160))
    d.ellipse((476, 184, 604, 312), fill=(255, 229, 174, 255))
    d.ellipse((514, 163, 640, 292), fill=(45, 30, 78, 255))
    d.polygon([(0, 720), (160, 625), (300, 694), (460, 610), (720, 715), (720, H), (0, H)], fill=(44, 29, 61, 255))
    # Houses step down the lane.
    houses = [
        (16, 610, 170, 430, (61, 39, 72), (84, 48, 67), (255, 191, 101)),
        (205, 690, 166, 330, (81, 48, 78), (116, 61, 72), (255, 209, 124)),
        (391, 642, 152, 380, (49, 35, 71), (94, 53, 80), (255, 186, 101)),
        (551, 708, 160, 305, (75, 45, 72), (54, 35, 68), (255, 202, 118)),
    ]
    for x, y, w, h, wall, roof, light in houses:
        d.rectangle((x, y, x + w, y + h), fill=(*wall, 255))
        d.polygon([(x - 18, y + 12), (x + w * 0.5, y - 96), (x + w + 18, y + 12)], fill=(*roof, 255))
        d.rectangle((x + w * 0.5 - 14, y + h - 90, x + w * 0.5 + 14, y + h), fill=(35, 23, 48, 255))
        for row in range(2):
            for col in range(2):
                wx = x + 22 + col * (w - 72)
                wy = y + 48 + row * 114
                d.rectangle((wx, wy, wx + 30, wy + 55), fill=(*light, 225))
                d.line((wx + 15, wy, wx + 15, wy + 55), fill=(90, 52, 60, 220), width=3)
                d.line((wx, wy + 27, wx + 30, wy + 27), fill=(90, 52, 60, 220), width=3)
    # Warm path.
    d.polygon([(290, 900), (430, 900), (570, H), (150, H)], fill=(217, 146, 104, 150))
    for i in range(7):
        y = 965 + i * 27
        spread = 80 + i * 19
        d.arc((360 - spread, y - 14, 360 + spread, y + 26), 190, 350, fill=(255, 213, 166, 80), width=4)
    # Lantern string across the lane.
    pts = []
    for i in range(121):
        x = i * 6
        y = 185 + 48 * (1 - ((x - 360) / 360) ** 2)
        pts.append((x, y))
    d.line(pts, fill=(33, 21, 42, 230), width=4)
    for i, cx in enumerate((82, 210, 360, 512, 640)):
        cy = 185 + 48 * (1 - ((cx - 360) / 360) ** 2) + 28
        glow(d, cx, cy, 25, (255, 171, 84))
        d.line((cx, cy - 39, cx, cy - 17), fill=(37, 24, 48, 255), width=3)
        d.rounded_rectangle((cx - 17, cy - 20, cx + 17, cy + 16), 8, fill=(242, 116, 72, 255), outline=(255, 212, 127, 245), width=3)
        d.line((cx - 11, cy - 5, cx + 11, cy - 5), fill=(255, 221, 150, 175), width=3)
        d.rectangle((cx - 12, cy + 16, cx + 12, cy + 22), fill=(117, 55, 48, 255))
    return save_art("lantern-lane", img)


def cloud_library():
    rng = random.Random(41)
    img = gradient((40, 143, 203), (192, 230, 236))
    d = ImageDraw.Draw(img, "RGBA")
    glow(d, 130, 154, 70, (255, 246, 198))
    d.ellipse((75, 99, 185, 209), fill=(255, 243, 194, 255))
    for cx, cy, s in [(115, 340, 1.0), (600, 520, 1.15), (220, 650, 0.62), (665, 170, 0.46), (355, 205, 0.48)]:
        for ox, oy, rx, ry in [(-60, 18, 78, 34), (0, 0, 92, 48), (69, 17, 78, 34)]:
            d.ellipse((cx + ox * s - rx * s, cy + oy * s - ry * s, cx + ox * s + rx * s, cy + oy * s + ry * s), fill=(255, 252, 242, 190))
    # A floating stack of oversized books, spines and page blocks.
    books = [
        (125, 892, 470, 92, (38, 86, 132), (250, 231, 192)),
        (164, 815, 400, 86, (232, 107, 88), (255, 238, 206)),
        (112, 743, 462, 82, (245, 185, 89), (255, 246, 223)),
        (176, 679, 332, 74, (48, 132, 119), (249, 237, 209)),
        (225, 620, 242, 70, (111, 73, 135), (255, 242, 218)),
    ]
    for x, y, w, h, cover, pages in books:
        d.rounded_rectangle((x + 7, y + 10, x + w + 9, y + h + 12), 16, fill=(17, 55, 80, 85))
        d.rounded_rectangle((x, y, x + w, y + h), 14, fill=(*cover, 255))
        d.rounded_rectangle((x + 22, y + 12, x + w - 18, y + h - 12), 7, fill=(*pages, 255))
        for k in range(5):
            yy = y + 23 + k * 11
            d.line((x + 38, yy, x + w - 35, yy), fill=(149, 120, 88, 100), width=2)
        d.rectangle((x + 38, y, x + 58, y + h), fill=(255, 255, 255, 38))
        d.ellipse((x + w - 48, y + 17, x + w - 20, y + 45), fill=(255, 220, 151, 240))
    # Small open book at the base, pages floating up.
    d.polygon([(292, 1054), (360, 1031), (428, 1054), (424, 1100), (360, 1079), (296, 1100)], fill=(251, 235, 198, 255))
    d.line((360, 1031, 360, 1080), fill=(141, 104, 85, 255), width=4)
    d.line((292, 1054, 360, 1031, 428, 1054), fill=(141, 104, 85, 255), width=3)
    for i in range(5):
        x = 72 + i * 144
        y = 485 - (i % 2) * 35
        d.rounded_rectangle((x, y, x + 38, y + 46), 4, fill=(255, 247, 226, 185))
        d.line((x + 8, y + 14, x + 29, y + 14), fill=(113, 145, 164, 125), width=2)
        d.line((x + 8, y + 24, x + 25, y + 24), fill=(113, 145, 164, 110), width=2)
    return save_art("cloud-library", img)


def little_comet():
    rng = random.Random(53)
    top = gradient((7, 20, 53), (113, 60, 120), height=900)
    lower = gradient((113, 60, 120), (27, 23, 64), height=H - 900)
    img = Image.new("RGB", (W, H))
    img.paste(top.convert("RGB"), (0, 0))
    img.paste(lower.convert("RGB"), (0, 900))
    img = img.convert("RGBA")
    d = ImageDraw.Draw(img, "RGBA")
    stars(d, rng, 120, 880)
    # Sweeping comet tail, painted in translucent ribbons.
    for i, (color, alpha) in enumerate([((255, 112, 105), 115), ((255, 172, 107), 125), ((255, 225, 143), 150), ((255, 247, 211), 190)]):
        off = i * 16
        d.polygon([(426 + off, 336), (75 + off, 102), (92 + off, 172), (165 + off, 230), (138 + off, 296), (232 + off, 337), (426 + off, 422)], fill=(*color, alpha))
    glow(d, 482, 360, 100, (255, 208, 121))
    d.ellipse((410, 288, 554, 432), fill=(255, 208, 121, 255))
    d.ellipse((438, 306, 492, 350), fill=(255, 235, 182, 165))
    # Small planets and their rings.
    for cx, cy, r, col in [(148, 717, 42, (116, 191, 184)), (600, 650, 28, (236, 138, 162)), (171, 510, 17, (255, 219, 131))]:
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*col, 255))
        d.arc((cx - r * 1.7, cy - r * 0.45, cx + r * 1.7, cy + r * 0.45), 185, 355, fill=(255, 240, 212, 190), width=5)
    d.polygon([(0, 940), (160, 860), (330, 912), (500, 842), (720, 945), (720, H), (0, H)], fill=(25, 29, 70, 255))
    for x, y, r in [(92, 970, 38), (235, 1008, 24), (588, 1000, 30), (435, 1028, 18)]:
        for k in range(4):
            d.arc((x - r - k * 6, y - r + k * 4, x + r + k * 12, y + r + k * 8), 185, 355, fill=(143, 113, 172, 130), width=5)
    return save_art("little-comet", img)


def tea_with_bear():
    rng = random.Random(61)
    img = gradient((251, 222, 174), (224, 165, 122))
    d = ImageDraw.Draw(img, "RGBA")
    # Window with a warm dusk view.
    d.rounded_rectangle((423, 95, 655, 540), 24, fill=(255, 246, 221, 200), outline=(137, 93, 68, 255), width=15)
    d.rectangle((438, 111, 640, 524), fill=(77, 112, 147, 255))
    d.ellipse((545, 198, 620, 273), fill=(255, 214, 136, 255))
    d.polygon([(438, 430), (495, 360), (553, 422), (605, 373), (640, 426), (640, 524), (438, 524)], fill=(56, 84, 97, 255))
    d.line((537, 111, 537, 524), fill=(137, 93, 68, 255), width=12)
    d.line((438, 323, 640, 323), fill=(137, 93, 68, 255), width=12)
    # Curtains.
    d.polygon([(398, 88), (462, 88), (448, 572), (391, 611)], fill=(187, 93, 88, 215))
    d.polygon([(677, 88), (625, 88), (635, 555), (691, 603)], fill=(187, 93, 88, 215))
    # Table.
    d.rectangle((0, 821, W, H), fill=(115, 70, 57, 255))
    d.rectangle((0, 821, W, 859), fill=(156, 100, 73, 255))
    for i in range(6):
        d.arc((i * 150 - 40, 896, i * 150 + 140, 950), 190, 350, fill=(91, 49, 43, 110), width=5)
    # Bear: ears, head, muzzle, features.
    d.ellipse((100, 374, 258, 510), fill=(115, 73, 52, 255))
    d.ellipse((118, 390, 239, 494), fill=(215, 164, 119, 255))
    d.ellipse((391, 386, 531, 516), fill=(115, 73, 52, 255))
    d.ellipse((409, 402, 514, 498), fill=(215, 164, 119, 255))
    d.ellipse((108, 448, 522, 842), fill=(135, 86, 60, 255))
    d.ellipse((150, 552, 478, 811), fill=(219, 168, 121, 255))
    d.ellipse((134, 600, 209, 665), fill=(236, 131, 121, 115))
    d.ellipse((403, 600, 478, 665), fill=(236, 131, 121, 115))
    d.ellipse((200, 634, 232, 671), fill=(49, 34, 29, 255))
    d.ellipse((388, 634, 420, 671), fill=(49, 34, 29, 255))
    d.ellipse((177, 668, 199, 677), fill=(255, 246, 222, 190))
    d.ellipse((365, 668, 387, 677), fill=(255, 246, 222, 190))
    d.ellipse((259, 661, 371, 736), fill=(59, 39, 31, 255))
    d.ellipse((285, 690, 345, 714), fill=(44, 29, 25, 255))
    d.line((315, 713, 315, 750), fill=(59, 39, 31, 255), width=7)
    d.arc((267, 715, 320, 770), 5, 105, fill=(59, 39, 31, 255), width=6)
    d.arc((319, 715, 371, 770), 75, 175, fill=(59, 39, 31, 255), width=6)
    # Paws resting on the table.
    d.ellipse((108, 760, 291, 857), fill=(135, 86, 60, 255))
    d.ellipse((335, 760, 514, 857), fill=(135, 86, 60, 255))
    d.ellipse((168, 797, 245, 842), fill=(214, 165, 120, 255))
    d.ellipse((384, 797, 458, 842), fill=(214, 165, 120, 255))
    # Tea mug and saucer on the right.
    d.ellipse((482, 752, 693, 832), fill=(117, 76, 61, 80))
    d.ellipse((488, 730, 684, 802), fill=(255, 240, 212, 255))
    d.ellipse((506, 742, 667, 791), fill=(176, 119, 88, 110))
    d.ellipse((538, 545, 675, 752), fill=(236, 221, 195, 255))
    d.rounded_rectangle((575, 568, 642, 726), 28, fill=(249, 235, 211, 255), outline=(122, 88, 72, 255), width=7)
    d.line((584, 615, 630, 615), fill=(206, 102, 82, 220), width=9)
    d.line((584, 641, 630, 641), fill=(206, 102, 82, 165), width=5)
    d.arc((520, 632, 578, 727), 80, 280, fill=(122, 88, 72, 255), width=13)
    for cx in (598, 621):
        for k in range(3):
            d.arc((cx - 22 + k * 8, 470 - k * 19, cx + 24 + k * 8, 552 - k * 16), 185, 340, fill=(255, 244, 221, 170), width=5)
    d.line((514, 782, 674, 782), fill=(255, 245, 223, 200), width=8)
    d.rounded_rectangle((520, 806, 630, 822), 6, fill=(182, 101, 74, 230))
    return save_art("tea-with-a-bear", img)


def star_points(cx, cy, outer, inner, n=5):
    pts = []
    for i in range(n * 2):
        ang = -math.pi / 2 + i * math.pi / n
        r = outer if i % 2 == 0 else inner
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    return pts


def save_icon(name, bg, draw_fn):
    img = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    d.rounded_rectangle((2, 2, 94, 94), 23, fill=(*bg, 255))
    draw_fn(d)
    path = ASSETS / f"icon-{name}.png"
    img.save(path, "PNG", optimize=True)
    return path


def icons():
    def star(d):
        d.polygon(star_points(48, 49, 29, 13), fill=(255, 214, 105, 255))
        d.ellipse((38, 40, 48, 50), fill=(255, 247, 209, 255))
        d.ellipse((74, 18, 79, 23), fill=(255, 240, 185, 255))

    def moon(d):
        d.ellipse((23, 20, 73, 70), fill=(255, 224, 151, 255))
        d.ellipse((38, 13, 82, 58), fill=(30, 73, 97, 255))
        d.ellipse((67, 67, 73, 73), fill=(255, 240, 180, 255))
        d.ellipse((22, 30, 27, 35), fill=(255, 240, 180, 255))

    def boat(d):
        d.polygon([(23, 57), (48, 28), (58, 57)], fill=(251, 237, 205, 255))
        d.polygon([(48, 28), (72, 57), (58, 57)], fill=(222, 196, 154, 255))
        d.polygon([(15, 57), (78, 57), (65, 74), (27, 74)], fill=(248, 234, 201, 255))
        d.line((16, 79, 81, 79), fill=(155, 221, 224, 200), width=4)

    def leaf(d):
        d.ellipse((22, 21, 76, 73), fill=(66, 133, 95, 255))
        d.polygon([(25, 50), (38, 26), (72, 27), (70, 51), (47, 72)], fill=(165, 210, 147, 255))
        d.line((31, 68, 70, 28), fill=(50, 103, 75, 255), width=4)
        d.line((47, 50, 48, 63), fill=(50, 103, 75, 255), width=3)

    return {
        "star": save_icon("star", (35, 46, 80), star),
        "moon": save_icon("moon", (19, 65, 75), moon),
        "boat": save_icon("boat", (26, 96, 125), boat),
        "leaf": save_icon("leaf", (235, 206, 146), leaf),
    }


def data_url(path, mime):
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def text_layer(lid, name, text, *, x, y, w, size, font="Georgia", color="#fff4dc", stroke="#1c1411", stroke_width=0.35,
               shadow=True, shadow_blur=0.8, uppercase=False, letter_spacing=0, bold=True, line_height=1.05):
    return {
        "id": lid, "type": "text", "name": name, "x": x, "y": y, "w": w, "h": size * 2.2, "rot": 0,
        "opacity": 1, "visible": True, "locked": False, "flipH": False, "flipV": False,
        "text": text, "font": font, "size": size, "bold": bold, "italic": False, "underline": False,
        "uppercase": uppercase, "align": "center", "lineHeight": line_height, "letterSpacing": letter_spacing,
        "color": color, "strokeColor": stroke, "strokeWidth": stroke_width,
        "bgColor": None, "bgPadding": 1.2, "bgRadius": 1.4,
        "shadow": shadow, "shadowColor": "#160d0b", "shadowBlur": shadow_blur, "shadowX": 0, "shadowY": 0.45,
    }


def image_layer(lid, name, path, *, card, asset_ref, x=0, y=0, w=None, h=None, mime="image/jpeg"):
    img = Image.open(path)
    iw, ih = img.size
    w = card["width"] if w is None else w
    h = card["height"] if h is None else h
    aspect_img = iw / ih
    aspect_frame = w / h
    if aspect_img >= aspect_frame:
        ch = 1.0
        cw = aspect_frame / aspect_img
    else:
        cw = 1.0
        ch = aspect_img / aspect_frame
    return {
        "id": lid, "type": "image", "name": name, "x": x, "y": y, "w": w, "h": h, "rot": 0,
        "opacity": 1, "visible": True, "locked": False, "flipH": False, "flipV": False,
        "src": data_url(path, mime), "imgW": iw, "imgH": ih,
        "crop": {"z": cw, "cx": 0.5, "cy": 0.5},
        "filters": {"brightness": 100, "contrast": 100, "saturate": 100, "hue": 0, "blur": 0, "grayscale": 0, "sepia": 0},
        "assetRef": asset_ref,
    }


def shape_layer(lid, x, y, w, h, fillcolor, shape="ellipse", opacity=0.42, radius=10):
    return {
        "id": lid, "type": "shape", "name": "Soft medallion", "x": x, "y": y, "w": w, "h": h, "rot": 0,
        "opacity": opacity, "visible": True, "locked": False, "flipH": False, "flipV": False,
        "shape": shape, "fill": fillcolor, "strokeColor": None, "strokeWidth": 0, "radius": radius,
    }


def blank_card(i):
    return {"id": f"card_{i:02d}", "bg": None, "layers": []}


def make_document(paths, icon_paths):
    name = "Lantern Tales · Sample"
    page_letter = {"preset": "letter", "width": 215.9, "height": 279.4, "margin": 8, "gap": 3}
    page_a4 = {"preset": "a4", "width": 210, "height": 297, "margin": 8, "gap": 3}
    card = {"preset": "yoto", "width": 53.98, "height": 85.6, "radius": 3.18}
    titles = [
        ("moon-garden", "Moon Garden", (4.2, 61.4, 45.58, 6.2), "#fff3d7", "#1b1823"),
        ("paper-boat", "The Paper Boat", (3.7, 61.8, 46.58, 5.7), "#fff7df", "#0d323e"),
        ("lantern-lane", "Lantern Lane", (4.2, 61.4, 45.58, 6.2), "#fff1d5", "#2c1a2b"),
        ("cloud-library", "Cloud Library", (4.2, 61.4, 45.58, 6.2), "#fff8e7", "#12384c"),
        ("little-comet", "Little Comet", (4.2, 61.4, 45.58, 6.2), "#fff2d6", "#141435"),
        ("tea-with-a-bear", "Tea with a Bear", (3.7, 61.8, 46.58, 5.7), "#fff7e2", "#3c2119"),
    ]
    cards1 = []
    for i, (slug, title, rect, color, stroke) in enumerate(titles):
        art_path = paths[slug]
        cards1.append({
            "id": f"art_card_{i:02d}", "bg": None,
            "layers": [
                image_layer(f"art_{slug}", title + " artwork", art_path, card=card,
                            asset_ref={"kind": "artwork", "id": "sample-" + slug, "label": title}),
                text_layer(f"title_{slug}", title + " title", title, x=rect[0], y=rect[1], w=rect[2], size=rect[3],
                           color=color, stroke=stroke, stroke_width=0.48, shadow_blur=0.95),
                text_layer(f"meta_{slug}", "Sample caption", "ORIGINAL SAMPLE ART", x=6.0, y=77.2, w=41.98, size=1.95,
                           font="Segoe UI", color="#ffe8bb", stroke=stroke, stroke_width=0.24, shadow=False,
                           uppercase=True, letter_spacing=0.34, bold=True),
            ],
        })
    while len(cards1) < 9:
        cards1.append(blank_card(len(cards1)))

    badges = [
        ("The Garden", "CHAPTER ONE", "#255252", "#58a09a", "leaf"),
        ("The Sea", "CHAPTER TWO", "#1f4867", "#69a9c6", "boat"),
        ("The Road", "CHAPTER THREE", "#5a3d62", "#a280b0", "star"),
        ("The Stars", "CHAPTER FOUR", "#192a4e", "#6e85be", "star"),
        ("The Library", "CHAPTER FIVE", "#57472d", "#b79a65", "leaf"),
        ("The Comet", "CHAPTER SIX", "#332553", "#9d80c9", "moon"),
    ]
    cards2 = []
    for i, (title, kicker, bg, medallion, icon_slug) in enumerate(badges):
        ic = icon_paths[icon_slug]
        cards2.append({
            "id": f"badge_card_{i:02d}", "bg": bg,
            "layers": [
                shape_layer(f"medallion_{i}", 8.5, 11.0, 36.98, 36.98, medallion, "ellipse", 0.5),
                image_layer(f"badge_icon_{i}", f"Chapter icon · {icon_slug}", ic, card=card,
                            asset_ref={"kind": "icon", "id": "sample-icon-" + icon_slug, "label": "Sample " + icon_slug},
                            x=16.99, y=18.0, w=20.0, h=20.0, mime="image/png"),
                text_layer(f"badge_kicker_{i}", "Chapter kicker", kicker, x=6.0, y=6.4, w=41.98, size=2.15,
                           font="Segoe UI", color="#ffe2a1", stroke="#15121a", stroke_width=0.22, shadow=False,
                           uppercase=True, letter_spacing=0.38),
                text_layer(f"badge_title_{i}", title + " label", title, x=4.2, y=53.5, w=45.58, size=5.45,
                           color="#fff8e8", stroke="#18131a", stroke_width=0.42, shadow_blur=0.85),
            ],
        })
    while len(cards2) < 9:
        cards2.append(blank_card(len(cards2)))

    doc = {
        "app": "michael-yoto-maker", "version": 2, "savedAt": NOW, "name": name,
        "docId": "doc_toyo_sample_2026", "activeSheet": 0,
        "sheets": [
            {
                "version": 1, "id": "sheet_sample_letter", "name": name,
                "page": page_letter, "card": dict(card), "layout": {"cols": 3, "rows": 3, "auto": True},
                "cards": cards1, "createdAt": NOW, "updatedAt": NOW,
            },
            {
                "version": 1, "id": "sheet_sample_a4", "name": name,
                "page": page_a4, "card": dict(card), "layout": {"cols": 3, "rows": 3, "auto": True},
                "cards": cards2, "createdAt": NOW, "updatedAt": NOW,
            },
        ],
    }
    return doc


def main():
    paths = {
        "moon-garden": moon_garden(),
        "paper-boat": paper_boat(),
        "lantern-lane": lantern_lane(),
        "cloud-library": cloud_library(),
        "little-comet": little_comet(),
        "tea-with-a-bear": tea_with_bear(),
    }
    icon_paths = icons()
    labels = {
        "moon-garden": "Moon Garden", "paper-boat": "The Paper Boat", "lantern-lane": "Lantern Lane",
        "cloud-library": "Cloud Library", "little-comet": "Little Comet", "tea-with-a-bear": "Tea with a Bear",
    }
    assets = {
        "version": 1,
        "name": "Local sample artwork & icons",
        "artwork": [
            {"id": "sample-" + slug, "label": labels[slug], "src": "assets/" + path.name,
             "preview": "assets/" + path.name, "width": W, "height": H}
            for slug, path in paths.items()
        ],
        "icons": [
            {"id": "sample-icon-" + slug, "label": "Sample " + slug, "src": "assets/" + path.name,
             "preview": "assets/" + path.name, "width": 96, "height": 96}
            for slug, path in icon_paths.items()
        ],
    }
    (SAMPLE / "toyo-assets.json").write_text(json.dumps(assets, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    doc = make_document(paths, icon_paths)
    out = SAMPLE / "two-sheet-sample.mym"
    out.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    report = {
        "generatedAt": NOW,
        "generator": "tests/sheet_studio_sample_generator.py",
        "originalArtwork": "All illustrations and icons were drawn programmatically from primitives for this sample. No third-party artwork or fonts are included.",
        "artwork": [{"file": p.name, "bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "dimensions": [W, H]} for p in paths.values()],
        "icons": [{"file": p.name, "bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "dimensions": [96, 96]} for p in icon_paths.values()],
        "sampleProject": {"file": out.name, "bytes": out.stat().st_size, "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
                          "sheets": 2, "designedCards": [6, 6]},
    }
    (SAMPLE / "sample-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "sampleBytes": out.stat().st_size, "artwork": len(paths), "icons": len(icon_paths)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
