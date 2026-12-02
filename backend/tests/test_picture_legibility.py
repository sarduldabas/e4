"""Whether a picture can be read where it is shown is decided from its pixels and the size of the place, not from the template or the topic."""
from app.core.slides import pictures
from app.services.pictures import _layouts_for, _options

from .test_template_variety import _png

W = 12192000


def test_a_dense_timeline_is_a_detailed_figure_and_a_few_big_boxes_are_not():
    g, f = pictures.character(_png("gantt")), pictures.character(_png("boxes"))
    assert g["kind"] == "figure" and g["detail"] == "high"
    assert f["kind"] == "figure" and f["detail"] == "low"


def test_the_same_picture_is_unreadable_in_a_short_box_and_readable_on_the_slide():
    g = _png("gantt")
    assert not pictures.readable_in(g, None, 0.55 * W, 0.25 * 6858000, W)
    assert pictures.readable_in(g, None, 0.9 * W, 0.7 * 6858000, W)
    assert pictures.readable_in(_png("boxes"), None, 0.4 * W, 0.3 * 6858000, W)


def test_a_dense_figure_is_never_offered_a_place_beside_text():
    slides = [{"id": "s1", "pictures": [], "spec": {"blocks": [{"type": "bullets", "items": [{"text": "A"}]}]}}]
    dense = {"needs": "full"}
    assert _layouts_for(dense)[0] == ()
    opts = _options(slides, dense, "en", "s1")
    assert opts and all(o["action"] == "new_slide" and o["layout"] in ("image-full", "image-wide") for o in opts)
    assert _layouts_for({"needs": "any"})[0]
