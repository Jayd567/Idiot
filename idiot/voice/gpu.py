"""Makes pip-installed NVIDIA libraries findable on Windows.

Must run before faster_whisper is imported. Harmless without a GPU.
"""

import importlib.util
import logging
import os
import sys

log = logging.getLogger("claude-bot")


def register_dlls() -> None:
    if sys.platform != "win32":
        return
    for package in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_nvrtc"):
        try:
            spec = importlib.util.find_spec(package)
            if spec and spec.submodule_search_locations:
                bin_dir = os.path.join(list(spec.submodule_search_locations)[0], "bin")
                if os.path.isdir(bin_dir):
                    os.add_dll_directory(bin_dir)
        except Exception as error:
            log.warning("Couldn't register GPU libraries from %s: %r", package, error)
