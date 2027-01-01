#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT="$(cd "$IOS_DIR/.." && pwd)"

DEVICE_BUILD=0
for arg in "$@"; do
  case "$arg" in
    --device-build) DEVICE_BUILD=1 ;;
    *)
      echo "未知参数：${arg}（用法：bash ios/scripts/verify_signing.sh [--device-build]）" >&2
      exit 2
      ;;
  esac
done

resolve_xcodegen() {
  if command -v xcodegen >/dev/null 2>&1; then
    command -v xcodegen
    return 0
  fi
  if [[ -x /opt/homebrew/bin/xcodegen ]]; then
    echo /opt/homebrew/bin/xcodegen
    return 0
  fi
  echo "未找到 xcodegen，请先执行 brew install xcodegen" >&2
  return 1
}

fail() {
  echo "❌ 自动签名校验失败：$1" >&2
  exit 1
}

XCODEGEN="$(resolve_xcodegen)"
DERIVED_DATA="$ROOT/ios/build/DerivedData"

cd "$ROOT"
echo "==> 生成 Xcode 工程"
"$XCODEGEN" generate --spec "$IOS_DIR/project.yml" --project "$IOS_DIR"

echo "==> 读取 iphoneos 构建设置"
SETTINGS_FILE="$(mktemp -t baimao_signing_settings)"
trap 'rm -f "$SETTINGS_FILE"' EXIT
xcrun xcodebuild \
  -project ios/BaiMao.xcodeproj \
  -scheme BaiMao \
  -sdk iphoneos \
  -configuration Debug \
  -showBuildSettings 2>/dev/null > "$SETTINGS_FILE"

get_setting() {
  awk -v key="$1" '
    {
      line = $0
      sub(/^[ \t]+/, "", line)
      idx = index(line, " = ")
      if (idx > 0) {
        name = substr(line, 1, idx - 1)
        if (name == key) {
          value = substr(line, idx + 3)
          gsub(/^[ \t]+|[ \t]+$/, "", value)
          print value
          exit
        }
      }
    }
  ' "$SETTINGS_FILE"
}

assert_setting() {
  local key="$1"
  local expected="$2"
  local actual
  actual="$(get_setting "$key")"
  if [[ "$actual" != "$expected" ]]; then
    fail "$key 期望为 '$expected'，实际为 '$actual'"
  fi
  echo "✅ $key = $actual"
}

assert_setting CODE_SIGN_STYLE "Automatic"
assert_setting DEVELOPMENT_TEAM "9C9K388S8H"
assert_setting PRODUCT_BUNDLE_IDENTIFIER "com.yonghongshi.baimao"

SIGN_IDENTITY="$(get_setting CODE_SIGN_IDENTITY | tr -d '\"')"
if [[ -z "$SIGN_IDENTITY" ]]; then
  fail "CODE_SIGN_IDENTITY 为空（自动签名未生效）"
fi
echo "✅ CODE_SIGN_IDENTITY = $SIGN_IDENTITY"

echo "✅ 自动签名构建设置校验通过"

if [[ "$DEVICE_BUILD" -eq 1 ]]; then
  echo "==> 执行真机自动签名构建（-allowProvisioningUpdates -allowProvisioningDeviceRegistration）"
  bash "$SCRIPT_DIR/build.sh" device Debug

  APP="$DERIVED_DATA/Build/Products/Debug-iphoneos/BaiMao.app"
  if [[ ! -d "$APP" ]]; then
    fail "未找到真机构建产物：$APP"
  fi
  echo "✅ 真机构建产物存在：$APP"

  CODESIGN_OUTPUT="$(codesign -dv --verbose=4 "$APP" 2>&1 || true)"
  if ! grep -q 'TeamIdentifier=9C9K388S8H' <<< "$CODESIGN_OUTPUT"; then
    echo "$CODESIGN_OUTPUT" >&2
    fail "codesign 输出未包含 TeamIdentifier=9C9K388S8H"
  fi
  if ! grep -q 'Authority=Apple Development' <<< "$CODESIGN_OUTPUT"; then
    echo "$CODESIGN_OUTPUT" >&2
    fail "codesign 输出未包含 Authority=Apple Development"
  fi
  echo "✅ codesign 签名信息包含 TeamIdentifier=9C9K388S8H 与 Authority=Apple Development"
  echo "✅ 真机自动签名构建校验通过"
fi
