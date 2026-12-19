#!/usr/bin/env bash
set -euo pipefail

VERSION="${OPENAPI_GENERATOR_VERSION:-7.28.0}"
SHA256="${OPENAPI_GENERATOR_SHA256:-5790e99b92fb0d3c423aebe524222fbb7b835e7088bafcc4f241f93f73845b00}"
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/openapi-generator-cli"
DEST="${1:-${CACHE_DIR}/openapi-generator-cli-${VERSION}.jar}"
URL="${OPENAPI_GENERATOR_URL:-https://github.com/OpenAPITools/openapi-generator/releases/download/v${VERSION}/openapi-generator-cli-${VERSION}.jar}"

verify() {
  if command -v sha256sum >/dev/null 2>&1; then
    ACTUAL="$(sha256sum "$DEST" | awk '{print $1}')"
  else
    ACTUAL="$(shasum -a 256 "$DEST" | awk '{print $1}')"
  fi
}

if [[ -f "$DEST" ]]; then
  verify
  if [[ "$ACTUAL" != "$SHA256" ]]; then
    rm -f "$DEST"
  fi
fi

if [[ ! -f "$DEST" ]]; then
  mkdir -p "$(dirname "$DEST")"
  TMP="${DEST}.download.$$"
  trap 'rm -f "$TMP"' EXIT
  # Release assets are not rate-limited like Maven Central; still retry transient failures.
  curl --fail --location --silent --show-error \
    --retry 6 --retry-delay 5 --retry-max-time 180 --retry-all-errors \
    "$URL" --output "$TMP"
  verify_tmp() {
    if command -v sha256sum >/dev/null 2>&1; then
      ACTUAL="$(sha256sum "$TMP" | awk '{print $1}')"
    else
      ACTUAL="$(shasum -a 256 "$TMP" | awk '{print $1}')"
    fi
  }
  verify_tmp
  if [[ "$ACTUAL" != "$SHA256" ]]; then
    echo "openapi-generator checksum mismatch: expected $SHA256, got $ACTUAL" >&2
    exit 1
  fi
  mv "$TMP" "$DEST"
  trap - EXIT
fi

echo "$DEST"
