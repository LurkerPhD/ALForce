#!/usr/bin/env bash
# 重新生成 assets/ 下的流程图产物。
#
#   ./assets/rebuild-diagrams.sh
#
# 两条产物路径，**默认只跑第一条**（无网络、无需 draw.io 桌面版）：
#   ① drawio → SVG：drawio_render.py —— 用 drawio 自带的 viewer 在无头 Chromium 里
#      渲染、打印成矢量 PDF、再转 SVG，产出 .svg，Markdown 可直接渲染。
#   ② drawio → webp：需 draw.io 桌面版 + ImageMagick，产出高保真位图（可选，--webp）。
#
# 改完 *.drawio 后跑一次，提交 .svg（和可选的 .webp）。
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DO_WEBP=0
[[ "${1:-}" == "--webp" ]] && DO_WEBP=1

echo "▶ ① drawio → SVG（drawio_render.py）"
# 依赖：chromium（无头）、drawio 的 js/viewer-static.min.js、pdftocairo。
# 三者由脚本自动探测；缺失时脚本会报出缺哪一个、去哪儿找。
python3 "$HERE/drawio_render.py" "$HERE/corpus-pipeline.drawio" "$HERE/corpus-pipeline.svg"
python3 "$HERE/drawio_render.py" "$HERE/harness-control-plane.drawio" "$HERE/harness-control-plane.svg"
python3 "$HERE/drawio_render.py" "$HERE/test-verification.drawio" "$HERE/test-verification.svg"

if [[ "$DO_WEBP" == "1" ]]; then
  echo "▶ ② drawio → webp（需 draw.io 桌面版 + ImageMagick）"
  # 本机 drawio 的启动方式（Xwayland + 免沙箱）：
  #   DISPLAY=:0 XAUTHORITY=/run/user/1000/.mutter-Xwaylandauth.* \
  #     /tmp/squashfs-root/drawio -x -f png -s 2 --size diagram \
  #     -o OUT.png IN.drawio --no-sandbox
  # 导出时会打一行 "WARNING: radv is not a conformant Vulkan implementation"，无害。
  DRAWIO_BIN=${DRAWIO_BIN:-/tmp/squashfs-root/drawio}
  XWAYLAND_AUTH=$(ls /run/user/"$(id -u)"/.mutter-Xwaylandauth.* 2>/dev/null | head -1 || true)
  command -v convert >/dev/null || { echo "缺 ImageMagick (convert)" >&2; exit 1; }
  TMP_PNG=$(mktemp -t corpus_pipeline_export.XXXXXX.png)
  DISPLAY=${DISPLAY:-:0} XAUTHORITY=${XAUTHORITY:-$XWAYLAND_AUTH} \
    "$DRAWIO_BIN" -x -f png -s 2 --size diagram -o "$TMP_PNG" \
    "$HERE/corpus-pipeline.drawio" --no-sandbox
  convert "$TMP_PNG" -quality 85 -define webp:method=6 "$HERE/corpus-pipeline-full.webp"
  convert "$TMP_PNG" -resize 2200x -quality 90 -define webp:method=6 "$HERE/corpus-pipeline.webp"
  rm -f "$TMP_PNG"
  identify "$HERE/corpus-pipeline.webp" "$HERE/corpus-pipeline-full.webp"
fi

echo "完成。"
