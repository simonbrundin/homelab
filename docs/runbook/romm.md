# Runbook: RomM

ROM-hanterare (spelbibliotek, metadata, inbyggd EmulatorJS) med Postgres.

| | |
| --- | --- |
| URL | <https://romm.simonbrundin.com> |
| Namespace | `romm` |
| Flux-kustomization | `homelab` i `flux-system` (källa: `github.com/simonbrundin/homelab`) |
| Manifests | `environments/prod/romm` i homelab-repot |
| Synk | var 5:e minut, `prune: true`, `wait: true`, SOPS-dekrypt med `sops-age` |

## Vad tjänsten gör

Deployment `romm` (1 replika, strategi `Recreate`) kör
`rommapp/romm:5.5.2` på port 8080. Containerporten heter `http`. Service
`romm` bakom HTTPRoute `romm-route` via `simons-gateway` i namespace `envoy`
svarar på `romm.simonbrundin.com`. Routen har `timeouts.request: 0s` så att
stora ROM-uppladdningar och långa scanningar inte klipps av Envoys
standardtimeout.

Två saker i deploymenten är nödvändiga och lätta att råka ta bort:

- `enableServiceLinks: false` - annars injicerar Kubernetes
  `ROMM_PORT=tcp://...` från Service `romm`, vilket krockar med RomMs egen
  `ROMM_PORT` (portnummer) och nginx startar inte.
- `initContainers.fix-permissions` (busybox, `chown -R 1000:1000`) - RomMs
  tjänster kör som uid/gid 1000 och nya Longhorn-volymer är root-ägda.
  Den skapar också `/romm/library/roms` före chown: entrypoint skapar annars
  katalogen som root (0755) innan den droppar privilegier, och då kan ROMarr
  (uid 1000) inte skriva i den delade volymen.

Probes: RomM 5.5.2 har bara `/api/heartbeat` (inte `/api/heartbeat/live` som
finns i nyare versioner - den ger 404 och podden blir aldrig Ready).
Startup/liveness mäter därför TCP på porten och readiness frågar
`/api/heartbeat`.

## Lagring och databas

RomM använder PostgreSQL (`ROMM_DB_DRIVER=postgresql`) på CNPG-klustret
`romm-db` (3 instanser, 2 Gi `cnpg` per instans, databas/ägare `romm`).
Anslutningsuppgifterna kommer från CNPG-secreten `romm-db-app` (host, port,
dbname, user, password). Intern Valkey-cache ligger på `/redis-data`; ingen
extern Redis behövs.

| Volym | Plats | Klass | Innehåll |
| --- | --- | --- | --- |
| `romm-library-v2` (50 Gi, RWX) | `/romm/library` | `longhorn-media` | ROM-bibliotek (`roms/{platform}/...`, `bios/...`); delas med ROMarr |
| `romm-assets` (5 Gi) | `/romm/assets` | `longhorn` | Saves, states, skärmbilder (3 replikor) |
| `romm-resources` (5 Gi) | `/romm/resources` | `longhorn-single-replica` | Omslag/artwork från metadata-källor |
| `romm-config` (1 Gi) | `/romm/config` | `longhorn-single-replica` | `config.yml` |
| `romm-redis` (1 Gi) | `/redis-data` | `longhorn-single-replica` | Intern Valkey |
| `romm-streaming-config` (10 Gi) | `/config` (webstation) | `longhorn` | BIOS, emulatorinställningar och temporära sparningar för PCSX2/webstation |

Utöver `romm-library-v2` (RWX, monteras även av ROMarr) är volymerna RWO -
podden kör en replika i taget. `romm-library-v2` ersatte `romm-library`
(2026-12-28) eftersom `accessModes` är immutable; den gamla volymen var tom.

**Utöka biblioteket senare:** `longhorn-media` och övriga klasser har
`allowVolumeExpansion: true`, så storleken kan höjas utan att skapa om PVC:n:

```bash
kubectl --context admin@cluster1 -n romm patch pvc romm-library-v2 \
  --type merge -p '{"spec":{"resources":{"requests":{"storage":"100Gi"}}}}'
```

Uppdatera sedan samma storlek i `environments/prod/romm/pvc.yaml` så att
Flux inte försöker krympa tillbaka den (PVC kan inte krympa).

## Metadata-källor

`HASHEOUS_API_ENABLED=true` (gratis, proxyar IGDB: titel, beskrivning, omslag),
`PLAYMATCH_API_ENABLED=true` (gratis community-hashmatchning), IGDB
(`IGDB_CLIENT_ID`/`IGDB_CLIENT_SECRET`), ScreenScraper
(`SCREENSCRAPER_USER`/`SCREENSCRAPER_PASSWORD`, RomMs inbyggda dev-nycklar
används) och RetroAchievements (`RETROACHIEVEMENTS_API_KEY`) är på.
IGDB-nycklarna kommer från Twitch Developer-appen "ROMarr IGDB - Simon" och
ligger i 1Password-posten `IGDB - ROMarr (Twitch)` (username = klient-ID,
credential = klienthemlighet). ScreenScraper-kontot ligger i 1Password-posten
`SCREENSCRAPER` och RetroAchievements-nyckeln i `RetroAchievements` (fältet
`API key`; kontot heter `simonbrundin`). Alla värden är lagrade i
`romm-secret`. SteamGridDB kräver egen nyckel och kan läggas till senare i
`romm-secret` + env i `deployment.yaml`:

| Provider | Env |
| --- | --- |
| SteamGridDB | `STEAMGRIDDB_API_KEY` |

## Streaming (PS2)

RomMs EmulatorJS-integration i 5.5.2 har ingen PS2-core
(`IGDB`/`ps2` saknas i `EJS_CORES`). PS2 spelas därför via **Emulator
Streaming**: deploymenten `romm-streaming` kör
`ghcr.io/romm-streaming/romm-webstation:v0.18.0` (webstation + Selkies +
romm-broker) på worker-9 (amd64) och strömmar skärmen till webbläsaren.
PS2 körs med RetroArchs **Play!-core** (`core: play`), som använder inbyggd
HLE-BIOS och därför inte kräver någon Sony-BIOS-fil. PCSX2 finns kvar i
image:n som alternativ om en BIOS-dump senare läggs in.

| | |
| --- | --- |
| Manifests | `environments/prod/romm/streaming-*.yaml` |
| Container | `romm-streaming` (1 replika, `Recreate`, amd64/worker-9) |
| Route | `https://romm.simonbrundin.com/streaming/` (samma origin som RomM) |
| Broker | `http://romm-streaming.romm.svc.cluster.local:3000` |

Viktiga saker:

- **Ingen GPU på worker-9:** Talos saknar i915 (endast simple-framebuffer),
så `AUTO_GPU=false` och programvarurendering används. Kontrollera i
containerloggen (`GPU: none here`, `Renderer: software`). Play! är dessutom
en experimentell/untested core med lägre kompatibilitet än PCSX2, så vissa
spel kan gå långsamt eller inte boota alls.
- **Bara en session åt gången** (en katalog `/config` och en display).
- **BasicAuth på `/streaming`:** `streaming-route.yaml` + SecurityPolicy
`romm-streaming-basic-auth` skyddar webstation-desktopens root-terminal.
Inloggningen är samma som RomMs (`simonbrundin` + lösenordet i 1Password-posten
`RomM`); hashen ligger SOPS-krypterad i `streaming-auth-secret.yaml`.
RomMs server-till-broker-anrop går direkt till Service och passerar inte BasicAuth.
- **Config.yml (PVC `romm-config`):** streamingblocket är tillagt live och
ligger inte i Git. Om PVC:n återskapas måste det läggas till igen:

```yaml
streaming:
  enabled: true
  containers:
    - protocol: webstation
      host: /streaming
      broker_host: http://romm-streaming.romm.svc.cluster.local:3000
      subfolder: /streaming
      label: Webstation
      platforms:
        ps2:
          emulator: retroarch
          core: play
          label: Play! (PS2)
```

  `broker_secret` utelämnas medvetet: RomM använder env
  `STREAMING_BROKER_SECRET` (i `romm-secret`) som matchar webstations
  `BROKER_SECRET`.
- **Broker-patch för Play!:** webstation-brokern v0.18.0 har ingen `ps2`-rad
  i `retroarch_platforms.json`. Deploymentens init-container
  `patch-broker-platforms` + ConfigMap `romm-streaming-broker-patch` lägger
  till `ps2 -> play` (`.chd .iso .cso .cue .isz .elf`). Skriptet är idempotent;
  ta bort patchen när upstream mappar PS2 själv. Play!-core:n laddas ner av
  brokern till `/config/.config/retroarch/cores/play_libretro.so`.
- **PCSX2/BIOS (frivilligt):** PCSX2 kräver en laglig PS2-BIOS-dump i
  `/romm/library/bios/ps2/`; `FIRMWARE_FALLBACK_DIRS=library/bios/{platform}`
  kopierar den till PCSX2 före launch. Byts config till `emulator: pcsx2`
  krävs alltså BIOS och en desktop-session för PCSX2:s setup-wizard.
  Play!-flödet behöver varken BIOS eller wizard.
- **Verifierat:** `GET /streaming/api/health` svarar `200 {"status":"ok"}` med
  BasicAuth (401 utan); `/api/streaming/config` visar `ps2` →
  `emulator: retroarch`, `core: play`, `label: Play! (PS2)`; en direkt
  broker-activate med `emulator: retroarch`, `rom.core: play` på Harry Potter
  CHD gav `status: playing`, `emulator_alive: true` och laddade ner play-core
  utan BIOS.
- **Bildstorlek:** webstation-imagen är flera GB; första pullen på worker-9
tar några minuter.

## Inloggning

RomM använder sin egen inloggning (användarnamn/lösenord) - ingen OIDC och
ingen Gateway-SecurityPolicy. Första gången öppnar du
<https://romm.simonbrundin.com> och kör setup-wizarden där du skapar första
admin-kontot; fler användare skapas i RomMs användarvy.
`ROMM_AUTH_SECRET_KEY` ligger i den SOPS-krypterade
`environments/prod/romm/secret.yaml` (`romm-secret`).

Inloggningen sker med **användarnamn** (inte e-post) - adminkontot heter
`simonbrundin`. E-posten används bara för aviseringar och återställning.
SMTP är inte konfigurerat (`SMTP_HOST`/`SMTP_FROM` saknas), så
`POST /api/forgot-password` skickar inget mejl utan skriver i stället
återställningslänken (giltig i 10 minuter, engångs) i loggen:

```bash
kubectl --context admin@cluster1 -n romm logs deploy/romm | grep "Reset link:"
```

## Deploy

```bash
cd ~/repos/homelab
kustomize build environments/prod/romm > /dev/null

git add environments/prod/romm environments/prod/kustomization.yaml docs/runbook
git commit -m "..." && git push

flux get kustomization homelab --context admin@cluster1
flux reconcile kustomization homelab --with-source --context admin@cluster1
kubectl --context admin@cluster1 -n romm get pvc,pods,svc
kubectl --context admin@cluster1 -n romm get clusters.postgresql.cnpg.io,backups.postgresql.cnpg.io
kubectl --context admin@cluster1 -n romm logs deploy/romm --tail=100
```

**Uppgradera RomM:** ändra `image:` i `deployment.yaml` till ny tagg (t.ex.
`rommapp/romm:5.6.0`), merga till `main` och följ podden. Strategin är
`Recreate`, så podden startar om och är tillfälligt otillgänglig.

## Rollback

Sätt tillbaka föregående image-tagg i `deployment.yaml` (eller `git revert`)
och merga till `main`; Flux deployar. Databasen rullas normalt inte tillbaka
vid image-rollback. Är `romm-db` skadad: återställ från CNPG:s Barman-backup
till `s3://plan-backups/romm-db` enligt
`infrastructure/docs/backup-och-aterstallning.md`, och/eller Longhorns dagliga
blockbackup för PVC:erna.

## Felsökning

- **Nginx: `invalid host in "tcp://...:8080"`:** `enableServiceLinks` saknas
  eller är `true`; se ovan.
- **`permission denied` på `/romm/resources` eller `/romm/assets`:**
  init-containern `fix-permissions` kördes inte eller fel uid; kontrollera
  `securityContext.fsGroup: 1000`.
- **413 Request Entity Too Large:** Cloudflare Tunnel (free) begränsar
  uppladdningar till 100 MB oavsett klustrets inställningar. Större ROM-filer
  får läggas på `romm-library-v2` direkt (t.ex. `kubectl cp` till podden) och
  sedan scannas.
- **OOMKilled vid stora scanningar:** höj `limits.memory` (3 Gi nu) eller
  stäng av hash-beräkning i scan-dialogen.
- **Inloggning:** RomM använder bara lokal inloggning (användarnamn/lösenord);
  setup-wizarden skapar första admin-kontot. Ingen OIDC är konfigurerad.
