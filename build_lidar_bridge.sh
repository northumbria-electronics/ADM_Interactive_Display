#!/usr/bin/env bash
# Rebuild the RPLIDAR SDK and the ADM LiDAR bridge on the Raspberry Pi.
# Only needed if the bundled aarch64 binary does not run on your OS image.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SDK="$ROOT/hardware/rplidar_sdk"
OUT="$SDK/output/Linux/Release"

command -v g++ >/dev/null || { echo "g++ not found: sudo apt install build-essential"; exit 1; }

make -C "$SDK/sdk" -j"$(nproc)"
g++ -O2 -std=c++14 -pthread \
    -I"$SDK/sdk/include" -I"$SDK/sdk/src" \
    "$ROOT/hardware/adm_lidar_bridge.cpp" \
    "$OUT/libsl_lidar_sdk.a" \
    -o "$OUT/adm_lidar_bridge"
chmod 755 "$OUT/adm_lidar_bridge"
echo "Built $OUT/adm_lidar_bridge"
