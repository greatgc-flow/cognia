import re
from pathlib import Path


def test_wiring_has_one_projector_predicate():
    """wiring.py takes the projector rule from requires_projector, not its own pipeline_tag string."""
    from cognia.application import wiring

    source = Path(wiring.__file__).read_text(encoding="utf-8")
    assert "image-text-to-text" not in source
    assert "visual-question-answering" not in source
    assert len(re.findall(r"requires_projector\(card\)", source)) == 1
