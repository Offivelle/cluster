#!/bin/sh
# Build "Offivelle Cluster.app" into ./build (needs the Xcode command line tools).
# Releases ship it built (scripts/release.sh), so people's Macs never run this.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
app="$here/build/Offivelle Cluster.app"
# The version shown in Finder: the project's own, read from its source when it is there.
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/../src/orchard/__init__.py" 2>/dev/null || true)
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
# The app icon and the menu-bar robot (black on clear: macOS tints it for light and dark).
cp "$here/AppIcon.icns" "$here/menubarTemplate.png" "$here/menubarTemplate@2x.png" "$app/Contents/Resources/"
swiftc -O -parse-as-library -target arm64-apple-macos14 -o "$app/Contents/MacOS/OffivelleClusterMenu" "$here/OffivelleClusterMenu.swift"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Offivelle Cluster</string>
  <key>CFBundleIdentifier</key><string>com.offivelle.cluster.menu</string>
  <key>CFBundleExecutable</key><string>OffivelleClusterMenu</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${version:-0}</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST
codesign --force --sign - "$app" >/dev/null
echo "Built: $app"
