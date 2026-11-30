"""The ``--code`` script of the guide's pictures: it runs ``guide``, the start of tests/app/guide.py.

tools/guide-screenshots.sh starts QGIS with ``--code tests/app/guide_start.py``, after the install start of
tests/app/smoke.py put FiberQ in the profile. As tests/app/start.py does, it takes the tests folder from
``APP_TESTS`` and appends it to ``sys.path``, never puts it first, so ``fiberq`` can only come from the profile.
"""
import os
import sys


def main():
    """Run the guide start once QGIS's event loop runs."""
    sys.path.append(os.environ["APP_TESTS"])

    from app import guide
    from app.runner import begin

    begin(guide.guide, start="guide")


main()
