#!/usr/bin/env bash
# Downloads the exact versions of kind, kubectl and Helm that
# this project was tested with into .tools/bin, inside the project. Nothing is
# installed system-wide and nothing needs sudo.
#
# Each download is checked against a SHA-256 written in this file, not one
# fetched next to the download: if the download site were tampered with, a
# checksum from the same site could be tampered with too.
#
# For macOS (Apple silicon or Intel), which is what this project is built on,
# and Linux on x86-64, which is what the GitHub Actions runners use.
# cloud-provider-kind isn't downloaded: on macOS its program needs sudo, so
# k8s/up.sh runs its official container image instead.
set -euo pipefail

KIND_VERSION=v0.33.0
KUBECTL_VERSION=v1.37.4
HELM_VERSION=v4.3.3

cd "$(dirname "$0")/.."
BIN=.tools/bin
mkdir -p "$BIN"

case "$(uname -s)-$(uname -m)" in
  Darwin-arm64)
    OS=darwin
    ARCH=arm64
    KIND_SHA=0c8c7dbe5e23594a198b786c4bc13dacc101fa6196b0cb0b23a1ca44e61f4b4f
    KUBECTL_SHA=8d1fa50cc2f7d4bce004a0fd91c3e4d25cb4f8af4ba72c0ca2f6087c594b4e70
    HELM_SHA=f9159afca8952e25e7fd4f9b74b07cb402b11a6c38c5366f930cfd2ef27f5462
    ;;
  Darwin-x86_64)
    OS=darwin
    ARCH=amd64
    KIND_SHA=5a99f26f57246dc9319dd294803313197a0f34d33c525b3ea8b655db5916ece0
    KUBECTL_SHA=c05ca5243893c412800aae8f5fbec76408775bc4df5bff20c0d174cc8a51f410
    HELM_SHA=5507653dc84c6df03802241446486777b421737ea15cf16f5bc59db8b31244fe
    ;;
  Linux-x86_64)
    OS=linux
    ARCH=amd64
    KIND_SHA=aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
    KUBECTL_SHA=dbb78632a3ce9f64c5dbe98bf4200d3063ef67f806745cdf95caf0e1497f4ca8
    HELM_SHA=6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
    ;;
  *)
    echo "unsupported system: $(uname -s) on $(uname -m)" >&2
    exit 1
    ;;
esac

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# Downloads $1 to $2 and stops the script unless its SHA-256 is $3.
download_checked() {
  local url=$1
  local file=$2
  local expected=$3
  curl --fail --silent --show-error --location --proto '=https' --output "$file" "$url"
  local actual
  actual=$(shasum -a 256 "$file" | cut -d ' ' -f 1)
  if [ "$actual" != "$expected" ]; then
    echo "checksum mismatch for $url" >&2
    echo "  expected $expected" >&2
    echo "  got      $actual" >&2
    exit 1
  fi
}

echo "kind $KIND_VERSION"
download_checked \
  "https://github.com/kubernetes-sigs/kind/releases/download/$KIND_VERSION/kind-$OS-$ARCH" \
  "$TMP/kind" "$KIND_SHA"
install -m 0755 "$TMP/kind" "$BIN/kind"

echo "kubectl $KUBECTL_VERSION"
download_checked \
  "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/$OS/$ARCH/kubectl" \
  "$TMP/kubectl" "$KUBECTL_SHA"
install -m 0755 "$TMP/kubectl" "$BIN/kubectl"

echo "helm $HELM_VERSION"
download_checked \
  "https://get.helm.sh/helm-$HELM_VERSION-$OS-$ARCH.tar.gz" \
  "$TMP/helm.tar.gz" "$HELM_SHA"
tar -xzf "$TMP/helm.tar.gz" -C "$TMP"
install -m 0755 "$TMP/$OS-$ARCH/helm" "$BIN/helm"

echo "installed into $BIN. Add it to your PATH for this terminal with:"
echo "  export PATH=\"\$PWD/$BIN:\$PATH\""
