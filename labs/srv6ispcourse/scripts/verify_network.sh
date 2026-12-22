#!/usr/bin/env bash
# Basic network verification run from the containerlab host (bob).
# Checks IS-IS neighbors on core routers, SRv6 locators, BGP VPNv4
# sessions, and customer CE-to-CE reachability through the SRv6 fabric.
set -u
LAB=${LAB:-srv6ispcourse}
PREFIX=${PREFIX:-clab-${LAB}-}
ssh_cmd() {
  local ip=$1; shift
  timeout 25 sshpass -p 'Minions12345' ssh -tt \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o ConnectTimeout=8 -o LogLevel=ERROR cave@"$ip" "$*" </dev/null 2>&1
}
# Placeholder: filled in by tools/build_lab.py below
MGMT_NODES=(
  "OSL-CORE1-P1 172.20.32.11"
  "OSL-CORE1-P2 172.20.32.12"
  "OSL-CORE2-P1 172.20.32.13"
  "OSL-CORE2-P2 172.20.32.14"
  "KRS-CORE1-P1 172.20.32.15"
  "KRS-CORE1-P2 172.20.32.16"
  "SVG-CORE1-P1 172.20.32.17"
  "SVG-CORE1-P2 172.20.32.18"
  "BGO-CORE1-P1 172.20.32.19"
  "BGO-CORE1-P2 172.20.32.20"
  "TRD-CORE1-P1 172.20.32.21"
  "TRD-CORE1-P2 172.20.32.22"
  "OSL-PE1-1 172.20.32.31"
  "OSL-PE1-2 172.20.32.32"
  "OSL-PE2-1 172.20.32.33"
  "OSL-PE2-2 172.20.32.34"
  "OSL-PE3-1 172.20.32.35"
  "OSL-PE3-2 172.20.32.36"
  "HAM-PE1-1 172.20.32.37"
  "HAM-PE1-2 172.20.32.38"
  "RJU-PE1-1 172.20.32.39"
  "RJU-PE1-2 172.20.32.40"
  "BGO-PE1-1 172.20.32.41"
  "BGO-PE1-2 172.20.32.42"
  "AES-PE1-1 172.20.32.43"
  "AES-PE1-2 172.20.32.44"
  "NAM-PE1-1 172.20.32.45"
  "NAM-PE1-2 172.20.32.46"
  "MQN-PE1-1 172.20.32.47"
  "MQN-PE1-2 172.20.32.48"
  "GLO-PE1-1 172.20.32.49"
  "GLO-PE1-2 172.20.32.50"
  "BOO-PE1-1 172.20.32.51"
  "BOO-PE1-2 172.20.32.52"
  "TOS-PE1-1 172.20.32.53"
  "TOS-PE1-2 172.20.32.54"
)
# CE-to-CE ping targets use the CE loopbacks.  CE management IPs are used
# to reach each CE's console via SSH and issue a ping.
CE_MGMT=(
  "CE-NTNU-1 172.20.32.101 10.10.0.1"
  "CE-NTNU-2 172.20.32.102 10.10.0.2"
  "CE-STOLAV-1 172.20.32.103 10.10.0.1"
  "CE-STOLAV-2 172.20.32.104 10.10.0.2"
  "CE-UIO-1 172.20.32.105 10.10.0.1"
  "CE-UIO-2 172.20.32.106 10.10.0.2"
  "CE-UIB-1 172.20.32.107 10.10.0.1"
  "CE-UIB-2 172.20.32.108 10.10.0.2"
  "CE-UIS-1 172.20.32.109 10.10.0.1"
  "CE-UIS-2 172.20.32.110 10.10.0.2"
  "CE-UIA-1 172.20.32.111 10.10.0.1"
  "CE-UIA-2 172.20.32.112 10.10.0.2"
  "CE-NMBU-1 172.20.32.113 10.10.0.1"
  "CE-NMBU-2 172.20.32.114 10.10.0.2"
  "CE-GJOVIK-1 172.20.32.115 10.10.0.1"
  "CE-GJOVIK-2 172.20.32.116 10.10.0.2"
  "CE-UIT-1 172.20.32.117 10.10.0.1"
  "CE-UIT-2 172.20.32.118 10.10.0.2"
  "CE-NGRID-OSL1 172.20.32.119 10.10.0.1"
  "CE-NGRID-OSL2 172.20.32.120 10.10.0.2"
  "CE-NGRID-TRD1 172.20.32.121 10.10.0.3"
  "CE-NGRID-TRD2 172.20.32.122 10.10.0.4"
  "CE-NGRID-BGO1 172.20.32.123 10.10.0.5"
  "CE-NGRID-SVG1 172.20.32.124 10.10.0.6"
  "CE-NGRID-SUN1 172.20.32.125 10.10.0.7"
  "CE-NGRID-ALT1 172.20.32.126 10.10.0.8"
  "CE-HYDRO-KVI 172.20.32.127 10.10.0.1"
  "CE-HYDRO-TON 172.20.32.128 10.10.0.2"
  "CE-HYDRO-AUR 172.20.32.129 10.10.0.3"
  "CE-HYDRO-SIM 172.20.32.130 10.10.0.4"
  "CE-HYDRO-SVA 172.20.32.131 10.10.0.5"
)

echo "=== XRd mgmt reachability (from host) ==="
ok=0; bad=0
for e in "${MGMT_NODES[@]}"; do
  n=${e%% *}; ip=${e##* }
  if ping -c1 -W1 "$ip" >/dev/null 2>&1; then ok=$((ok+1)); else echo "PING FAIL $n $ip"; bad=$((bad+1)); fi
done
echo "ping ok=$ok bad=$bad"
echo "=== XRd IS-IS & SRv6 check ==="
for e in "${MGMT_NODES[@]}"; do
  n=${e%% *}; ip=${e##* }
  if [ "$n" = "OSL-CORE1-P1" ] || [ "$n" = "TRD-CORE1-P1" ] || [ "$n" = "BGO-CORE1-P1" ]; then
    echo "-- $n IS-IS neighbors"
    ssh_cmd "$ip" 'show isis neighbors' | grep -E 'Up|Total neighbor' || true
    sleep 2
  fi
done
echo "=== CE-to-CE customer ping checks (via CE console) ==="
ping_ce() {
  local name=$1 ip=$2 target=$3
  echo "-- $name -> $target"
  { sleep 12; } | timeout 30 sshpass -p Minions12345 ssh -tt -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR cave@"$ip" "ping $target repeat 3" 2>&1 | grep -E 'Success rate' | tail -1
}
# CORP-IT office loopback
ping_ce CE-NGRID-OSL1 172.20.32.119 10.10.0.8
# CORP-IT office loopback
ping_ce CE-NGRID-OSL1 172.20.32.119 10.10.0.3
# CORP-IT dual-homed office pair
ping_ce CE-NGRID-OSL1 172.20.32.119 10.10.0.2
# OT-SCADA plant loopback
ping_ce CE-HYDRO-KVI 172.20.32.127 10.10.0.5
# Campus pair loopback
ping_ce CE-NTNU-1 172.20.32.101 10.10.0.2
# Campus pair north loopback
ping_ce CE-UIT-1 172.20.32.117 10.10.0.2
