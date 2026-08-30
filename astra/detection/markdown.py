import re
FENCE = re.compile(r"```([^\n`]*)\n(.*?)```", re.S)
def fenced_blocks(text):
    return [(m.group(1).strip(), m.group(2)) for m in FENCE.finditer(text or '')]
