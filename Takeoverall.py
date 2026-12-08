"""Take over Power BI datasets (semantic models) in bulk.

The account from the PBI_* env vars becomes the owner of every selected dataset.
Takeover removes the credentials stored in the dataset, see README.
"""
import argparse
import csv
import os
import sys
import traceback

from pbi_client import ConfigError, PowerBIError, connect, load_auth_config, load_dotenv_file

load_dotenv_file(os.path.dirname(os.path.abspath(__file__)))

REPORT_COLUMNS = ['workspace_id', 'workspace', 'dataset_id', 'dataset', 'previous_owner', 'gateway',
                  'result', 'error']

# Values of the result column
PLANNED = 'planned'
TAKEN_OVER = 'taken_over'
WOULD_TAKE_OVER = 'would_take_over'
SKIPPED_OWN = 'skipped_own'
CANCELLED = 'cancelled'
FAILED = 'failed'


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='Take over Power BI datasets in bulk.')
    parser.add_argument('--dry-run', action='store_true', help='only show what would be taken over')
    parser.add_argument('--workspace', action='append', default=[], metavar='ID_OR_NAME',
                        help='only this workspace, id or name, can be repeated. '
                             'Default: PBI_WORKSPACE_IDS if set, otherwise all workspaces')
    parser.add_argument('--owner', action='append', default=[], metavar='EMAIL',
                        help='only datasets owned by this user, can be repeated')
    parser.add_argument('--report', metavar='FILE.csv', help='write the result per dataset to a CSV file')
    parser.add_argument('--yes', action='store_true', help='do not ask for confirmation in a console')
    return parser.parse_args(argv)


def is_interactive():
    return sys.stdin is not None and sys.stdin.isatty()


def workspace_filter(args, env=None):
    env = os.environ if env is None else env
    if args.workspace:
        return args.workspace
    return [w.strip() for w in env.get('PBI_WORKSPACE_IDS', '').split(',') if w.strip()]


# Match by id or name, case-insensitive. Unknown names are a config error, so a typo does not go unnoticed.
def select_workspaces(workspaces, wanted):
    if not wanted:
        return workspaces
    selected, missing = [], []
    for key in wanted:
        k = key.strip().lower()
        matches = [ws for ws in workspaces if k in (ws['id'].lower(), (ws.get('name') or '').lower())]
        if not matches:
            missing.append(key)
        for ws in matches:
            if ws not in selected:
                selected.append(ws)
    if missing:
        raise ConfigError('Workspace not found or no access: ' + ', '.join(missing))
    return selected


def make_row(workspace, dataset=None, result='', error=''):
    dataset = dataset or {}
    gateway = dataset.get('isOnPremGatewayRequired')
    return {
        'workspace_id': workspace['id'],
        'workspace': workspace.get('name', ''),
        'dataset_id': dataset.get('id', ''),
        'dataset': dataset.get('name', ''),
        'previous_owner': dataset.get('configuredBy') or '',
        'gateway': '' if gateway is None else ('yes' if gateway else 'no'),
        'result': result,
        'error': error,
    }


# List datasets and decide what to do with each one. Nothing is changed here.
def plan_takeovers(client, workspaces, owners=(), me=''):
    owners = {o.strip().lower() for o in owners if o.strip()}
    me = (me or '').lower()
    rows = []
    for ws in workspaces:
        try:
            datasets = list(client.get_all(f"groups/{ws['id']}/datasets",
                                           action=f'Failed to retrieve datasets in workspace "{ws.get("name")}"'))
        except PowerBIError as e:
            print(f'Error: {e}')
            rows.append(make_row(ws, result=FAILED, error=str(e)))
            continue
        for dataset in datasets:
            owner = (dataset.get('configuredBy') or '').lower()
            if owners and owner not in owners:
                continue
            result = SKIPPED_OWN if me and owner == me else PLANNED
            rows.append(make_row(ws, dataset, result=result))
    return rows


def take_over_dataset(client, workspace_id, dataset_id, dataset_name):
    client.post(f'groups/{workspace_id}/datasets/{dataset_id}/Default.TakeOver',
                action=f'Failed to take over dataset "{dataset_name}"')


def confirm(count):
    answer = input(f'Take over {count} dataset(s)? Stored credentials will be removed. [y/N] ')
    return answer.strip().lower() in ('y', 'yes')


def write_report(path, rows):
    # utf-8-sig, so Excel shows non-ASCII names correctly
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=REPORT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def print_summary(rows):
    counts = {}
    for row in rows:
        counts[row['result']] = counts.get(row['result'], 0) + 1
    order = [TAKEN_OVER, WOULD_TAKE_OVER, SKIPPED_OWN, CANCELLED, FAILED]
    print('Done. ' + ', '.join(f'{name}: {counts.get(name, 0)}' for name in order))
    for row in rows:
        if row['result'] == FAILED:
            print(f'  failed: workspace "{row["workspace"]}" dataset "{row["dataset"]}": {row["error"]}')
    if counts.get(TAKEN_OVER):
        print('Re-enter data source credentials for the taken over datasets, otherwise refresh fails.')


def main(argv=None):
    args = parse_args(argv)
    auth = load_auth_config()
    me = auth.get('username', '')  # unknown for a service principal
    wanted = workspace_filter(args)
    client = connect()

    workspaces = list(client.get_all('groups', action='Failed to list workspaces'))
    workspaces = select_workspaces(workspaces, wanted)
    print(f'Workspaces: {len(workspaces)}')

    rows = plan_takeovers(client, workspaces, owners=args.owner, me=me)
    todo = [row for row in rows if row['result'] == PLANNED]
    for row in todo:
        print(f'Workspace "{row["workspace"]}": dataset "{row["dataset"]}", owner: {row["previous_owner"] or "-"}')
    print(f'Datasets to take over: {len(todo)}')

    if args.dry_run:
        for row in todo:
            row['result'] = WOULD_TAKE_OVER
    elif todo and not args.yes and is_interactive() and not confirm(len(todo)):
        print('Cancelled, nothing changed.')
        for row in todo:
            row['result'] = CANCELLED
    else:
        for row in todo:
            try:
                take_over_dataset(client, row['workspace_id'], row['dataset_id'], row['dataset'])
                row['result'] = TAKEN_OVER
                print(f'Dataset "{row["dataset"]}" taken over.')
            except PowerBIError as e:
                row['result'] = FAILED
                row['error'] = str(e)
                print(f'Error: {e}')
            except Exception as e:
                row['result'] = FAILED
                row['error'] = repr(e)
                print(f'Error processing dataset "{row["dataset"]}":')
                traceback.print_exc()

    print_summary(rows)
    if args.report:
        write_report(args.report, rows)
        print(f'Report: {args.report}')
    return 1 if any(row['result'] == FAILED for row in rows) else 0


def run(argv=None):
    try:
        exit_code = main(argv)
    except ConfigError as e:
        print(f'Config error: {e}')
        exit_code = 2
    except PowerBIError as e:
        print(f'Error: {e}')
        exit_code = 1
    except Exception:
        traceback.print_exc()
        exit_code = 1
    # Keep the console open on double-click, do not block cron/Airflow
    if is_interactive():
        input('Press Enter to exit...')
    return exit_code


if __name__ == '__main__':
    sys.exit(run())
