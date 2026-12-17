pub mod analytics;
pub mod artwork;
pub mod battles;
pub mod cards;
pub mod inspection;

use std::error::Error;

pub type PipelineResult<T> = Result<T, Box<dyn Error + Send + Sync>>;
