# Grass Desktop node (grass.io) – a hivatalos Linux telepítőből, böngészős (noVNC) felülettel
FROM jlesage/baseimage-gui:ubuntu-24.04-v4
# a Grass csomag függőségei (a .deb "Depends" sora; az appindicatort a program futás közben tölti be) + a frissítő segédei
RUN add-pkg ca-certificates curl python3 libayatana-appindicator3-1 libwebkit2gtk-4.1-0 libgtk-3-0t64
COPY grass-update.sh /usr/local/bin/grass-update
RUN chmod 755 /usr/local/bin/grass-update && /usr/local/bin/grass-update --build
COPY startapp.sh /startapp.sh
COPY grass-init.sh /etc/cont-init.d/55-grass-update.sh
RUN chmod 755 /startapp.sh /etc/cont-init.d/55-grass-update.sh && set-cont-env APP_NAME "Grass"
