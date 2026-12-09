"""A long HTML caption must be cut between tags, never inside one."""

from __future__ import annotations

from mpp.branding import CAPTION_LIMIT, fit_html


def test_long_html_caption_is_cut_between_tags_not_inside_them():
    text = (
        "💎 <b>به سامانه خوش آمدید</b>\n"
        + "<a href=\"https://t.me/atuoforw\">کانال رسمی ما</a>\n"
        + ("پست کانال را بفرستید. " * 120)
        + "<b>پایان</b>"
    )
    cut = fit_html(text, CAPTION_LIMIT)
    assert len(cut) <= CAPTION_LIMIT
    # No tag was sliced: every "<" that opens a tag is completed.
    assert cut.count("<a ") == cut.count("</a>")
    assert cut.count("<b>") == cut.count("</b>")
    assert cut.endswith("…") or cut.endswith("</a>") or cut.endswith("</b>")
    # A tag that starts right at the cut is dropped instead of half-written.
    boundary = "a" * 1000 + '<a href="https://t.me/a-very-long-invite">x</a>'
    cut2 = fit_html(boundary, 1010)
    assert len(cut2) <= 1010
    assert "<a href" not in cut2 and "&" not in cut2[-2:]
    assert cut2.endswith("…")


def test_short_caption_is_returned_unchanged():
    assert fit_html("<b>سلام</b>", CAPTION_LIMIT) == "<b>سلام</b>"
