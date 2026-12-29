#!/bin/bash
# One-time install of the Marley API (login server for the app) and HTTPS for marleyandme.in
# Run on EC2 from ~/Marley:   bash install_api.sh
set -e
DOMAIN="marleyandme.in"
D="$HOME/Marley"
cd "$D"
[ -f marley_api.py ] || { echo "marley_api.py is not here; run: git pull && unzip -o marley_server.zip && bash update.sh"; exit 1; }

echo "1/4 installing Python packages"
venv/bin/pip install -q -r requirements.txt

echo "2/4 creating the API service"
sudo tee /etc/systemd/system/marley-api.service >/dev/null <<UNIT
[Unit]
Description=Marley API
After=network-online.target

[Service]
User=$USER
WorkingDirectory=$D
ExecStart=$D/venv/bin/waitress-serve --listen=127.0.0.1:8787 marley_api:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now marley-api

echo "3/4 installing Caddy (it gets the free HTTPS certificate by itself)"
case "$(uname -m)" in x86_64) A=amd64;; aarch64) A=arm64;; *) echo "unknown CPU $(uname -m)"; exit 1;; esac
if [ ! -x /usr/local/bin/caddy ]; then
  curl -fsSL "https://caddyserver.com/api/download?os=linux&arch=$A" -o /tmp/caddy
  sudo install -m 755 /tmp/caddy /usr/local/bin/caddy
fi
sudo setcap 'cap_net_bind_service=+ep' /usr/local/bin/caddy
id caddy >/dev/null 2>&1 || sudo useradd --system --home /var/lib/caddy --shell /sbin/nologin caddy
sudo mkdir -p /etc/caddy /var/lib/caddy
sudo chown -R caddy:caddy /var/lib/caddy
sudo tee /etc/caddy/Caddyfile >/dev/null <<CF
$DOMAIN {
	reverse_proxy 127.0.0.1:8787
}
www.$DOMAIN {
	redir https://$DOMAIN{uri} permanent
}
CF
sudo tee /etc/systemd/system/caddy.service >/dev/null <<UNIT
[Unit]
Description=Caddy web server
After=network-online.target

[Service]
User=caddy
Group=caddy
Environment=XDG_DATA_HOME=/var/lib/caddy XDG_CONFIG_HOME=/var/lib/caddy
ExecStart=/usr/local/bin/caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
Restart=on-failure
LimitNOFILE=1048576

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now caddy

echo "4/4 checking"
sleep 6
systemctl is-active marley-api caddy
curl -s http://127.0.0.1:8787/api/health; echo
echo "From your phone browser open https://$DOMAIN/api/health  (you should see {\"ok\":true})"
