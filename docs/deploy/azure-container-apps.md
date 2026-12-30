# Azure Container Apps

> **Untested end to end.** This follows Microsoft's documentation as of
> December 2026. Please report what you had to change. For a simpler and cheaper
> Azure option, run the [VPS setup](vps.md) on a B1ms or B2s virtual machine.

Two container apps (web with ingress, worker without), a manual job for
migrations, Azure Database for PostgreSQL Flexible Server and Azure Managed
Redis. Read [Putting it on the internet](internet-exposure.md) first.

**Cost.** Roughly $40 a month or more: Flexible Server Burstable B1ms ≈ $15,
the smallest Managed Redis, and Container Apps consumption for an always-on
worker.

## 1. Resources

```bash
RG=finance-rg; LOC=eastus; ACR=financeacr$RANDOM; ENV=finance-env
az group create -n $RG -l $LOC
az acr create -g $RG -n $ACR --sku Basic --admin-enabled true
az acr build -r $ACR -t finance-tracker:v0.3.0 .        # from the repo, at the tag
az containerapp env create -g $RG -n $ENV -l $LOC

az postgres flexible-server create -g $RG -n finance-pg -l $LOC \
  --tier Burstable --sku-name Standard_B1ms --version 16 \
  --admin-user financeadmin --admin-password '<strong password>' --public-access 0.0.0.0
az postgres flexible-server db create -g $RG -s finance-pg -d finance
```

`--public-access 0.0.0.0` allows connections from Azure services only.

**Redis.** Azure Cache for Redis no longer accepts new customers (it retires in
2028). Create an **Azure Managed Redis** instance in the portal with:

- **Clustering policy: Enterprise**, or non-clustered. Celery's Redis client
  doesn't support the default OSS cluster policy.
- **Access keys authentication: enabled.** It's off by default in favour of
  Entra ID.

Its URL is then `rediss://:<access key>@<name>.<region>.redis.azure.net:10000/0?ssl_cert_reqs=required`.

## 2. Settings

```bash
DB_URL='postgresql+asyncpg://financeadmin:<password>@finance-pg.postgres.database.azure.com:5432/finance?ssl=require'
REDIS='rediss://:<key>@<name>.<region>.redis.azure.net:10000/0?ssl_cert_reqs=required'
SECRETS="db-url=$DB_URL redis-url=$REDIS secret-key=<...> encryption-key=<...> auth-password=<hash>"
ENVVARS="DATABASE_URL=secretref:db-url REDIS_URL=secretref:redis-url SECRET_KEY=secretref:secret-key ENCRYPTION_KEY=secretref:encryption-key AUTH_PASSWORD=secretref:auth-password AUTH_USERNAME=admin"
IMAGE=$ACR.azurecr.io/finance-tracker:v0.3.0
```

URL-encode any special characters in the database password. Generate the
secrets as in [the overview](README.md#what-every-deployment-needs). The
password hash goes in with single `$` signs.

## 3. Migrate, then start

```bash
az containerapp job create -g $RG -n finance-migrate --environment $ENV \
  --trigger-type Manual --replica-timeout 1800 --replica-retry-limit 0 \
  --replica-completion-count 1 --parallelism 1 \
  --image $IMAGE --registry-server $ACR.azurecr.io \
  --command alembic --args upgrade head \
  --secrets $SECRETS --env-vars $ENVVARS
az containerapp job start -g $RG -n finance-migrate
az containerapp job execution list -g $RG -n finance-migrate -o table   # wait for Succeeded

az containerapp create -g $RG -n finance-web --environment $ENV \
  --image $IMAGE --registry-server $ACR.azurecr.io \
  --ingress external --target-port 8000 --min-replicas 0 --max-replicas 1 \
  --secrets $SECRETS --env-vars $ENVVARS

az containerapp create -g $RG -n finance-worker --environment $ENV \
  --image $IMAGE --registry-server $ACR.azurecr.io \
  --min-replicas 1 --max-replicas 1 \
  --command celery --args -A tasks worker -B --loglevel=info \
  --secrets $SECRETS --env-vars $ENVVARS
```

The worker has no ingress, so it needs `--min-replicas 1`, or it scales to zero
and never wakes up. `--max-replicas 1` keeps a single scheduler. Azure treats
replica counts as a target, and a second copy can appear briefly during
platform maintenance, which could run a scheduled job twice.

Open the web app's URL (`az containerapp show -g $RG -n finance-web --query properties.configuration.ingress.fqdn`).
If a form fails with "Forbidden: cross-origin request blocked", add
`PUBLIC_HOSTS=<that host name>` to both apps' environment variables.

## Updating

```bash
az acr build -r $ACR -t finance-tracker:v0.3.1 .
az containerapp job update -g $RG -n finance-migrate --image $ACR.azurecr.io/finance-tracker:v0.3.1
az containerapp job start -g $RG -n finance-migrate          # wait for Succeeded
az containerapp update -g $RG -n finance-web --image $ACR.azurecr.io/finance-tracker:v0.3.1
az containerapp update -g $RG -n finance-worker --image $ACR.azurecr.io/finance-tracker:v0.3.1
```

## Backups

Flexible Server keeps automatic backups (7 days by default, up to 35) with
point-in-time restore. Also download Settings → **Export Everything** now and
then.
