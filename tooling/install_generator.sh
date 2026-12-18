#!/usr/bin/env bash
set -euo pipefail

VERSION="${OPENAPI_GENERATOR_VERSION:-7.28.0}"
SHA256="${OPENAPI_GENERATOR_SHA256:-5790e99b92fb0d3c423aebe524222fbb7b835e7088bafcc4f241f93f73845b00}"
DEST="${1:-${RUNNER_TEMP:-/tmp}/openapi-generator-cli-${VERSION}.jar}"
URL="https://repo1.maven.org/maven2/org/openapitools/openapi-generator-cli/${VERSION}/openapi-generator-cli-${VERSION}.jar"

if [[ ! -f "$DEST" ]]; then
  curl --fail --location --silent --show-error "$URL" --output "$DEST"
fi

if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL="$(sha256sum "$DEST" | awk '{print $1}')"
else
  ACTUAL="$(shasum -a 256 "$DEST" | awk '{print $1}')"
fi

if [[ "$ACTUAL" != "$SHA256" ]]; then
  echo "openapi-generator checksum mismatch: expected $SHA256, got $ACTUAL" >&2
  exit 1
fi

echo "$DEST"
