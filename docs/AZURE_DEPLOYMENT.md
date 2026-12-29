# Azure deployment guide

**Status: prepared, not deployed.** Nothing here has run on Azure, and the image has not
been built, because Docker and the Azure CLI are not installed on the development PC.
Treat the first deployment as a test. Every step below that creates something can cost
money; check the [price calculator](https://azure.microsoft.com/pricing/calculator/) first.

## What is created

| Resource | Purpose | Costs |
|---|---|---|
| Container Apps (consumption) | Runs the app with HTTPS and WebSockets | Per second of use; none while scaled to 0 |
| Container Registry (Basic) | Stores the image | Fixed amount per day |
| MySQL Flexible Server (smallest burstable size) | Accounts and saved datasets | **Runs all the time**: usually the largest part |
| Key Vault | Secrets | Very small |
| Log Analytics | Logs | Per GB |

Container Apps was chosen because it supports WebSockets, which Streamlit needs, ends HTTPS
itself, can stop while nobody uses the app, and reads secrets from Key Vault.

## Local and production settings

| Setting | Local | Production (Dockerfile) |
|---|---|---|
| Address | `localhost` only | All, behind the HTTPS entry of Azure |
| Accounts | Optional | Always on (`APP_ENV=production`) |
| App database | SQLite file | `APP_DATABASE_URL` is required; a MySQL server must use TLS |
| Error details | Shown | Only in the log |
| Secrets | `.env` | Key Vault |

## Steps

You need an Azure subscription and the [Azure CLI](https://learn.microsoft.com/cli/azure/).
Use a Bash terminal, such as Azure Cloud Shell. Names of registry, vault and database must
be unique in the whole of Azure.

```bash
az login
RG=bi-copilot; REGION=uaenorth; REGISTRY=<name>; VAULT=<name>; DB=<name>; VERSION=1.0.0
az extension add --name containerapp --upgrade
az group create -n $RG -l $REGION
```

**1. Set a budget alert first** in the portal: *Cost Management > Budgets*. It warns you; it
does not stop anything.

**2. Image.** Azure builds it, so Docker is not needed locally.

```bash
az acr create -g $RG -n $REGISTRY --sku Basic
az acr build -r $REGISTRY -t bi-copilot:$VERSION .
```

**3. Identity and Key Vault.**

```bash
az identity create -g $RG -n bi-copilot-id
IDENTITY=$(az identity show -g $RG -n bi-copilot-id --query id -o tsv)
PRINCIPAL=$(az identity show -g $RG -n bi-copilot-id --query principalId -o tsv)
az keyvault create -g $RG -n $VAULT -l $REGION --enable-rbac-authorization true
az role assignment create --assignee-object-id $PRINCIPAL --assignee-principal-type ServicePrincipal \
  --role "Key Vault Secrets User" --scope $(az keyvault show -n $VAULT --query id -o tsv)
az role assignment create --assignee-object-id $PRINCIPAL --assignee-principal-type ServicePrincipal \
  --role AcrPull --scope $(az acr show -n $REGISTRY --query id -o tsv)
```

To write secrets you also need the role *Key Vault Secrets Officer* for yourself.

**4. MySQL.** Create an *Azure Database for MySQL - Flexible Server* in the portal, with the
smallest burstable size. Prefer private access; with public access, allow only the addresses
that need it. Then create the database and the user with the `GRANT` lines in
[ACCOUNTS.md](ACCOUNTS.md), with `'%'` instead of `'localhost'`. The address of the database is:

```
mysql+pymysql://bi_app:PASSWORD@<DB>.mysql.database.azure.com:3306/bi_app?charset=utf8mb4&ssl_ca=/etc/ssl/certs/ca-certificates.crt&ssl_check_hostname=true
```

Add it to the vault as `app-database-url`, and an API key as `anthropic-api-key` if you use
Claude. Do this in the portal, so that they do not end up in the history of your terminal.

**5. App.** Copy `deploy/containerapp.yaml` to a file outside the project, replace every
`<...>`, and create the app:

```bash
az containerapp env create -g $RG -n bi-copilot-env -l $REGION
az containerapp env show -g $RG -n bi-copilot-env --query id -o tsv   # <ENVIRONMENT_ID>
az containerapp create -g $RG -n bi-copilot --yaml my-containerapp.yaml
```

**6. First administrator.**

```bash
az containerapp exec -g $RG -n bi-copilot --command "python tools/create_admin.py"
```

The container must be running: open the page once before this.

**7. Check** the list below, then share the address.

## Update and go back

Build the image with a new `VERSION`, then
`az containerapp update -g $RG -n bi-copilot --image $REGISTRY.azurecr.io/bi-copilot:$VERSION`.
To go back, run it with the old version. An update signs everybody out.

## Checklist before real users

- [ ] All tests pass, and the image runs with invented data first
- [ ] Sign-in works, and a second user cannot see the datasets of the first
- [ ] The page opens with HTTPS only, and only from the allowed addresses
- [ ] No secret in the image, the repository or the YAML file
- [ ] MySQL backups are on, and one restore was tried
- [ ] Budget alert and a monthly limit in the Claude Console are set
- [ ] An alert exists for restarts and failed health checks
- [ ] Users know where their data is stored and who can see it
- [ ] Region and data protection rules fit your customers (for example the UAE's PDPL)

## Monitoring

- **Health:** `/_stcore/health` answers `ok` while the server runs. It does not check MySQL.
- **Logs:** `az containerapp logs show -g $RG -n bi-copilot --follow`. An unexpected error
  is written there with its details, which can include a value from a dataset. Limit who can
  read the logs and how long they are kept.
- **Use:** *Settings > Audit log* in the app.

## Limits of this design

- One replica only. Sessions and the file cache live in its memory, so an update or restart
  signs everybody out, and large files need more memory: a 500,000-row Excel file was tested
  on the development PC, not with 2 GB. Raise `cpu` and `memory` together if the app restarts.
- For a company, put Microsoft Entra ID in front with the built-in sign-in of Container
  Apps, in addition to the accounts of the app.

## Remove everything

`az group delete -n bi-copilot` deletes all resources **including the database and its
data**. Export what you need first.
