import numpy as np
import pytest

from colorgd.core import framing as fr


@pytest.mark.parametrize("key,w,h", [("2K_DCI", 2048, 1080), ("UHD", 3840, 2160), ("4K_DCI", 4096, 2160),
                                     ("8K_UHD", 7680, 4320), ("8K_DCI", 8192, 4320), ("2K_SCOPE", 2048, 858)])
def test_presets_sizes(key, w, h):
    f = fr.resolve(key, 1920, 1080, fit="FIT")
    assert f.size == (w, h)
    assert f.content_w % 2 == 0 and f.content_h % 2 == 0


def test_same_aspect_no_bars():
    f = fr.resolve("UHD", 1920, 1080, fit="FIT")
    assert (f.content_w, f.content_h, f.pad, f.crop) == (3840, 2160, None, None)


def test_fit_letterbox_and_pillarbox():
    f = fr.resolve("4K_DCI", 1920, 1080, fit="FIT")           # 16:9 into 1.90:1 -> pillarbox
    assert f.content_h == 2160 and f.content_w == 3840 and f.pad == (128, 0)
    f = fr.resolve("2K_SCOPE", 1920, 1080, fit="FIT")         # 16:9 into 2.39:1 -> pillarbox
    assert f.content_h == 858 and f.pad[1] == 0 and f.pad[0] > 0
    f = fr.plan(2048, 858, 1920, 1080, "FIT")                 # scope into 16:9 -> letterbox
    assert f.content_w == 1920 and f.pad[0] == 0 and f.pad[1] > 0


def test_fill_crops_centre_and_keeps_aspect():
    f = fr.resolve("2K_SCOPE", 1920, 1080, fit="FILL")
    x, y, w, h = f.crop
    assert f.size == (2048, 858) and w == 1920 and x == 0
    assert abs(w / h - 2048 / 858) < 0.01 and y == (1080 - h) // 2


def test_stretch():
    f = fr.resolve("4K_DCI", 1920, 1080, fit="STRETCH")
    assert (f.content_w, f.content_h, f.pad, f.crop) == (4096, 2160, None, None)


def test_pad_and_crop_arrays_bottom_row_first():
    f = fr.plan(8, 4, 8, 8, "FIT")  # 2:1 into square -> bars top and bottom (even offsets for 4:2:0)
    assert f.pad == (0, 2)
    img = np.ones((f.content_h, f.content_w, 3), np.float32)
    img[0] = 0.5                     # bottom row of the picture
    out = fr.pad_array(img, f)
    assert out.shape == (8, 8, 3)
    rows = out[..., 0].max(axis=1)
    assert list(rows) == [0.0, 0.0, 0.5, 1.0, 1.0, 1.0, 0.0, 0.0]
    src = np.arange(6 * 4, dtype=np.float32).reshape(4, 6, 1)  # row 0 = bottom
    c = fr.crop_array(src, fr.Framing(2, 2, 2, 2, crop=(2, 0, 2, 2)))  # top 2 rows, centre columns
    assert c[..., 0].tolist() == [[14.0, 15.0], [20.0, 21.0]]
