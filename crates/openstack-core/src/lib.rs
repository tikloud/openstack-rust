//! Shared primitives for OpenStack service clients.
//!
//! This crate deliberately knows nothing about individual OpenStack APIs. It
//! provides the pieces shared by every generated client: token access, the
//! service catalog, endpoint resolution and OpenStack error details.

pub mod auth;
pub mod catalog;
pub mod error;
pub mod session;

pub use auth::{AccessToken, StaticTokenProvider, TokenProvider};
pub use catalog::{CatalogEndpoint, CatalogService, Interface};
pub use error::{ApiError, Error};
pub use session::{Session, SessionConfig};
