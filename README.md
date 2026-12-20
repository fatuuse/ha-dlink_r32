# D-Link R32 för Home Assistant

> **Inofficiell integration.** Den använder routerns lokala API (`/DHMAPI/`), samma som webbgränssnittet. D-Link har inte dokumenterat det, så stödet är inte verifierat på alla firmwareversioner.

Lokal integration (ingen moln) för D-Link EAGLE PRO AI R32.

## Det här får du
- **Per klient:** enhetsspårare (hemma/borta), signalstyrka, anslutning (2,4 GHz, 5 GHz, kabel, frånkopplad), senast sedd, IP-adress och aktiva flöden. Senast sedd, IP och flöden är avstängda från början.
- **Trafik** för WAN, LAN, 2,4 GHz och 5 GHz: Mbit/s skickat och mottaget, totalt skickat och mottaget, fel (avstängd) och WAN-sessioner (avstängd). Räknarna nollställs när routern startas om.
- **Router:** anslutna klienter, klienter per band, WAN-status, internet anslutet sedan, WAN IP (avstängd) och firmware.
- **Binär sensor:** Internet.
- **Knapp:** starta om routern.
- **Diagnostik** och **debugrapport** utan lösenord, namn eller publika IP-adresser.

## Ikon
Integrationens ikon ligger i `custom_components/dlink_r32/brand/` och visas från Home Assistant 2026.3.

## Installation
1. HACS → Integrationer → ⋮ → Anpassade arkiv → `https://github.com/fatuuse/ha-dlink-r32` (Integration).
2. Installera **D-Link R32** och starta om Home Assistant.
3. Inställningar → Enheter och tjänster → Lägg till integration → **D-Link R32**.
4. Ange routerns IP (t.ex. `192.168.0.1`), användarnamn (oftast `Admin`) och lösenord.

## Uppdatering
Allt hämtas med ett anrop (`GetMultipleResults`) var 30:e sekund. Hastigheten i Mbit/s räknas ut från skillnaden mellan två uppdateringar. Intervallet ändras under **Konfigurera → Inställningar** (10–600 s). Om routern inte stöder samlade anrop görs enstaka anrop i stället.

Nya klienter blir enhetsspårare automatiskt. Spårare för klienter som Home Assistant inte redan känner till kan vara avstängda från början. Det styr Home Assistant, inte integrationen.

## Testa API:t utan Home Assistant
Från en dator i samma nätverk, i repots rotmapp (Python 3.7 eller nyare, inga paket behövs):

```bash
python scripts/hnap_probe.py 192.168.0.1 --out probe.txt
```

Skriptet frågar efter lösenordet, loggar in en gång och anropar routerns läsfunktioner. Utskriften rensas från lösenord, namn, MAC-prefix, IPv6 och publika IP-adresser. Kontrollera filen innan du delar den.

Routern spärrar inloggning en stund efter flera misslyckade försök.

## Felsökning
- **Debugrapport:** Konfigurera → Skapa debugrapport. Filen sparas i config-mappen.
- **Debugloggning:**
  ```yaml
  logger:
    logs:
      custom_components.dlink_r32: debug
  ```

## Ta bort
Inställningar → Enheter och tjänster → D-Link R32 → ⋮ → Ta bort. Ta sedan bort den i HACS.
