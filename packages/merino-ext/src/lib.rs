// Without the `python` feature the crate has no public API, so everything in the index would be
// dead code. That build exists only for `cargo test`.
#![cfg_attr(not(feature = "python"), allow(dead_code))]

#[cfg(feature = "python")]
use pyo3::prelude::*;
#[cfg(feature = "python")]
use pyo3::types::PyDict;
#[cfg(feature = "python")]
use pyo3::wrap_pymodule;

/// Submodule for Suggest/AMP.
mod amp;

/// Python extensions for Mozilla/Merino implemented in Rust using PyO3.
#[cfg(feature = "python")]
#[pymodule]
fn moz_merino_ext(py: Python<'_>, m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add_wrapped(wrap_pymodule!(amp::python::submodule))?;

    // Inserting to sys.modules allows importing submodules nicely from Python
    // e.g. from moz_merino_ext.submodule import SubmoduleClass

    let sys = PyModule::import(py, "sys")?;
    let sys_modules: Bound<'_, PyDict> = sys.getattr("modules")?.downcast_into()?;
    sys_modules.set_item("moz_merino_ext.amp", m.getattr("amp")?)?;

    Ok(())
}
