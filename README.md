# TakeOverAll

A Python script that takes over Power BI datasets (semantic models) in bulk through the Power BI REST API.

Every dataset has one owner. Only the owner can set up refresh, enter data source credentials or change parameters. When the owner leaves the company or changes role, someone has to click *Take over* in the dataset settings, one dataset at a time. With many workspaces this takes hours. `Takeoverall.py` does it for all datasets in the selected workspaces, or only for the datasets of one owner.

**Read [Before you run it](#before-you-run-it) first.** Takeover removes the stored data source credentials of the dataset.

## How it works

1. Get an access token with `msal`. The account from the config becomes the new owner.
2. `GET /groups` to list the workspaces the account can access, then keep only the ones from `--workspace` or `PBI_WORKSPACE_IDS`, if set.
3. For each workspace: `GET /groups/{workspaceId}/datasets`. The `configuredBy` field is the current owner.
4. Keep the datasets of the owners from `--owner`, if set. Skip datasets the account already owns (password flow only, for a service principal the script does not know its owner name).
5. Print the list. In a console, ask for confirmation.
6. `POST /groups/{workspaceId}/datasets/{datasetId}/Default.TakeOver` for each dataset. The API answers `200 OK`.
7. Print a summary, optionally write a CSV report, exit with a non-zero code if something failed.

With `--dry-run` the script stops after step 5 and changes nothing.

Auth and HTTP code is in `pbi_client.py`. It is a copy of the file from [PowerBI_refresh](https://github.com/frezj/PowerBI_refresh): token cache, timeout, retries on `429` and `5xx` for `GET`. Keep it next to `Takeoverall.py`.

## Before you run it

- **Credentials are removed.** Microsoft docs: taking ownership permanently removes stored credentials for the dataset, and they must be entered again before refresh works. Plan time to enter credentials in *Settings, Data source credentials* of each dataset. Until then scheduled refresh fails, and after four failures in a row Power BI turns the schedule off.
- **Gateway datasets.** Credentials of a gateway data source are stored in the gateway, not in the dataset. But the new owner can select the gateway connection only if the account is in the *Users* list of that data source. Ask the gateway admin to add it before the takeover. The `gateway` column in the report shows which datasets need an on-premises gateway.
- **Start with `--dry-run --report before.csv`.** The report keeps the previous owner of every dataset. You need it to know whose credentials were used and whom to ask.
- **Use filters.** Without filters the script takes over every dataset in every workspace the account can access. Usually you need only the datasets of one person: `--owner old.user@example.com`.

## Setup

Python 3.8 or newer.

```bash
pip install -r requirements.txt
```

Copy `.env.example` to `.env` next to the script and fill it in, or set the same variables in the environment. `.env` is in `.gitignore`, do not commit it.

| Variable | Required | Description |
|---|---|---|
| `PBI_TENANT_ID` | yes | Entra ID tenant id (GUID) or domain, e.g. `contoso.onmicrosoft.com` |
| `PBI_USERNAME` | for password flow | Account that becomes the owner. Needs Contributor or higher in the workspaces |
| `PBI_PASSWORD` | for password flow | Password of this account |
| `PBI_CLIENT_ID` | for service principal | Application (client) id. For the password flow it is optional, default is the public Power BI client id |
| `PBI_CLIENT_SECRET` | for service principal | Client secret. If set, the script uses the service principal and ignores user name and password |
| `PBI_WORKSPACE_IDS` | no | Comma-separated workspace ids or names. Used when `--workspace` is not given. Empty means all workspaces |

Environment variables win over values in `.env`. `python-dotenv` is optional: without it the script reads only the environment.

### Which account to use

The account in the config becomes the owner, so pick it on purpose.

- **A person or a shared service account (password flow).** This is the usual choice: after the takeover this person opens the dataset settings and enters the credentials. The password flow (ROPC) does not work with MFA (`AADSTS50076` or `AADSTS50079`). Use an account without MFA, or take over manually for accounts with MFA.
- **Service principal.** The API supports it, and for other scripts in [PowerBI_refresh](https://github.com/frezj/PowerBI_refresh) it is the recommended auth. Here it is a trade-off: the service principal becomes the owner, and nobody can sign in to the Power BI service as a service principal to enter credentials. Use it only if you already set credentials through the API or use gateway connections. Setup: app registration with a client secret, tenant setting *Service principals can call Fabric public APIs* enabled for a group with this app, the app added to the workspaces as Member or Admin.

## Run

```bash
# see what would happen, save previous owners
python Takeoverall.py --dry-run --report before.csv

# take over datasets of one person in two workspaces
python Takeoverall.py --owner old.user@example.com --workspace Sales --workspace "Finance reports"

# same from a scheduler, no question
python Takeoverall.py --owner old.user@example.com --yes --report result.csv
```

| Option | Description |
|---|---|
| `--dry-run` | Only list the datasets, change nothing |
| `--workspace ID_OR_NAME` | Only this workspace. Id or name, not case-sensitive. Can be repeated. An unknown name stops the script before any change |
| `--owner EMAIL` | Only datasets with this owner (`configuredBy`). Not case-sensitive. Can be repeated |
| `--report FILE.csv` | Write one row per dataset: workspace, dataset, previous owner, gateway, result, error. UTF-8 with BOM, so Excel opens it correctly |
| `--yes` | Do not ask for confirmation in a console |

On Windows you can double-click the file. Then the script uses only `.env`: it shows the list, asks `Take over N dataset(s)? [y/N]`, and the window stays open until you press Enter. When the script runs without a console (Task Scheduler, cron, Airflow) it does not ask and does not wait for input, so be careful with filters there.

Example output:

```
Workspaces: 2
Workspace "Sales": dataset "Sales daily", owner: old.user@example.com
Workspace "Finance reports": dataset "Budget", owner: old.user@example.com
Datasets to take over: 2
Take over 2 dataset(s)? Stored credentials will be removed. [y/N] y
Dataset "Sales daily" taken over.
Error: Failed to take over dataset "Budget": HTTP 401 ...
Done. taken_over: 1, would_take_over: 0, skipped_own: 0, cancelled: 0, failed: 1
  failed: workspace "Finance reports" dataset "Budget": Failed to take over dataset "Budget": HTTP 401 ...
Re-enter data source credentials for the taken over datasets, otherwise refresh fails.
```

Exit codes:

| Code | Meaning |
|---|---|
| 0 | All selected datasets processed, or nothing to do, or cancelled |
| 1 | At least one workspace or dataset failed, or the token request failed |
| 2 | Config error: missing variable or unknown workspace |

## Gotchas

- **Permissions.** Takeover needs Contributor, Member or Admin in the workspace. With the Viewer role the takeover fails for that dataset. Workspaces where the account has no role are not in `GET /groups` at all, so `--workspace` with such a name stops with a config error.
- **My workspace is not covered.** `GET /groups` does not return personal workspaces.
- **Owner filter.** `--owner` compares with `configuredBy` from the datasets list. If it is empty or has another format for some datasets, the filter does not match them. Run `--dry-run` without `--owner` first to see the real values.
- **Only datasets.** Paginated reports have their own takeover API (`/reports/{reportId}/Default.TakeOver`), dataflows are not covered either.
- **No retry on POST.** A failed takeover is reported and the script goes on. Run it again with the same filters: datasets taken over in the first run now have the new owner, so `--owner` does not match them, and with the password flow they are skipped anyway.
- **Old version.** The first version had the credentials in the code and only printed errors. If your local copy has a password in it, delete the copy and change the password.

## Tests

The tests do not call Power BI or Entra ID. HTTP is mocked with [responses](https://github.com/getsentry/responses), no credentials are needed.

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

Covered: workspace selection by id or name, unknown workspace, owner filter, skip own datasets, dry run, confirmation in a console and `--yes`, errors in one workspace or dataset do not stop the run, CSV report, exit codes, the Enter pause only in a console.

GitHub Actions runs the same checks on pull requests and on every push to `main`.

## Links

- [Datasets - Take Over In Group](https://learn.microsoft.com/en-us/rest/api/power-bi/datasets/take-over-in-group)
- [Datasets - Get Datasets In Group](https://learn.microsoft.com/en-us/rest/api/power-bi/datasets/get-datasets-in-group)
- [Groups - Get Groups](https://learn.microsoft.com/en-us/rest/api/power-bi/groups/get-groups)
- [Content creator security planning: semantic model owner](https://learn.microsoft.com/en-us/power-bi/guidance/powerbi-implementation-planning-security-content-creator-planning)
- [Configure scheduled refresh](https://learn.microsoft.com/en-us/power-bi/connect-data/refresh-scheduled-refresh)
