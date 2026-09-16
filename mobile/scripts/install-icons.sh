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
  <path android:strokeColor="#00e200" android:strokeWidth="5.5" android:fillColor="#00000000"
        android:pathData="M54,54 m-30,0 a30,30 0 1,1 60,0 a30,30 0 1,1 -60,0"/>
  <path android:strokeColor="#008a2b" android:strokeWidth="3.5" android:fillColor="#00000000"
        android:pathData="M54,54 m-14,0 a14,14 0 1,1 28,0 a14,14 0 1,1 -28,0"/>
  <path android:strokeColor="#00e200" android:strokeWidth="5.5" android:fillColor="#00000000"
        android:pathData="M54,54 L79.5,28.5"/>
  <path android:fillColor="#00e200" android:pathData="M54,54 m-3,0 a3,3 0 1,1 6,0 a3,3 0 1,1 -6,0"/>
</vector>
EOF

cat > "$RES/drawable/ic_launcher_monochrome.xml" <<'EOF'
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="108dp" android:height="108dp"
    android:viewportWidth="108" android:viewportHeight="108">
  <path android:strokeColor="#ffffff" android:strokeWidth="5.5" android:fillColor="#00000000"
        android:pathData="M54,54 m-30,0 a30,30 0 1,1 60,0 a30,30 0 1,1 -60,0"/>
  <path android:strokeColor="#ffffff" android:strokeWidth="3.5" android:fillColor="#00000000"
        android:pathData="M54,54 m-14,0 a14,14 0 1,1 28,0 a14,14 0 1,1 -28,0"/>
  <path android:strokeColor="#ffffff" android:strokeWidth="5.5" android:fillColor="#00000000"
        android:pathData="M54,54 L79.5,28.5"/>
  <path android:fillColor="#ffffff" android:pathData="M54,54 m-3,0 a3,3 0 1,1 6,0 a3,3 0 1,1 -6,0"/>
</vector>
EOF

echo "Icons installed into $RES"