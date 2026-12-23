# SK-Ana numerical core

The numerical code is from [Saldenisov/SK-Ana](https://github.com/Saldenisov/SK-Ana/tree/ad7bba876715f052869cd9bacc52e21ca43aa5d4/python),
branch SKAna-Python, commit ad7bba876715f052869cd9bacc52e21ca43aa5d4.

The original CeCILL 2.1 license is included in this directory. Gamma uses
MCRALSTransformer, including its SVD initialization, nonnegative regressions,
alternating updates, normalization and convergence test. The integration and
HDF5 output are in avantes_mcr_backend.py and avantes_analysis.py.

The upstream module is split into solver kernels, the ALS iteration, and the
DataFrame transformers. The split retains the public imports and algorithms.
Gamma provides an optional batch solver for unconstrained or uniformly
nonnegative Live profile updates. The default transformer and archive
fits keep the upstream scalar solvers. Returning None from the callback
selects those solvers for the current update.
When updating, preserve the license, update the commit constant, and verify
the acquisition analysis entry points and archived-result reader.
