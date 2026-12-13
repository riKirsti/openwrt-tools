# Transport context is separate from the compatible per-network VPN toggle.
vpn_context() {
 VPN_BACKEND="${PROTON_CONTROLLER_BACKEND:-$(uci -q get exitnode.main.proton_backend || echo wireguard)}"
 case "$VPN_BACKEND" in
  wireguard) VPN_DEV=wg-proton; VPN_PROTOCOL=wireguard-udp;;
  stealth) VPN_DEV=pt-proton; VPN_PROTOCOL=stealth;;
  protun)
   VPN_DEV=pt-proton
   VPN_PROTOCOL="$(uci -q get exitnode.main.proton_protocol || echo stealth)"
   case "$VPN_PROTOCOL" in stealth|wireguard-udp|wireguard-tcp) ;; *) return 2;; esac
   ;;
  *) return 2;;
 esac
}
vpn_device_is_up() {
 ip -o link show dev "$1" 2>/dev/null | grep -Eq '<([^>]*,)?UP(,|>)'
}
vpn_engine_live() {
 local latest now pid boot instance configured fields ready protocol extra
 if [ "$VPN_BACKEND" = wireguard ]; then
  vpn_device_is_up wg-proton || return 1
  latest="$(wg show wg-proton latest-handshakes 2>/dev/null | awk '$2 > latest {latest=$2} END {print latest+0}')"
  now="$(date +%s)"; [ "$latest" -gt 0 ] && [ "$latest" -le "$now" ] && [ $((now-latest)) -le 180 ]; return
 fi
 [ -f "$PROTON_RUNTIME/stealth-wanted" ] && [ -s "$PROTON_RUNTIME/stealth-state.json" ] || return 1
 fields="$(jsonfilter -i "$PROTON_RUNTIME/stealth-state.json" -e '@.ready' -e '@.protocol' -e '@.monotonic' -e '@.boot_id' -e '@.instance' -e '@.pid')" || return 1
 {
  IFS= read -r ready && IFS= read -r protocol && IFS= read -r latest &&
   IFS= read -r boot && IFS= read -r instance && IFS= read -r pid &&
   ! IFS= read -r extra
 } <<EOF || return 1
$fields
EOF
 [ "$ready" = true ] && [ "$protocol" = "$VPN_PROTOCOL" ] || return 1
 unsigned_integer "$latest" || return 1
 now="$(monotonic_seconds)"; [ "$latest" -le "$now" ] && [ $((now-latest)) -le 3 ] || return 1
 [ "$boot" = "$(cat /proc/sys/kernel/random/boot_id)" ] || return 1
 configured="$(jsonfilter -i "$PROTON_RUNTIME/stealth.json" -e '@.status_instance')"
 [ -n "$instance" ] && [ "$instance" = "$configured" ] || return 1
 unsigned_integer "$pid" && [ "$pid" -gt 0 ] && kill -0 "$pid" 2>/dev/null || return 1
 [ "$(cat /proc/"$pid"/comm 2>/dev/null)" = protun-openwrt ] || return 1
 if [ "${1:-}" = identity ]; then printf '%s %s\n' "$pid" "$instance"; fi
}
vpn_engine_ready() {
 vpn_engine_live "${1:-}" || return 1
 vpn_device_is_up "$VPN_DEV"
}
vpn_ready() {
 local checked now identity fields health_pid health_instance extra
 identity="$(vpn_engine_ready identity)" || return 1
 [ "$VPN_BACKEND" != wireguard ] || return 0
 fields="$(jsonfilter -i "$PROTON_RUNTIME/stealth-health.json" -e '@.monotonic' -e '@.pid' -e '@.instance')" || return 1
 {
  IFS= read -r checked && IFS= read -r health_pid && IFS= read -r health_instance &&
   ! IFS= read -r extra
 } <<EOF || return 1
$fields
EOF
 unsigned_integer "$checked" && unsigned_integer "$health_pid" || return 1
 now="$(monotonic_seconds)"; [ "$checked" -le "$now" ] && [ $((now-checked)) -le 65 ] || return 1
 [ "$identity" = "$health_pid $health_instance" ]
}
vpn_reconcile() {
 local family rule
 [ "${1:-false}" = true ] && [ "$VPN_BACKEND" != wireguard ] || return 0
 for family in 4 6; do
  ip -"$family" route replace unreachable default table 620 metric 32000 || return 1
 done
 if ! ip link show dev "$VPN_DEV" >/dev/null 2>&1; then
  [ "${2:-}" != require-link ]
  return
 fi
 for family in 4 6; do
  ip -"$family" route replace default dev "$VPN_DEV" table 620 metric 10 || return 1
  rule="$(ip -"$family" rule show pref 10900 oif "$VPN_DEV" lookup 620)" || return 1
  if [ -z "$rule" ]; then
   ip -"$family" rule add pref 10900 oif "$VPN_DEV" lookup 620 || return 1
  fi
 done
}
vpn_context
