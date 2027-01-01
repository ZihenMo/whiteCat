#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT="$(cd "$IOS_DIR/.." && pwd)"

fail() {
  echo "❌ iOS 测试脚本失败：$1" >&2
  exit 1
}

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

echo "==> 1/4 生成 Xcode 工程"
"$XCODEGEN" generate --spec "$IOS_DIR/project.yml" --project "$IOS_DIR"

echo "==> 2/4 运行 BaiMaoCore XCTest（xcrun swift test）"
xcrun swift test --package-path "$ROOT/ios/BaiMaoCore"

echo "==> 3/4 构建 iOS Simulator Debug"
bash "$SCRIPT_DIR/build.sh" sim Debug

echo "==> 4/4 断言构建产物 Info.plist"
APP="$DERIVED_DATA/Build/Products/Debug-iphonesimulator/BaiMao.app"
PLIST="$APP/Info.plist"
PLIST_BUDDY="/usr/libexec/PlistBuddy"

if [[ ! -f "$PLIST" ]]; then
  fail "未找到构建产物 Info.plist：$PLIST"
fi

print_key() {
  "$PLIST_BUDDY" -c "Print :$1" "$PLIST" 2>/dev/null || true
}

DISPLAY_NAME="$(print_key CFBundleDisplayName)"
if [[ "$DISPLAY_NAME" != "白猫" ]]; then
  fail "CFBundleDisplayName 期望为 白猫，实际为 '$DISPLAY_NAME'"
fi
echo "✅ CFBundleDisplayName = 白猫"

MIC_DESC="$(print_key NSMicrophoneUsageDescription)"
if [[ -z "$MIC_DESC" ]]; then
  fail "缺少 NSMicrophoneUsageDescription"
fi
echo "✅ NSMicrophoneUsageDescription = $MIC_DESC"

LOCAL_DESC="$(print_key NSLocalNetworkUsageDescription)"
if [[ -z "$LOCAL_DESC" ]]; then
  fail "缺少 NSLocalNetworkUsageDescription"
fi
echo "✅ NSLocalNetworkUsageDescription = $LOCAL_DESC"

ATS_LOCAL="$(print_key NSAppTransportSecurity:NSAllowsLocalNetworking)"
if [[ "$ATS_LOCAL" != "true" ]]; then
  fail "NSAppTransportSecurity.NSAllowsLocalNetworking 期望为 true，实际为 '$ATS_LOCAL'"
fi
echo "✅ NSAppTransportSecurity.NSAllowsLocalNetworking = true"

ATS_ARBITRARY="$("$PLIST_BUDDY" -c "Print :NSAppTransportSecurity:NSAllowsArbitraryLoads" "$PLIST" 2>/dev/null || true)"
if [[ "$ATS_ARBITRARY" == "true" ]]; then
  fail "NSAllowsArbitraryLoads 不得为 true"
fi
echo "✅ NSAppTransportSecurity 未开启 NSAllowsArbitraryLoads"

ORIENTATIONS="$(plutil -extract UISupportedInterfaceOrientations json -o - "$PLIST" 2>/dev/null || true)"
NORMALIZED_ORIENTATIONS="$(echo "$ORIENTATIONS" | tr -d '[:space:]')"
if [[ "$NORMALIZED_ORIENTATIONS" != '["UIInterfaceOrientationPortrait"]' ]]; then
  fail "UISupportedInterfaceOrientations 期望仅竖屏，实际为 $ORIENTATIONS"
fi
echo "✅ UISupportedInterfaceOrientations 仅竖屏"

echo "✅ iOS 全部本地测试与断言通过"
