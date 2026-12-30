# D-Link R32 för Home Assistant

[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.8+-blue?logo=home-assistant)](https://www.home-assistant.io/)
[![Release](https://img.shields.io/github/v/release/fatuuse/ha-dlink_r32)](https://github.com/fatuuse/ha-dlink_r32/releases)
[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz)
[![Tester och kontroller](https://img.shields.io/github/check-runs/fatuuse/ha-dlink_r32/main?label=tester)](https://github.com/fatuuse/ha-dlink_r32/actions)
[![Installationer](https://img.shields.io/badge/dynamic/json?label=installationer&query=%24.dlink_r32.total&url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json)](https://analytics.home-assistant.io/custom_integrations.json)

> **Inofficiell integration.** Den använder routerns lokala API (`/DHMAPI/`), samma som webbgränssnittet. D-Link har inte dokumenterat det, så stödet är inte verifierat på alla firmwareversioner.

Lokal integration (ingen moln) för D-Link EAGLE PRO AI R32.

## Det här får du
- **Per klient:** enhetsspårare (hemma/borta), signalstyrka, anslutning (2,4 GHz, 5 GHz, kabel, frånkopplad), senast sedd, IP-adress och aktiva flöden. Alla sensorer per klient är avstängda från början; slå på dem du vill ha under enheten. Signalstyrkan finns också som attribut på spåraren.
- **Trafik** för WAN, LAN, 2,4 GHz och 5 GHz: Mbit/s skickat och mottaget, totalt skickat och mottaget, fel (avstängd) och WAN-sessioner (avstängd). Räknarna nollställs när routern startas om.
- **Router:** anslutna klienter, klienter per band, WAN-status, internet anslutet sedan, WAN IP (avstängd) och firmware.
- **Binär sensor:** Internet.
- **Knappar:** *Uppdatera* (under Kontroller) hämtar klienter och statistik direkt; *Starta om* (under Konfiguration) startar om routern och kräver admin.
- **Tjänster:** pausa eller återuppta internet för en profil i föräldrakontrollen, och lista profilerna.
- **Diagnostik** och **debugrapport** utan lösenord, namn eller publika IP-adresser.

## Ikon
Integrationens ikon ligger i `custom_components/dlink_r32/brand/` och visas från Home Assistant 2026.3.

## Installation
Kräver Home Assistant 2026.8 eller senare.

[![Lägg till i HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fatuuse&repository=ha-dlink_r32&category=integration)

1. HACS → Integrationer → ⋮ → Anpassade arkiv → `https://github.com/fatuuse/ha-dlink_r32` (Integration).
2. Installera **D-Link R32** och starta om Home Assistant.
3. Inställningar → Enheter och tjänster. Routern hittas ofta automatiskt (UPnP) och visas under *Hittade*; annars Lägg till integration → **D-Link R32**.
4. Ange routerns IP (t.ex. `192.168.0.1`), användarnamn (oftast `Admin`) och lösenord.
   Använder du `https://`, stäng av **Verifiera SSL-certifikat**, eftersom routern har ett självsignerat certifikat.

### Manuell installation
Varje release på GitHub har en bifogad `dlink_r32.zip` (samma fil som HACS installerar). Skapa mappen `custom_components/dlink_r32/` i Home Assistants config-mapp, packa upp zippen där och starta om.

## Uppdatering
Allt hämtas med ett anrop (`GetMultipleResults`) var 30:e sekund. Hastigheten i Mbit/s räknas ut från skillnaden mellan två uppdateringar. Intervallet ändras under **Konfigurera → Inställningar** (10–600 s). Om routern inte stöder samlade anrop görs enstaka anrop i stället.

Under samma inställningar finns **Räkna som hemma** (standard 180 s, 0–1800): så länge räknas en klient som hemma efter att den kopplats bort, så att mobiler som sover inte hoppar mellan hemma och borta. **Lägg till klienter utan namn** (standard på) kan stängas av så att namnlösa klienter, till exempel gästenheter med slumpad MAC-adress, inte får några entiteter.

Allt hämtas inte varje gång: WAN-status, klienter och trafik vid varje uppdatering, upptid och WAN-adress var 5:e minut, och routerns egen information (modell, firmware, vilka anrop den stöder) var 72:a timme, vid start och efter ett avbrott. Allt ligger i samma anrop.

Spårare och sensorer per enhet skapas första gången en klient är ansluten. Klienter som bara finns i routerns historik får inga entiteter. Frånkopplade enheter kan tas bort under enhetens meny (⋮ → Ta bort); de kommer tillbaka om de ansluter igen.

## Tjänster
- `dlink_r32.pause_profile`: `profile` (namn som i routern, eller UUID) och `paused` (true pausar, false återupptar). Kräver admin om den anropas av en användare; automationer och skript får alltid anropa den.
- `dlink_r32.get_profiles`: returnerar profilerna (namn, UUID, blockerad, antal enheter).

Pausningen använder samma anrop som routerns webbgränssnitt. Den testades mot en D-Link R32 (firmware 1.11.02): profilen bytte läge i routern. Efter ändringen läser integrationen profilen igen, och tjänsten felar om routern inte visar det begärda läget.

## Exempel
I mappen `examples/`:
- `notis_internet_nere.yaml`, `notis_ny_klient.yaml`, `narvaro_mobil.yaml`, `enhet_offline.yaml`, `svag_signal.yaml`, `hog_trafik_wan.yaml`: notiser.
- `pausa_profil_kvall.yaml`, `pausa_profil_knapp.yaml`, `hamta_profiler_script.yaml`: föräldrakontroll.
- `omstart_veckovis.yaml`: omstart varje vecka.
- `dataanvandning_utility_meter.yaml`: dataförbrukning per dag och månad.
- `dashboard_router.yaml`: dashboard-vy.

Entitets-ID:na i exemplen är de som skapas när Home Assistant är på svenska (t.ex. `button.d_link_r32_starta_om`). Byt dem och profilnamnen mot dina egna.

## Testa API:t utan Home Assistant
Från en dator i samma nätverk, i repots rotmapp (Python 3.7 eller nyare, inga paket behövs):

```bash
python scripts/hnap_probe.py 192.168.0.1 --out probe.txt
```

Skriptet frågar efter lösenordet, loggar in en gång och anropar routerns läsfunktioner. Utskriften rensas från lösenord, namn, MAC-prefix, IPv6 och publika IP-adresser. Kontrollera filen innan du delar den.

Routern spärrar inloggning en stund efter flera misslyckade försök.

## Säkerhet

- **Adress:** bara `http://` och `https://` accepteras, med IP-adress eller värdnamn och eventuell port. Sökvägar, användarnamn i adressen och publika IP-adresser nekas, eftersom routern ska nås på det lokala nätverket.
- **Okrypterad HTTP:** lösenordet skickas aldrig i klartext (routern använder challenge–response med HMAC). Men sessionens cookie och all data, som klientnamn, MAC- och IP-adresser, går okrypterat. Den som kan avlyssna nätverket kan läsa den och i princip ta över sessionen. Använd `https://` om routern stöder det (stäng då av certifikatkontroll för routerns självsignerade certifikat).
- **Svar från routern:** högst 1 MiB per svar, inga omdirigeringar följs, och webbsidor eller tomma svar i stället för API-svar räknas som fel.

## Beroenden
Integrationen använder paketet `cryptography` för AES-krypteringen som routern kräver. Det ingår i Home Assistant core och listas därför inte i `manifest.json`. Om Home Assistant någon gång slutar leverera paketet måste det läggas till under `requirements` i manifestet. Testerna i CI installerar `cryptography>=42`.

## Felsökning
- **Inloggningen nekas fast lösenordet är rätt:** kontrollera att Home Assistants klocka går rätt. Tiden ingår i inloggningens signatur, och routern skickar ingen egen tid som integrationen kan jämföra med.
- **"Senast sedd" ligger en timme fel:** routerns klocka går fel (vissa firmwareversioner lägger på sommartid i Europe/Stockholm även på vintern). Integrationen mäter skillnaden och rättar den; debugloggen visar `Router LastSeen times are … ahead`. Rätta gärna tiden i routern om det går.
- **Alla entiteter blir otillgängliga en sekund:** integrationen laddas om, t.ex. ungefär 30 sekunder efter att du slagit på en entitet som var avstängd. Det är normalt.
- **Debugrapport:** Konfigurera → Skapa debugrapport. Filen sparas i config-mappen.
- **Debugloggning:**
  ```yaml
  logger:
    logs:
      custom_components.dlink_r32: debug
  ```

## Ta bort
Inställningar → Enheter och tjänster → D-Link R32 → ⋮ → Ta bort. Ta sedan bort den i HACS.
