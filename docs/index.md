# Homelab dokumentation

Homelab är ett GitOps-repo för self-hosted-tjänster i cluster1.

## Tjänster

- `arr-stack`, `audiobookshelf`, `jellyfin`, `immich`, `calibre-web-automated`, `stalwart`, `bulwark`, `seerr`, `dispatcharr`, `thingport` och `uptime-kuma`

## Struktur

- `environments/prod/<app>/` innehåller manifests per tjänst
- `environments/prod/kustomization.yaml` listar tjänsterna i kustomizationen `homelab`
- `environments/prod/jellyfin/` synkas av den egna kustomizationen `jellyfin`

## Deploy och drift

- GitOps via Flux-kustomizationen `homelab` (path `environments/prod`)
- Validera med `kustomize build environments/prod`
- Hemligheter är SOPS-krypterade med age

## Länkar

- [Runbook homelab](runbook/homelab.md)
- [Runbook jellyfin](runbook/jellyfin.md)
- [README](../README.md)
