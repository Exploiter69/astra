from .patch import _make_unified_patch
from .patch_safety import sanitize_patch, run_syntax_preflight

from ..core.legacy import cmd_apply as _legacy_apply


def apply(*args, **kwargs):
    return _legacy_apply(*args, **kwargs)
