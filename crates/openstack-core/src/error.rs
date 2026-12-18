use std::fmt;

use reqwest::StatusCode;
use serde_json::Value;

/// Errors returned by the shared OpenStack client layer.
#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("HTTP request failed: {0}")]
    Http(#[from] reqwest::Error),
    #[error("invalid URL: {0}")]
    Url(#[from] url::ParseError),
    #[error("invalid header value: {0}")]
    Header(#[from] reqwest::header::InvalidHeaderValue),
    #[error("authentication failed: {0}")]
    Auth(String),
    #[error("{0}")]
    Api(#[from] ApiError),
    #[error("no {interface} endpoint for service type {service_type:?}")]
    EndpointNotFound {
        service_type: String,
        interface: String,
        region: Option<String>,
    },
    #[error("protocol error: {0}")]
    Protocol(String),
    #[error("could not decode JSON: {0}")]
    Json(#[from] serde_json::Error),
}

/// An error response returned by an OpenStack service.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ApiError {
    pub status: StatusCode,
    pub message: String,
    pub title: Option<String>,
    pub code: Option<u16>,
    pub request_id: Option<String>,
}

impl ApiError {
    /// Parse an OpenStack error body while retaining the HTTP status and
    /// request identifier. OpenStack services use several error envelopes, so
    /// this is intentionally tolerant and falls back to the raw body.
    pub fn from_body(status: StatusCode, request_id: Option<String>, body: &str) -> Self {
        let parsed = serde_json::from_str::<Value>(body).ok();
        let error = parsed.as_ref().and_then(|value| value.get("error"));
        let message = error
            .and_then(|value| value.get("message"))
            .or_else(|| parsed.as_ref().and_then(|value| value.get("message")))
            .and_then(Value::as_str)
            .map(str::to_owned)
            .unwrap_or_else(|| {
                let trimmed = body.trim();
                if trimmed.is_empty() {
                    status
                        .canonical_reason()
                        .unwrap_or("request failed")
                        .to_owned()
                } else {
                    trimmed.chars().take(512).collect()
                }
            });
        let title = error
            .and_then(|value| value.get("title"))
            .and_then(Value::as_str)
            .map(str::to_owned);
        let code = error
            .and_then(|value| value.get("code"))
            .and_then(|value| value.as_u64())
            .and_then(|value| u16::try_from(value).ok());
        Self {
            status,
            message,
            title,
            code,
            request_id,
        }
    }
}

impl fmt::Display for ApiError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "OpenStack API error ({})", self.status.as_u16())?;
        if let Some(title) = &self.title {
            write!(f, " {title}")?;
        }
        write!(f, ": {}", self.message)?;
        if let Some(request_id) = &self.request_id {
            write!(f, " [request_id={request_id}]")?;
        }
        Ok(())
    }
}

impl std::error::Error for ApiError {}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_openstack_error_envelope() {
        let error = ApiError::from_body(
            StatusCode::UNAUTHORIZED,
            Some("req-1".into()),
            r#"{"error":{"code":401,"title":"Unauthorized","message":"Invalid token"}}"#,
        );
        assert_eq!(error.status, StatusCode::UNAUTHORIZED);
        assert_eq!(error.message, "Invalid token");
        assert_eq!(error.title.as_deref(), Some("Unauthorized"));
        assert_eq!(error.code, Some(401));
        assert_eq!(error.request_id.as_deref(), Some("req-1"));
    }

    #[test]
    fn falls_back_to_raw_body() {
        let error = ApiError::from_body(StatusCode::BAD_GATEWAY, None, "upstream unavailable");
        assert_eq!(error.message, "upstream unavailable");
    }
}
