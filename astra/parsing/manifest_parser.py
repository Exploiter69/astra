from ..detection.detector import _parse_json, _manifest_from_obj, _parse_yaml_manifest
def parse_manifest(text):
    obj = _parse_json(text)
    if obj:
        result = _manifest_from_obj(obj, text, 'json_manifest')
        if result: return result
    return _parse_yaml_manifest(text)
