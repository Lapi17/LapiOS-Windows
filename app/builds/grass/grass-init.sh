#!/bin/sh
# during startup: if there is a newer version on grass.io, we update (if an error occurs, the existing one continues to run)
/usr/local/bin/grass-update || true
