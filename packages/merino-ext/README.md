# merino-ext

Python extensions for [Merino](../../apps/merino) implemented in Rust using [PyO3](https://pyo3.rs).
Merino imports the crate as `moz_merino_ext`; `uv sync` compiles it with
[maturin](https://www.maturin.rs).

See [merino-ext: Rust extensions for Merino](../../docs/dev/merino-ext.md) for how the build works
and how to test a change. The package's history before the move into this repository is in
[mozilla-services/moz-merino-ext](https://github.com/mozilla-services/moz-merino-ext).
