## 1. Utredning

- [x] 1.1 Läs upstreams installationsdokumentation (Docker Compose, reverse proxy, system health).
- [x] 1.2 Verifiera att images finns för linux/amd64 och vilka portar de lyssnar på (backend 8000, frontend 80).
- [x] 1.3 Verifiera att frontend-imagens nginx proxar `/api/*` till `backend:8000` (kräver Service med namnet `backend`).
- [x] 1.4 Kontrollera klustrets förutsättningar: `simons-gateway`, CNPG-operatör, Longhorn-klasser och wildcard-DNS.

## 2. GitOps-manifest

- [x] 2.1 Lägg till namespace, kustomization och PVC för biblioteket.
- [x] 2.2 Lägg till CNPG-klustret `thingport-db` (Postgres 16, en instans).
- [x] 2.3 Lägg till backend (Deployment + Service `backend`) med storage-montering.
- [x] 2.4 Lägg till frontend (Deployment + Service).
- [x] 2.5 Lägg till FlareSolverr (Deployment + Service) med utökad `/dev/shm`.
- [x] 2.6 Lägg till HTTPRoute för `thingport.simonbrundin.com` med avstängd request-timeout.
- [x] 2.7 Kryptera `AUTH_SECRET` med SOPS/age.
- [x] 2.8 Inkludera `thingport` i `environments/prod/kustomization.yaml`.

## 3. Verifiering

- [x] 3.1 Rendera kustomization med `kubectl kustomize`.
- [x] 3.2 Validera mot klustret med `kubectl apply --dry-run=server`.
- [ ] 3.3 Reconcile Flux och verifiera namespace, CNPG-kluster, pods, PVC, Services och HTTPRoute.
- [ ] 3.4 Registrera första kontot (blir admin) och kör `Administration -> System Health`.
- [ ] 3.5 Sätt providers, SMTP och eventuell AI-provider i gränssnittet.
