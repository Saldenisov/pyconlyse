"""Fit an archived run in a separate process while acquisition continues."""

import json
import sys

import numpy as np

from avantes_analysis import fit_mcr
from avantes_run import AvantesRun


def main(path, output_path, options):
    try:
        fit = fit_mcr(AvantesRun(path), **json.loads(options), save=False)
        np.savez(output_path, **{name: value for name, value in fit.items() if value is not None})
    except Exception as exc:
        print(str(exc) or type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
