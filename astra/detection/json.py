import json
def parse_json_manifest(text):
    try: obj=json.loads((text or '').strip())
    except Exception: return None
    return obj if isinstance(obj,dict) and any(k in obj for k in ('files','changes','commands')) else None
