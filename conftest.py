"""Repository-wide pytest settings.

Stops Python from writing bytecode caches (``__pycache__``) while the test
suites run. Several tests import skill scripts by file path; without this,
CPython writes ``.pyc`` files into the skill folders, and the local
``skill-scanner`` run then fails on bytecode it cannot verify.
"""

import sys

sys.dont_write_bytecode = True
