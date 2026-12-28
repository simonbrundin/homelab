# Runbook: homelab

Self-hosted-homelab i `cluster1`: Jellyfin, *arr-stack, Immich, Calibre/Shelfmark,
Stalwart, Thingport, RomM/ROMarr, Uptime Kuma med flera. Den här runbooken täcker
Flux-kustomizationen `homelab` (`environments/prod` i
`github.com/simonbrundin/homelab`). Jellyfin har en egen Flux-kustomization och
egen runbook - se [`jellyfin`](jellyfin.md).

| | |
|---|---|
| Flux-kustomization | `homelab` i `flux-system` (källa: `github.com/simonbrundin/homelab`) |
| Manifests | `environments/prod` i homelab-repot |
| Synk | var 5:e minut, `prune: true`, `wait: true`, SOPS-dekrypt med `sops-age` |

## Tjänster i den här kustomizationen

Alla HTTP-rutter går via `simons-gateway` i namespace `envoy`. Ingen av
homelab-rutterna har en Gateway-SecurityPolicy - apparna har egna inloggningar.

| App | Namespace | URL | Notering |
|---|---|---|---|
| Calibre-Web Automated | `calibre-web-automated` | <https://books.simonbrundin.com> | Deployment `calibre-web-automated` |
| Shelfmark | `calibre-web-automated` | <https://booksearch.simonbrundin.com> | Deployment `shelfmark`, delar mediebibliotek |
| Immich | `immich` | <https://photos.simonbrundin.com> | HelmRelease, servers/ML/valkey + `immich-db` |
| Stalwart | `stalwart` | <https://mail.simonbrundin.com> | HelmRelease + LoadBalancer `stalwart-mail` (25/465/587/993) |
| Bulwark | `bulwark` | <https://webmail.simonbrundin.com> | HelmRelease `bulwark-bulwark-mail` |
| Seerr | `seerr` | <https://seerr.simonbrundin.com> | HelmRelease |
| Dispatcharr | `dispatcharr` | <https://dispatcharr.simonbrundin.com> | HelmRelease |
| Uptime Kuma | `uptime-kuma` | <https://uptime.simonbrundin.com> | HelmRelease; dashboardens larmvy läser dess API |
| Thingport | `thingport` | <https://thingport.simonbrundin.com> | frontend/backend/flaresolverr + `thingport-db` |
| RomM | `romm` | <https://romm.simonbrundin.com> | Deployment + `romm-db` (CNPG), se [`romm.md`](romm.md) |
| ROMarr | `romm` | <https://romarr.simonbrundin.com> | Spel-*arr som skriver i RomMs bibliotek, se [`romarr.md`](romarr.md) |
| *arr-stack | `arr-stack` | `qbittorrent`, `sabnzbd`, `prowlarr`, `sonarr`, `radarr`, `bazarr` på `*.simonbrundin.com` | Deployment per app + `nzbnoob-caps-shim` |
| Audiobookshelf | `arr-stack` | <https://audiobooks.simonbrundin.com> | Deployment + config/metadata-PVC |
| Jellyfin | `arr-stack` | <https://tv.simonbrundin.com> | Egen Flux-kustomization `jellyfin`, se [`jellyfin.md`](jellyfin.md) |

`suggestarr` finns som katalog i repot men ingår inte i
`environments/prod/kustomization.yaml` och deployas därför inte av
`homelab`-kustomizationen just nu.

## Lagring

- `arr-stack-media-v2` (100 Gi, `longhorn-media`, RWX) i `arr-stack` är det
  delade mediebiblioteket för Jellyfin, Radarr, Sonarr, qBittorrent, Bazarr,
  Audiobookshelf och Shelfmark.
- Shelfmark i `calibre-web-automated` läser samma Longhorn-volym över en statisk
  NFS-PV `arr-stack-media-nfs` (`audiobooks-media`). Om Longhorns share-manager
  för volymen skapas om ändras dess ClusterIP och volym-UID - då måste `server`
  och `path` i `environments/prod/calibre-web-automated/audiobooks-media.yaml`
  uppdateras (se kommentarerna i filen).
- Appkonfiguration ligger på `longhorn-single-replica` (1 Gi-PVC:er).
- `immich-library` 100 Gi (`longhorn`), `immich-valkey` 1 Gi;
  `thingport-storage-v2` 20 Gi (`longhorn`).
- RomM/ROMarr: `romm-library-v2` 50 Gi (`longhorn-media`, RWX - delas av
  RomM och ROMarr), `romarr-config` 12 Gi, `romarr-dats` 2 Gi,
  `romm-assets` 5 Gi (`longhorn`),
  `romm-resources` 5 Gi, `romm-config` 1 Gi och `romm-redis` 1 Gi
  (`longhorn-single-replica`). ROMarr monterar även `arr-stack-media-v2`
  som nedladdningskatalog över en statisk NFS-PV (`romm-media`, se
  `environments/prod/romm/romarr-nfs.yaml` och [`romarr.md`](romarr.md)).
- Övriga volymer och disker: se `infrastructure/docs/lagring.md` och
  `infrastructure/docs/add-disk-to-longhorn.md`.

## Deploy

```bash
cd ~/repos/homelab
kustomize build environments/prod > /dev/null   # validera lokalt

git add ... && git commit ... && git push        # main triggar Flux

# Följ och tvinga synk
flux get kustomization homelab --context admin@cluster1
flux reconcile kustomization homelab --with-source --context admin@cluster1
kubectl --context admin@cluster1 -n flux-system describe kustomization homelab
```

Enskilda appar:

```bash
kubectl --context admin@cluster1 -n <namespace> get pods,deploy,helmreleases
kubectl --context admin@cluster1 -n <namespace> logs deploy/<namn> --tail=100
flux get helmreleases -A --context admin@cluster1
```

## Rollback

`git revert` commit:en och merga till `main`; Flux applicerar föregående
manifest. För Helm-appar: återställ `values`/chart-versionen i respektive
`helmrelease.yaml`. För databaser: återställ enligt
`infrastructure/docs/backup-och-aterstallning.md` (skapa ett nytt CNPG-kluster
från Barman-kopian, peka om appen när den återställda databasen är verifierad).

## Databas och backup

| Kluster | Namespace | Instanser | Lagring | Backup |
|---|---|---|---|---|
| `immich-db` | `immich` | 3 | 10 Gi `cnpg` | `ObjectStore` `immich-db-backups` -> `s3://plan-backups/immich-db` (30 d), `ScheduledBackup` `immich-db-daily` 06:00 |
| `thingport-db` | `thingport` | 3 | 5 Gi `cnpg` | `ObjectStore` `thingport-db-backups` -> `s3://plan-backups/thingport-db` (30 d), `ScheduledBackup` `thingport-db-daily` 06:30 |
| `romm-db` | `romm` | 3 | 2 Gi `cnpg` | `ObjectStore` `romm-db-backups` -> `s3://plan-backups/romm-db` (30 d), `ScheduledBackup` `romm-db-daily` 07:00 |

WAL arkiveras kontinuerligt; R2-nycklarna ligger i `immich-db-backup`,
`thingport-db-backup` respektive `romm-db-backup`. Dessutom tar Longhorn daglig
blockbackup av alla volymer till Backblaze B2 (`daily-backup` 03:00, 7 dagars
retention, definierad i
`infrastructure-flux/components/longhorn-system/resources/recurring-jobs.yaml`).

```bash
kubectl --context admin@cluster1 get clusters.postgresql.cnpg.io -A
kubectl --context admin@cluster1 -n immich get backups.postgresql.cnpg.io
kubectl --context admin@cluster1 -n thingport get backups.postgresql.cnpg.io
kubectl --context admin@cluster1 -n longhorn-system get backuptargets.longhorn.io default \
  -o jsonpath='{.status.available}{"\n"}'
```

Restore av Longhorn-volymer och CNPG point-in-time: se
`infrastructure/docs/backup-och-aterstallning.md`.

## Hemligheter

Hemligheter är SOPS+age-krypterade (`ENC[...]` i `*.yaml` och `*.enc.yaml`) och
dekrypteras av Flux med `sops-age`; den privata nyckeln ligger i 1Password.
Exempel: `immich/database-secret.yaml`, `immich/db-backup.enc.yaml`,
`thingport/secret.yaml`, `thingport/db-backup.enc.yaml`, `romm/secret.yaml`,
`romm/romarr-secret.yaml`, `romm/db-backup-secret.yaml`,
`stalwart/admin-secret.yaml`. Dekrypt:

```bash
sops --decrypt environments/prod/<fil>.yaml
```

Lägg aldrig klartext i repot; kryptera med samma age-recipient som resten av
homelab-repot.

## Stalwart (v1.x)

Sedan 2026-12-17 körs Stalwart `v1.3.1-alpine` via chart `stalwart` 1.3.1.
Migreringen från v0.16 gjordes med `stalwart-migrate` 1.1.0 efter att källan
uppgraderats till v0.16.27. Den nya datastoren ligger på PVC
`stalwart-v1-data`, monterad på `/var/lib/stalwart-v1`; den gamla
0.16-datastoren finns kvar orörd på PVC `data-stalwart-stalwart-0`
(`/var/lib/stalwart`) för rollback.

- Chart 1.3.1 har en bugg i helpern `stalwart.mailTls.enabled` som renderar en
  `tls-sync`-sidecar och en `mail-tls`-volym med `secretName: null` trots att
  `mailTls` är av. HelmReleasen har en `postRenderers`-patch som tar bort dem,
  monterar `stalwart-v1-data` (chartet saknar `existingClaim`) och sätter
  requests/limits på `v1-mark`-hook-Jobbet så Kyvernos
  `require-requests-limits`-policy släpper igenom det.
- `v1Migrate.alreadyDone: true` talar om att v1-migreringen redan är gjord så
  chartets egna `v1Migrate`-jobb inte krävs.
- Rollback: sätt HelmRelease till chart `0.2.8`, image `v0.16.27` och
  `config.path: /var/lib/stalwart`; 0.16-datastoren är oförändrad (blobs
  kopierades till v1 i stället för att delas).

## Felsökning

- **Flux `homelab` är inte Ready:** `kubectl -n flux-system describe kustomization
  homelab` visar vilken resurs som avvisas. Ett vanligt fall är en PVC där
  `spec.resources.requests.storage` är mindre än PVC:ns `status.capacity` -
  Longhorn/PVC kan inte krympa en volym. Höj storleken i manifestet igen eller
  återskapa PVC:n; kontrollera med `kubectl -n <ns> get pvc`.
- **HelmRelease fastnar:** `kubectl -n <ns> describe helmrelease <namn>` och
  `flux get helmreleases -A --context admin@cluster1`. Kontrollera att
  helmrepository/ocirepository och values är giltiga.
- **Shelfmark saknar media efter omstart av Longhorn:** NFS-PV:n pekar på
  share-managerns ClusterIP och volym-UID, se kommentaren i
  `calibre-web-automated/audiobooks-media.yaml`.
- **Uptime Kuma:** dashboarden läser dess API via `NUXT_UPTIME_KUMA_URL` /
  `NUXT_UPTIME_KUMA_API_KEY` i dashboard-repot; om uptime.simonbrundin.com är
  nere visas larmstatus som saknad i dashboarden.
- **Mail from stk:** apparna skickar via Stalwart på
  `stalwart-stalwart.stalwart.svc.cluster.local:465`. Kontrollera `kubectl -n
  stalwart get pods,svc`.

## Eskalering

Ägare: `simonbrundin`. Tier: 2. Se tjänstens sida i katalogen för status och
beroenden.
