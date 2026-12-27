# Runtime provenance

The local Python worker uses CPython 3.15.3 for WASI, distributed under the accompanying Python license.
The interpreter and Python library files originate from Brett Cannon's unofficial CPython WASI builds.

- Source archive https://github.com/brettcannon/cpython-wasi-build/releases/download/v3.15.3/python-3.15.3-wasi_sdk-33.zip
- Downloaded archive SHA-256 5c16423350e8ea3fc91d197ba17a3bff79e3ff17e4378c8e47f8f69be277ae09
- Unmodified python.wasm SHA-256 2b7e7e868a882c0ab926ff1c08ac0928c1185764267a56076588e6bdbac7c091
- The contents of lib/python3.15 were repackaged as a stored ZIP to reduce startup file access. os.py is also present outside that ZIP for standard library discovery. No interpreter or standard library source was modified.
- The host driver worker.py belongs to Build-X. It uses the Wasmtime Python package from requirements.txt.

Keep this folder read-only to participants. The guest sees pylib read-only, so never store settings, tests or user data there.
