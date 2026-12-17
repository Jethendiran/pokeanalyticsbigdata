pub mod api;
pub mod firestore;
pub mod pipeline;

use std::path::PathBuf;

pub fn repository_root() -> Result<PathBuf, &'static str> {
    std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .map(std::path::Path::to_path_buf)
        .ok_or("Project root not found")
}
