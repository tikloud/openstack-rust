use std::fmt;

use async_trait::async_trait;
use chrono::{DateTime, Duration, Utc};
use secrecy::{ExposeSecret, SecretString};

use crate::catalog::CatalogService;
use crate::Error;

/// A Keystone token together with the metadata needed to use it.
#[derive(Clone)]
pub struct AccessToken {
    value: SecretString,
    pub expires_at: DateTime<Utc>,
    pub issued_at: Option<DateTime<Utc>>,
    pub catalog: Vec<CatalogService>,
    pub project_id: Option<String>,
}

impl AccessToken {
    pub fn new(
        value: impl Into<String>,
        expires_at: DateTime<Utc>,
        catalog: Vec<CatalogService>,
    ) -> Self {
        Self {
            value: SecretString::new(value.into().into_boxed_str()),
            expires_at,
            issued_at: None,
            catalog,
            project_id: None,
        }
    }

    pub fn with_issued_at(mut self, issued_at: DateTime<Utc>) -> Self {
        self.issued_at = Some(issued_at);
        self
    }

    pub fn with_project_id(mut self, project_id: impl Into<String>) -> Self {
        self.project_id = Some(project_id.into());
        self
    }

    /// Expose the token value. The caller is responsible for not logging it.
    pub fn expose_secret(&self) -> &str {
        self.value.expose_secret()
    }

    /// Returns true when the token is expired or expires within `leeway`.
    pub fn is_expiring_within(&self, leeway: Duration) -> bool {
        Utc::now() + leeway >= self.expires_at
    }
}

impl fmt::Debug for AccessToken {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("AccessToken")
            .field("value", &"[REDACTED]")
            .field("expires_at", &self.expires_at)
            .field("issued_at", &self.issued_at)
            .field("catalog_services", &self.catalog.len())
            .field("project_id", &self.project_id)
            .finish()
    }
}

/// Source of OpenStack authentication tokens.
///
/// Implementations are expected to cache tokens and serialize refreshes so
/// concurrent requests do not all authenticate at once.
#[async_trait]
pub trait TokenProvider: Send + Sync {
    async fn token(&self) -> Result<AccessToken, Error>;

    /// Drop a cached token after a service rejects it.
    async fn invalidate(&self, _token: &str) {}
}

/// A provider for an already obtained token. Catalog-based endpoint discovery
/// is unavailable with this provider, so endpoints must be overridden on the
/// [`crate::Session`].
pub struct StaticTokenProvider {
    token: AccessToken,
}

impl StaticTokenProvider {
    pub fn new(token: AccessToken) -> Self {
        Self { token }
    }

    pub fn from_value(value: impl Into<String>) -> Self {
        Self::new(AccessToken::new(
            value,
            Utc::now() + Duration::days(365),
            Vec::new(),
        ))
    }
}

#[async_trait]
impl TokenProvider for StaticTokenProvider {
    async fn token(&self) -> Result<AccessToken, Error> {
        Ok(self.token.clone())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn debug_redacts_token() {
        let token = AccessToken::new("super-secret", Utc::now(), Vec::new());
        let rendered = format!("{token:?}");
        assert!(!rendered.contains("super-secret"));
        assert!(rendered.contains("REDACTED"));
    }
}
