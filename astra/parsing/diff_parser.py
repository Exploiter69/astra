from ..detection.detector import looks_like_diff
def parse_diff(text):
    return text if looks_like_diff(text) else None
