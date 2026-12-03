"""Test package.

All temporary files created by the tests go to ``<project>/.tmp`` (on the same
drive as the project) instead of the system temp folder.
"""
import os
import tempfile

_TMP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".tmp")
os.makedirs(_TMP, exist_ok=True)
tempfile.tempdir = _TMP
