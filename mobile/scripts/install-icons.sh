#!/usr/bin/env bash
# Install generated icons into the Capacitor Android project (run AFTER `npx cap add android`).
# Also writes the adaptive-icon background/foreground drawables.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MOBILE="$(cd "$HERE/.." && pwd)"
ASSETS="$MOBILE/assets"
RES="$MOBILE/android/app/src/main/res"

if [ ! -d "$RES" ]; then
  echo "error: $RES not found - run 'npx cap add android' first" >&2
  exit 1
fi

for d in mdpi hdpi xhdpi xxhdpi xxxhdpi; do
  cp "$ASSETS/android/$d/ic_launcher.png" "$RES/mipmap-$d/ic_launcher.png"
  cp "$ASSETS/android/$d/ic_launcher_round.png" "$RES/mipmap-$d/ic_launcher_round.png"
done

cat > "$RES/drawable/ic_launcher_background.xml" <<'EOF'
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="108dp" android:height="108dp"
    android:viewportWidth="108" android:viewportHeight="108">
  <path android:fillColor="#000000" android:pathData="M0,0h108v108h-108z"/>
</vector>
EOF

cat > "$RES/drawable/ic_launcher_foreground.xml" <<'EOF'
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="108dp" android:height="108dp"
    android:viewportWidth="108" android:viewportHeight="108">
  <path android:strokeColor="#00ff00" android:strokeWidth="2.2" android:fillColor="#00000000"
        android:pathData="M54,54 m-24,0 a24,24 0 1,1 48,0 a24,24 0 1,1 -48,0"/>
  <path android:strokeColor="#008a2b" android:strokeWidth="1.4" android:fillColor="#00000000"
        android:pathData="M54,54 m-11,0 a11,11 0 1,1 22,0 a11,11 0 1,1 -22,0"/>
  <path android:strokeColor="#00ff00" android:strokeWidth="2.2" android:fillColor="#00000000"
        android:pathData="M54,54 L78,30"/>
  <path android:fillColor="#00ff00" android:pathData="M53,53 m-2,0 a2,2 0 1,0 4,0 a2,2 0 1,0 -4,0"/>
</vector>
EOF

echo "Icons installed into $RES"