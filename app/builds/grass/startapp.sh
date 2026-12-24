#!/bin/sh
export HOME=/config
export WEBKIT_DISABLE_COMPOSITING_MODE=1 WEBKIT_DISABLE_DMABUF_RENDERER=1
exec /usr/bin/grass-desktop
