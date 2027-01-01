#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT="$(cd "$IOS_DIR/.." && pwd)"

TARGET="${1:-sim}"
CONFIG="${2:-Debug}"

usage() {
  echo "用法：bash ios/scripts/build.sh [sim|device] [Debug|Release]" >&2
}

if [[ "$TARGET" != "sim" && "$TARGET" != "device" ]]; then
  echo "未知构建目标：$TARGET" >&2
  usage
  exit 2
fi
if [[ "$CONFIG" != "Debug" && "$CONFIG" != "Release" ]]; then
  echo "未知构建配置：$CONFIG" >&2
  usage
  exit 2
fi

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

XCODEGEN="$(resolve_xcodegen)"
DERIVED_DATA="$ROOT/ios/build/DerivedData"

cd "$ROOT"
echo "==> 生成 Xcode 工程（$IOS_DIR/project.yml）"
"$XCODEGEN" generate --spec "$IOS_DIR/project.yml" --project "$IOS_DIR"

if [[ "$TARGET" == "sim" ]]; then
  echo "==> 构建 iOS Simulator（${CONFIG}）"
  xcrun xcodebuild \
    -project ios/BaiMao.xcodeproj \
    -scheme BaiMao \
    -configuration "$CONFIG" \
    -destination 'generic/platform=iOS Simulator' \
    -derivedDataPath "$DERIVED_DATA" \
    CODE_SIGNING_ALLOWED=NO \
    build
else
  echo "==> 构建 iOS 真机（${CONFIG}，自动签名）"
  xcrun xcodebuild \
    -project ios/BaiMao.xcodeproj \
    -scheme BaiMao \
    -configuration "$CONFIG" \
    -destination 'generic/platform=iOS' \
    -derivedDataPath "$DERIVED_DATA" \
    -allowProvisioningUpdates \
    -allowProvisioningDeviceRegistration \
    build
fi
