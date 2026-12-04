"""Python extensions for Mozilla/Merino implemented in Rust using PyO3."""

from .moz_merino_ext import *  # noqa: F403

# The relative import also binds the compiled module as `moz_merino_ext`.
__doc__ = moz_merino_ext.__doc__  # noqa: F405
if hasattr(moz_merino_ext, "__all__"):  # noqa: F405
    __all__ = moz_merino_ext.__all__  # noqa: F405
