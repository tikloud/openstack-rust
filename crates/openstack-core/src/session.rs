use std::collections::HashMap;
use std::sync::{Arc, RwLock};
use std::time::Duration;

use reqwest::header::{HeaderMap, HeaderName, HeaderValue};
use url::Url;

use crate::auth::TokenProvider;
use crate::catalog::{CatalogEndpoint, Interface};
use crate::Error;

const DEFAULT_USER_AGENT: &str = concat!("openstack-rust/", env!("CARGO_PKG_VERSION"));

/// Settings applied to the HTTP clients created by a [`Session`].
#[derive(Debug, Clone)]
pub struct SessionConfig {
    pub user_agent: String,
    pub timeout: Option<Duration>,
    pub interface: Interface,
    pub region: Option<String>,
    /// Project ID used by APIs such as Compute and Block Storage that carry
    /// the project in the request path. Taken from the token when available.
    pub project_id: Option<String>,
}

impl Default for SessionConfig {
    fn default() -> Self {
        Self {
            user_agent: DEFAULT_USER_AGENT.to_owned(),
            timeout: Some(Duration::from_secs(60)),
            interface: Interface::Public,
            region: None,
            project_id: None,
        }
    }
}

struct Inner {
    provider: Arc<dyn TokenProvider>,
    http: reqwest::Client,
    config: SessionConfig,
    overrides: RwLock<HashMap<String, Url>>,
}

/// A cloneable session combining authentication, HTTP settings and endpoint
/// discovery for any OpenStack service.
#[derive(Clone)]
pub struct Session {
    inner: Arc<Inner>,
}

impl Session {
    pub fn new(provider: Arc<dyn TokenProvider>) -> Result<Self, Error> {
        Self::with_config(provider, SessionConfig::default())
    }

    pub fn with_config(
        provider: Arc<dyn TokenProvider>,
        config: SessionConfig,
    ) -> Result<Self, Error> {
        let mut builder = reqwest::Client::builder().user_agent(&config.user_agent);
        if let Some(timeout) = config.timeout {
            builder = builder.timeout(timeout);
        }
        let http = builder.build()?;
        Ok(Self {
            inner: Arc::new(Inner {
                provider,
                http,
                config,
                overrides: RwLock::new(HashMap::new()),
            }),
        })
    }

    pub fn config(&self) -> &SessionConfig {
        &self.inner.config
    }

    pub fn http(&self) -> &reqwest::Client {
        &self.inner.http
    }

    pub async fn token(&self) -> Result<crate::AccessToken, Error> {
        self.inner.provider.token().await
    }

    pub async fn invalidate_token(&self, token: &str) {
        self.inner.provider.invalidate(token).await;
    }

    /// Override endpoint discovery for one service type.
    pub fn with_endpoint(self, service_type: &str, url: &str) -> Result<Self, Error> {
        let parsed = Url::parse(url)?;
        {
            let mut overrides = self
                .inner
                .overrides
                .write()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            overrides.insert(service_type.to_owned(), parsed);
        }
        Ok(self)
    }

    /// Resolve the first matching service type from the token catalog or an
    /// explicit endpoint override.
    pub async fn endpoint(&self, service_types: &[&str]) -> Result<Url, Error> {
        for service_type in service_types {
            let overridden = self
                .inner
                .overrides
                .read()
                .unwrap_or_else(|poisoned| poisoned.into_inner())
                .get(*service_type)
                .cloned();
            if let Some(url) = overridden {
                return Ok(url);
            }
        }

        let token = self.token().await?;
        let interface = self.inner.config.interface;
        let region = self.inner.config.region.as_deref();

        for service_type in service_types {
            let Some(service) = token
                .catalog
                .iter()
                .find(|service| service.service_type == *service_type)
            else {
                continue;
            };
            let endpoint = service
                .endpoints
                .iter()
                .find(|endpoint| endpoint_matches(endpoint, interface, region));
            if let Some(endpoint) = endpoint {
                return Ok(Url::parse(&endpoint.url)?);
            }
        }

        Err(Error::EndpointNotFound {
            service_type: service_types.join("/"),
            interface: interface.to_string(),
            region: region.map(str::to_owned),
        })
    }

    /// Resolve a service endpoint and remove a trailing version segment when
    /// the generated API paths already include that segment.
    pub async fn base_url(
        &self,
        service_types: &[&str],
        version_prefix: Option<&str>,
    ) -> Result<String, Error> {
        let mut url = self.endpoint(service_types).await?;
        if let Some(version) = version_prefix {
            let version = version.trim_matches('/');
            let mut segments: Vec<&str> = url
                .path_segments()
                .map(|segments| segments.filter(|part| !part.is_empty()).collect())
                .unwrap_or_default();
            if segments.last().copied() == Some(version) {
                segments.pop();
                let path = if segments.is_empty() {
                    "/".to_owned()
                } else {
                    format!("/{}", segments.join("/"))
                };
                url.set_path(&path);
            }
        }
        Ok(trim_url(url))
    }

    /// Return the service endpoint with the version segment and anything after
    /// it removed. Used by clients that must insert `{version}/{project_id}`
    /// before version-relative generated paths.
    pub async fn service_root(
        &self,
        service_types: &[&str],
        version_prefix: &str,
    ) -> Result<String, Error> {
        let mut url = self.endpoint(service_types).await?;
        let version = version_prefix.trim_matches('/');
        let mut segments: Vec<&str> = url
            .path_segments()
            .map(|segments| segments.filter(|part| !part.is_empty()).collect())
            .unwrap_or_default();
        if let Some(position) = segments.iter().position(|segment| *segment == version) {
            segments.truncate(position);
        }
        let path = if segments.is_empty() {
            "/".to_owned()
        } else {
            format!("/{}", segments.join("/"))
        };
        url.set_path(&path);
        url.set_query(None);
        url.set_fragment(None);
        Ok(trim_url(url))
    }

    /// Return the project ID from the current token or session configuration.
    pub async fn project_id(&self) -> Result<String, Error> {
        if let Some(project_id) = &self.inner.config.project_id {
            return Ok(project_id.clone());
        }
        match self.token().await?.project_id {
            Some(project_id) => Ok(project_id),
            None => Err(Error::Protocol(
                "a project-scoped token or SessionConfig.project_id is required".into(),
            )),
        }
    }

    /// Build an HTTP client whose default headers include the supplied token.
    ///
    /// OpenAPI Generator collapses Keystone's multiple `apiKey` security
    /// schemes into one field, which would send the token under unrelated
    /// headers. Supplying it as a default header avoids that and works for
    /// every generated service client.
    pub fn http_client_with_token(&self, token: &str) -> Result<reqwest::Client, Error> {
        let mut headers = HeaderMap::new();
        let value = HeaderValue::from_str(token)?;
        headers.insert(HeaderName::from_static("x-auth-token"), value);
        let mut builder = reqwest::Client::builder()
            .user_agent(&self.inner.config.user_agent)
            .default_headers(headers);
        if let Some(timeout) = self.inner.config.timeout {
            builder = builder.timeout(timeout);
        }
        Ok(builder.build()?)
    }
}

fn trim_url(url: Url) -> String {
    let trimmed = url.as_str().trim_end_matches('/').to_owned();
    if trimmed.is_empty() || trimmed == url.origin().ascii_serialization() && url.path() == "/" {
        let origin = url.origin().ascii_serialization();
        return origin;
    }
    trimmed
}

fn endpoint_matches(
    endpoint: &CatalogEndpoint,
    interface: Interface,
    region: Option<&str>,
) -> bool {
    if !endpoint.interface.eq_ignore_ascii_case(interface.as_str()) {
        return false;
    }
    match region {
        None => true,
        Some(region) => {
            endpoint.region.as_deref() == Some(region)
                || endpoint.region_id.as_deref() == Some(region)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::auth::{AccessToken, StaticTokenProvider};
    use crate::catalog::CatalogService;
    use chrono::{Duration as ChronoDuration, Utc};

    fn session_with_catalog(catalog: Vec<CatalogService>) -> Session {
        let token = AccessToken::new("token", Utc::now() + ChronoDuration::hours(1), catalog);
        Session::new(Arc::new(StaticTokenProvider::new(token))).unwrap()
    }

    #[tokio::test]
    async fn selects_interface_and_region() {
        let catalog = vec![CatalogService {
            id: None,
            service_type: "compute".into(),
            name: Some("nova".into()),
            endpoints: vec![
                CatalogEndpoint {
                    id: None,
                    interface: "public".into(),
                    region: Some("RegionOne".into()),
                    region_id: None,
                    url: "https://public.example.com/v2.1/".into(),
                },
                CatalogEndpoint {
                    id: None,
                    interface: "internal".into(),
                    region: Some("RegionTwo".into()),
                    region_id: None,
                    url: "https://internal.example.com/v2.1/".into(),
                },
            ],
        }];
        let session = session_with_catalog(catalog);
        let base = session.base_url(&["compute"], Some("v2.1")).await.unwrap();
        assert_eq!(base, "https://public.example.com");
    }

    #[tokio::test]
    async fn override_wins_without_catalog() {
        let provider = Arc::new(StaticTokenProvider::from_value("token"));
        let session = Session::new(provider)
            .unwrap()
            .with_endpoint("identity", "https://keystone.example.com/v3")
            .unwrap();
        let base = session.base_url(&["identity"], Some("v3")).await.unwrap();
        assert_eq!(base, "https://keystone.example.com");
    }

    #[tokio::test]
    async fn service_root_removes_version_and_project_segments() {
        let catalog = vec![CatalogService {
            id: None,
            service_type: "volumev3".into(),
            name: Some("cinderv3".into()),
            endpoints: vec![CatalogEndpoint {
                id: None,
                interface: "public".into(),
                region: Some("RegionOne".into()),
                region_id: None,
                url: "https://block.example.com/v3/0123456789abcdef0123456789abcdef".into(),
            }],
        }];
        let session = session_with_catalog(catalog);
        let root = session.service_root(&["volumev3"], "v3").await.unwrap();
        assert_eq!(root, "https://block.example.com");
    }

    #[tokio::test]
    async fn reports_missing_endpoint() {
        let session = session_with_catalog(Vec::new());
        let error = session.endpoint(&["image"]).await.unwrap_err();
        assert!(matches!(error, Error::EndpointNotFound { .. }));
    }

    #[test]
    fn token_header_client_rejects_invalid_header_values() {
        let provider = Arc::new(StaticTokenProvider::from_value("token"));
        let session = Session::new(provider).unwrap();
        assert!(session.http_client_with_token("bad\nvalue").is_err());
        assert!(session.http_client_with_token("abc").is_ok());
    }
}
