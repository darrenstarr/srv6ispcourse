# Norwegian Service Provider Lab Topology — Site & Coordinate Reference

## Overview
- **Architecture:** Nationwide Norwegian Service Provider Network (Cisco IOS XR & SRv6)
- **Backbone Capacity:** 18 Redundant PoP Sites (36 P/PE Routers — 2 routers per site)
- **Customer Edge (CE) Archetypes:** 31 Documented Edge Sites (up to 40+ CE routers across Campuses, Hospitals, Utility Offices, and Hydropower Plants), scalable to 50–100 CEs via municipal/in-PoP tenants
- **Coordinate System:** WGS84 (`Latitude, Longitude`)

---

## 1. Tier 1: Core P, Route Reflector & ASBR Hubs (6 Sites / 12 Routers)
Each site houses a redundant router pair (`-P1` and `-P2`) along Norway's primary north–south and international subsea fiber rings.

| Site Code | Router Pair | Network Role | Building / Colocation Facility | Street Address | Latitude | Longitude |
| :--- | :--- | :--- | :--- | :--- | :---: | :---: |
| `OSL-CORE1` | `OSL-CORE1-P1`, `OSL-CORE1-P2` | Core P / RR / IX Peering | Bulk OS-IX | Hans Møller Gasmanns vei 9, 0598 Oslo | 59.9384 | 10.8350 |
| `OSL-CORE2` | `OSL-CORE2-P1`, `OSL-CORE2-P2` | Core P / RR / Cloud GW | Blix NR5 Oslo | Nedre Rommen 5, 0988 Oslo | 59.9625 | 10.9063 |
| `KRS-CORE1` | `KRS-CORE1-P1`, `KRS-CORE1-P2` | Core P / Subsea ASBR | Bulk N01 Campus | Stølevegen 39, 4715 Øvrebø (Kristiansand) | 58.2587 | 7.8899 |
| `SVG-CORE1` | `SVG-CORE1-P1`, `SVG-CORE1-P2` | Core P / West Subsea GW | Green Mountain SVG-Rennesøy | Rennesøy, 4150 Stavanger | 58.9849 | 6.1500 |
| `BGO-CORE1` | `BGO-CORE1-P1`, `BGO-CORE1-P2` | Core P / West Ring Hub | GlobalConnect Bergen (NO-BGO1) | Lars Hilles gate 20B, 5008 Bergen | 60.3900 | 5.3300 |
| `TRD-CORE1` | `TRD-CORE1-P1`, `TRD-CORE1-P2` | Core P / Central Chokepoint | GlobalConnect Trondheim | Prinsens gate 39, 7011 Trondheim | 63.4305 | 10.3925 |

---

## 2. Tier 2: Regional PE Aggregation PoPs (12 Sites / 24 Routers)
Each site houses a redundant Provider Edge pair (`-PE1` and `-PE2`) terminating regional access rings and customer VPNs.

| Site Code | Router Pair | Region | Building / Colocation Facility | Street Address | Latitude | Longitude |
| :--- | :--- | :--- | :--- | :--- | :---: | :---: |
| `OSL-PE1` | `OSL-PE1-1`, `OSL-PE1-2` | Oslo South | STACK OSL02A (Vaultica) | Rosenholmveien 25, 1414 Trollåsen | 59.8211 | 10.7936 |
| `OSL-PE2` | `OSL-PE2-1`, `OSL-PE2-2` | Oslo East | Green Mountain OSL-Enebakk | Granittveien 110, 1914 Ytre Enebakk | 59.7367 | 11.0289 |
| `OSL-PE3` | `OSL-PE3-1`, `OSL-PE3-2` | Oslo North-East | STACK OSL03 Campus | Heiaveien 9, 1900 Fetsund | 59.9272 | 11.1636 |
| `HAM-PE1` | `HAM-PE1-1`, `HAM-PE1-2` | Innlandet | Green Mountain OSL-Hamar | Heggvin Næringspark, 2323 Ingeberg | 60.8415 | 11.2658 |
| `RJU-PE1` | `RJU-PE1-1`, `RJU-PE1-2` | Telemark / Hydro | Green Mountain TEL-Rjukan | Svaddevegen 161, 3660 Rjukan | 59.8786 | 8.5936 |
| `BGO-PE1` | `BGO-PE1-1`, `BGO-PE1-2` | Bergen South | AVUR DC Bergen | Øvre Kråkenes 17, 5152 Bønes | 60.3405 | 5.3272 |
| `AES-PE1` | `AES-PE1-1`, `AES-PE1-2` | Møre og Romsdal | NTNU / Sikt Regional Node | Larsgårdsvegen 2, 6009 Ålesund | 62.4723 | 6.2356 |
| `NAM-PE1` | `NAM-PE1-1`, `NAM-PE1-2` | Trøndelag North | Bitzero Namsskogan | Tunnsjødalsveien 178, 7892 Trones | 64.9289 | 13.1533 |
| `MQN-PE1` | `MQN-PE1-1`, `MQN-PE1-2` | Helgeland | Arctic Circle Data Center | Mo Industripark, 8626 Mo i Rana | 66.3128 | 14.1428 |
| `GLO-PE1` | `GLO-PE1-1`, `GLO-PE1-2` | Salten / Arctic | Nscale Glomfjord | Sam Eydes vei 47, 8160 Glomfjord | 66.8167 | 13.9450 |
| `BOO-PE1` | `BOO-PE1-1`, `BOO-PE1-2` | Nordland North | Nord University / Sikt PoP | Universitetsalléen 11, 8026 Bodø | 67.2891 | 14.5603 |
| `TOS-PE1` | `TOS-PE1-1`, `TOS-PE1-2` | Troms / Finnmark | UiT / Sikt Arctic Core PoP | Hansine Hansens veg 18, 9019 Tromsø | 69.6820 | 18.9702 |

---

## 3. Customer Edge (CE) Sites — Flavor A: Campuses & Hospitals (Dual-Homed, 18 Routers)
All sites below have multi-floor interior layouts available in **MazeMap** for 3D modeling of MDF/IDF rooms and dual-diverse fiber entrances.

| Customer / Campus | CE Node Pair | Homing Model | Street Address | Latitude | Longitude | Primary PE | Secondary PE |
| :--- | :--- | :--- | :--- | :---: | :---: | :--- | :--- |
| NTNU Gløshaugen | `CE-NTNU-1`, `CE-NTNU-2` | Dual-Homed (EVPN / BGP) | Høgskoleringen 1, 7034 Trondheim | 63.4186 | 10.4022 | `TRD-CORE1` | `HAM-PE1` |
| St. Olavs Hospital | `CE-STOLAV-1`, `CE-STOLAV-2` | Dual-Homed (Dual-Plane) | Prinsesse Kristinas gt. 3, 7030 Trondheim | 63.4192 | 10.3921 | `TRD-CORE1-P1` | `TRD-CORE1-P2` |
| UiO Blindern | `CE-UIO-1`, `CE-UIO-2` | Dual-Homed (EVPN / BGP) | Problemveien 7, 0315 Oslo | 59.9399 | 10.7219 | `OSL-CORE1` | `OSL-PE1` |
| UiB Nygårdshøyden | `CE-UIB-1`, `CE-UIB-2` | Dual-Homed (EVPN / BGP) | Allégaten 70, 5007 Bergen | 60.3862 | 5.3204 | `BGO-CORE1` | `BGO-PE1` |
| UiS Ullandhaug | `CE-UIS-1`, `CE-UIS-2` | Dual-Homed (EVPN / BGP) | Kjell Arholms gate 41, 4036 Stavanger | 58.9375 | 5.6967 | `SVG-CORE1` | `KRS-CORE1` |
| UiA Grimstad | `CE-UIA-1`, `CE-UIA-2` | Dual-Homed (EVPN / BGP) | Jon Lilletuns vei 9, 4879 Grimstad | 58.3353 | 8.5777 | `KRS-CORE1` | `OSL-PE2` |
| NMBU Ås | `CE-NMBU-1`, `CE-NMBU-2` | Dual-Homed (EVPN / BGP) | Universitetstunet 3, 1433 Ås | 59.6654 | 10.7681 | `OSL-PE1` | `OSL-PE2` |
| NTNU Gjøvik | `CE-GJOVIK-1`, `CE-GJOVIK-2` | Dual-Homed (EVPN / BGP) | Teknologivegen 22, 2815 Gjøvik | 60.7881 | 10.6755 | `HAM-PE1` | `OSL-PE3` |
| UiT Breivika | `CE-UIT-1`, `CE-UIT-2` | Dual-Homed (EVPN / BGP) | Teorifagbygget, 9019 Tromsø | 69.6820 | 18.9702 | `TOS-PE1` | `BOO-PE1` |

---

## 4. Customer Edge (CE) Sites — Flavor B: Utility Corporate VPN (8 Routers)
Fictional utility enterprise (`VRF: CORP-IT`) modeled on Statnett's six regional administrative offices, combining dual-homed regional headquarters with single-homed crew bases.

| Office Location | CE Node(s) | Homing Model | Street Address | Latitude | Longitude | Upstream PE(s) |
| :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| Oslo HQ (Nydalen) | `CE-NGRID-OSL1`, `CE-NGRID-OSL2` | Dual-Homed | Nydalen allé 33, 0484 Oslo | 59.9494 | 10.7659 | `OSL-CORE1`, `OSL-CORE2` |
| Trondheim Regional | `CE-NGRID-TRD1`, `CE-NGRID-TRD2` | Dual-Homed | Anne Martha Kvams veg 6, 7036 Trondheim | 63.3853 | 10.3708 | `TRD-CORE1-P1`, `TRD-CORE1-P2` |
| Bergen Regional | `CE-NGRID-BGO1` | Single-Homed | Damsgårdsveien 131, 5160 Laksevåg | 60.3828 | 5.3014 | `BGO-PE1` |
| Sandnes Regional | `CE-NGRID-SVG1` | Single-Homed | Larsamyrå 18, 4313 Sandnes | 58.8878 | 5.7192 | `SVG-CORE1` |
| Sunndalsøra Base | `CE-NGRID-SUN1` | Single-Homed | Sjølsengvegen 64, 6600 Sunndalsøra | 62.6683 | 8.5831 | `AES-PE1` |
| Alta North Base | `CE-NGRID-ALT1` | Single-Homed | Raipasveien 23, 9516 Alta | 69.9442 | 23.3119 | `TOS-PE1` |

---

## 5. Customer Edge (CE) Sites — Flavor C: Hydropower OT / SCADA Endpoints (5 Routers)
Publicly documented major hydropower stations designed for teaching strict low-latency SRv6 Flex-Algo (`VRF: OT-SCADA`) and hop-by-hop MACsec.

| Hydropower Plant | Installed Capacity | CE Node | Homing Model | Municipality / Region | Latitude | Longitude | Upstream PE |
| :--- | :---: | :--- | :--- | :--- | :---: | :---: | :--- |
| Kvilldal | 1,240 MW | `CE-HYDRO-KVI` | Single-Homed (MACsec) | Suldal, Rogaland | 59.5283 | 6.6544 | `SVG-CORE1` |
| Tonstad | 960 MW | `CE-HYDRO-TON` | Single-Homed (MACsec) | Sirdal, Agder | 58.6593 | 6.7170 | `KRS-CORE1` |
| Aurland I | 840 MW | `CE-HYDRO-AUR` | Single-Homed (MACsec) | Aurland, Vestland | 60.9039 | 7.2131 | `BGO-CORE1` |
| Sy-Sima | 620 MW | `CE-HYDRO-SIM` | Single-Homed (MACsec) | Eidfjord, Vestland | 60.4981 | 7.1436 | `RJU-PE1` |
| Svartisen | 600 MW | `CE-HYDRO-SVA` | Single-Homed (MACsec) | Meløy, Nordland | 66.7283 | 13.9136 | `GLO-PE1` |

---

## 6. Fiber Latency Modeling Reference
To simulate realistic propagation delays (`tc netem`) between PoP coordinates using Haversine great-circle distance ($d_{\text{km}}$), a $1.35\times$ Norwegian terrain detour factor, and fiber refractive index speed ($200\text{ km/ms}$):

$$\text{One-Way Delay (ms)} \approx \frac{d_{\text{km}} \times 1.35}{200}$$
