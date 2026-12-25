"""Replace the Japanese portions of the original DEMO2 title textures."""

import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ps_font_atlas import retile, untile


ROOT = Path(__file__).resolve().parents[1]
LOGO_FONT = Path(os.environ.get('BOF4_FONT_TITLE', ROOT / 'fonts/HarmonyOS_Sans_SC_Black.ttf'))
SUBTITLE_FONT = Path(os.environ.get('BOF4_FONT_SUBTITLE', ROOT / 'fonts/STXINGKA.TTF'))
CREDIT_FONT = Path(os.environ.get('BOF4_FONT_CREDIT', ROOT / 'fonts/simkai.ttf'))
TITLE = '龙战士'
SUBTITLE = '不变之物'
CREDIT = 'metalmouse汉化'
CREDIT_UV = (0, 184)
CREDIT_SIZE = (88, 12)
CREDIT_XY = (276, 462)


def ink(text, font, width, height):
    bounds = font.getbbox(text)
    mask = Image.new('L', (bounds[2] - bounds[0], bounds[3] - bounds[1]))
    ImageDraw.Draw(mask).text((-bounds[0], -bounds[1]), text, font=font, fill=255)
    assert mask.getbbox()
    return mask.crop(mask.getbbox()).resize((width, height), Image.Resampling.LANCZOS)


def pal_rgb(raw):
    values = np.frombuffer(raw, '<u2').astype(np.uint32)
    return np.column_stack([((values >> shift) & 31) * 255 // 31 for shift in (0, 5, 10)]).astype(np.uint8)


def logo_colors(logo):
    thick = logo.filter(ImageFilter.MaxFilter(3))
    gold = np.asarray(thick.filter(ImageFilter.MaxFilter(5))) >= 104
    outer = np.asarray(thick.filter(ImageFilter.MaxFilter(15))) >= 112
    solid = np.asarray(thick) >= 136
    art = np.full(outer.shape, 20, np.uint8)
    yy, xx = np.indices(art.shape)
    # Sample the original brown frame's colours for its mottled ink texture.
    brown = np.asarray([59, 70, 71, 80, 86, 96, 103], np.uint8)
    texture = brown[((xx * 11) ^ (yy * 19) ^ ((xx // 5 + yy // 7) * 13)) % len(brown)]
    art[outer] = texture[outer]
    art[gold] = 232
    art[solid] = 74
    return art


def patch(sections):
    for n in (0, 2, 4):
        assert len(sections[n]) == 65536 and len(sections[n + 1]) == 512
    original = {n: untile(sections[n], 4) for n in (0, 2, 4)}
    localized = {n: art.copy() for n, art in original.items()}
    assert sections[1] == sections[3], 'The two halves of the logo must share the same palette.'
    palette = pal_rgb(sections[1])
    assert tuple(palette[74]) == (189, 65, 49) and tuple(palette[20]) == (230, 230, 230)
    assert palette[232][0] > 180 and palette[232][1] > 150

    # The English banner starts at y118. Roman IV and ® are stored at the right.
    logo = Image.new('L', (474, 118))
    font = ImageFont.truetype(str(LOGO_FONT), 155)
    for ch, (x, y, width, height) in zip(TITLE, ((9, 8, 142, 102), (154, 11, 141, 101),
                                                (299, 16, 147, 97)), strict=True):
        mask = ink(ch, font, width - 10, height)
        mask = mask.transform((width, height), Image.Transform.AFFINE,
                              (1, 0.075, -8, 0, 1, 0), Image.Resampling.BICUBIC)
        logo.paste(mask, (x, y))
    art = logo_colors(logo)
    assert np.all(art[:, 455:] == 20)
    localized[0][:118, :] = art[:, :256]
    localized[2][:118, :218] = art[:, 256:]
    mark = original[2][96:118, 197:218]
    mark_rgb = palette[mark]
    registered = (mark_rgb[:, :, 0] == mark_rgb[:, :, 1]) & (mark_rgb[:, :, 1] == mark_rgb[:, :, 2])
    localized[2][96:118, 197:218][registered] = mark[registered]

    # The final kana is a separate 42-texel crop. Keep its source sprite layout.
    sub = np.full((50, 298), 1, np.uint8)
    handwriting = ImageFont.truetype(str(SUBTITLE_FONT), 64)
    mask = ink(SUBTITLE, handwriting, 162, 38)
    sub_palette = pal_rgb(sections[5])
    grays = sub_palette[:, 0].astype(np.int16)
    allowed = np.unique(original[4][:50, :])
    assert 1 in allowed and 167 in allowed
    ramp = np.linspace(grays[1], grays[167], 256)
    lookup = allowed[np.abs(ramp[:, None] - grays[allowed]).argmin(axis=1)]
    lookup[0], lookup[-1] = 1, 167
    sub[1:39, 68:230] = lookup[np.asarray(mask)]
    localized[4][:50, :] = sub[:, :256]
    localized[4][50:100, 214:256] = sub[:, 256:]
    x, y = CREDIT_UV
    w, h = CREDIT_SIZE
    credit = localized[4][y:y+h, x:x+w]
    assert np.all(credit == 168) and tuple(sub_palette[0]) == (255, 255, 255)
    credit_font = ImageFont.truetype(str(CREDIT_FONT), 20)
    credit_mask = ink(CREDIT, credit_font, 84, 10)
    credit[:] = 0
    credit_lut = lookup.copy()
    credit_lut[:12] = 0
    credit[1:11, 2:86] = credit_lut[np.asarray(credit_mask)]

    assert np.array_equal(localized[0][118:], original[0][118:])
    assert np.array_equal(localized[2][118:], original[2][118:])
    assert np.array_equal(localized[2][:118, 218:], original[2][:118, 218:])
    assert np.array_equal(localized[2][96:118, 197:218][registered], mark[registered])
    unchanged = np.ones((256, 256), dtype=bool)
    unchanged[:50, :] = False
    unchanged[50:100, 214:256] = False
    unchanged[y:y+h, x:x+w] = False
    assert np.array_equal(localized[4][unchanged], original[4][unchanged])
    encoded = {n: retile(art, 4) for n, art in localized.items()}
    assert all(len(encoded[n]) == len(sections[n]) and np.array_equal(untile(encoded[n], 4), localized[n])
               for n in encoded)
    return encoded, original, localized


def preview(path, sections, localized):
    # Inspect the changed logo crop, plus the copyright/credit packets at native XY.
    a = {n: pal_rgb(sections[n + 1])[localized[n]] for n in (0, 2, 4)}
    canvas = np.full((268, 640, 3), 255, np.uint8)
    canvas[:144, 83:339] = a[0][:144]
    canvas[:144, 339:557] = a[2][:144, :218]
    canvas[146:196, 171:427] = a[4][:50]
    canvas[146:196, 427:469] = a[4][50:100, 214:256]
    canvas[220:244, 87:319] = a[4][208:232, :232]
    canvas[220:244, 319:543] = a[4][232:256, :224]
    x, y = CREDIT_UV
    w, h = CREDIT_SIZE
    canvas[250:250+h, 276:276+w] = a[4][y:y+h, x:x+w]
    Image.fromarray(canvas).save(path)
